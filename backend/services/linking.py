"""Linking a UseMinute account (section 7.1): invite code, then email, then a code sent to that email.
A phone the company handed out is linked in one step instead, by scanning the QR code that comes with it.

Limits (LNK-2, LNK-6..8): 5 wrong invite codes lock the form for 15 minutes; a verification code is
6 digits, valid 10 minutes, usable once, cancelled after 5 wrong entries; a new code can be requested
60 seconds after the last one, at most 5 per hour.
"""

import hashlib
import hmac
import math
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend import clock, roles
from backend.config import Settings
from backend.errors import AppError
from backend.models import (
    REC_REJECTED,
    AppState,
    DoppiAccount,
    DoppiLink,
    EmailSwitchRequest,
    InviteCode,
    LinkProgress,
    Phone,
    Recording,
    StaffAssignment,
    User,
    VerificationAttempt,
)
from backend.services import audit, entity, mailer, notify

INVITE_FORMAT = re.compile(r"^[A-Z0-9]{8}$")
MAX_WRONG_INVITES = 5
INVITE_LOCK = timedelta(minutes=15)
CODE_TTL = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
CODES_PER_HOUR = 5
MAX_WRONG_CODES = 5
EMAIL_FORMAT = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")
PHONE_ID_FORMAT = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,31}$")

TAKEN = "This email is already linked to another user. Please contact an administrator."


def normalize_invite(raw: str | None) -> str:
    """Not case-sensitive; surrounding spaces are ignored (LNK-1)."""
    return (raw or "").strip().upper()


def normalize_email(raw: str | None) -> str:
    """Trimmed, lower case, and a valid format (LNK-4)."""
    email = (raw or "").strip().lower()
    if len(email) > 254 or not EMAIL_FORMAT.match(email):
        raise AppError("email_invalid", "This doesn't look like an email address")
    return email


def normalize_phone_id(raw: str | None) -> str:
    """A company phone's ID as on its label, such as PHN-0002: upper case, spaces around it ignored."""
    text = (raw or "").strip().upper()
    if not PHONE_ID_FORMAT.match(text):
        raise AppError("phone_id_invalid", "This doesn't look like a company phone's ID")
    return text


def hash_code(settings: Settings, user_id: int, email: str, code: str) -> str:
    return hmac.new(settings.derive("verification").encode(), f"{user_id}:{email}:{code}".encode(), hashlib.sha256).hexdigest()


async def current_link(session: AsyncSession, user_id: int) -> DoppiLink | None:
    return await session.scalar(select(DoppiLink).where(DoppiLink.user_id == user_id, DoppiLink.unlinked_at.is_(None)))


async def _progress(session: AsyncSession, user_id: int) -> LinkProgress:
    p = await session.get(LinkProgress, user_id)
    if p is None:
        p = LinkProgress(user_id=user_id, wrong_codes=0)
        session.add(p)
        await session.flush()
    return p


async def _must_be_unlinked(session: AsyncSession, user: User) -> None:
    if await current_link(session, user.id):
        # LNK-13: one worker, one UseMinute email
        raise AppError("already_linked", "Your UseMinute account is already linked", 409)
    if await entity.current(session, user.id):
        raise AppError("entity_linked", "You are logged in with a Unique ID. Log out of it first.", 409)


async def _send_times(session: AsyncSession, user_id: int) -> list:
    q = select(VerificationAttempt.sent_at).where(
        VerificationAttempt.user_id == user_id, VerificationAttempt.sent_at > clock.now() - timedelta(hours=1)
    )
    return sorted(await session.scalars(q))


async def _active_attempt(session: AsyncSession, user_id: int, email: str) -> VerificationAttempt | None:
    q = (
        select(VerificationAttempt)
        .where(VerificationAttempt.user_id == user_id, VerificationAttempt.email == email,
               VerificationAttempt.used_at.is_(None), VerificationAttempt.cancelled_at.is_(None))
        .order_by(VerificationAttempt.sent_at.desc(), VerificationAttempt.id.desc())
        .limit(1)
    )
    return await session.scalar(q)


async def state(session: AsyncSession, user: User) -> dict:
    """What the linking form shows right now."""
    link = await current_link(session, user.id)
    if link is not None:
        return await _linked_state(session, user, link)
    now = clock.now()
    p = await session.get(LinkProgress, user.id)
    if p is None or p.invite_code_id is None:
        locked = p.locked_until if p and p.locked_until and p.locked_until > now else None
        return {"step": "invite", "locked_until": locked.isoformat() if locked else None,
                "attempts_left": MAX_WRONG_INVITES - (p.wrong_codes if p else 0)}
    invite = await session.get(InviteCode, p.invite_code_id)
    out = {"step": "email", "invite_code": invite.code if invite else None}
    if p.pending_email:
        sends = await _send_times(session, user.id)
        attempt = await _active_attempt(session, user.id, p.pending_email)
        resend_at = sends[-1] + RESEND_AFTER if sends else now
        if len(sends) >= CODES_PER_HOUR:
            resend_at = max(resend_at, sends[0] + timedelta(hours=1))
        out.update(
            step="code",
            email=p.pending_email,
            # False: expired or cancelled after 5 wrong entries, so a new code must be requested (LNK-8)
            code_active=bool(attempt and attempt.expires_at > now),
            expires_at=attempt.expires_at.isoformat() if attempt else None,
            resend_at=resend_at.isoformat(),
        )
    return out


async def _checked_invite(session: AsyncSession, p: LinkProgress, raw: str | None) -> InviteCode:
    """The active invite code that was entered. A wrong or deactivated one counts towards the lock (LNK-2)
    and is refused; that count is committed."""
    now = clock.now()
    if p.locked_until and p.locked_until > now:
        minutes = math.ceil((p.locked_until - now).total_seconds() / 60)
        raise AppError("invite_locked", "Too many wrong codes. Try again in {minutes} min.", 429,
                       minutes=minutes, locked_until=p.locked_until.isoformat())
    text = normalize_invite(raw)
    invite = await session.scalar(select(InviteCode).where(InviteCode.code == text)) if INVITE_FORMAT.match(text) else None
    if invite is None or not invite.is_active:
        p.wrong_codes += 1
        if p.wrong_codes >= MAX_WRONG_INVITES:
            p.wrong_codes = 0
            p.locked_until = now + INVITE_LOCK
            await session.commit()
            raise AppError("invite_locked", "Too many wrong codes. Try again in {minutes} min.", 429,
                           minutes=int(INVITE_LOCK.total_seconds() // 60), locked_until=p.locked_until.isoformat())
        left = MAX_WRONG_INVITES - p.wrong_codes
        await session.commit()
        raise AppError("invite_wrong", "This invite code is not valid. Check it and try again.", attempts_left=left)
    p.wrong_codes = 0
    p.locked_until = None
    return invite


async def submit_invite_code(session: AsyncSession, user: User, raw: str | None) -> None:
    """Step 1. A wrong or deactivated code keeps the worker here (LNK-2). Commits."""
    await _must_be_unlinked(session, user)
    p = await _progress(session, user.id)
    invite = await _checked_invite(session, p, raw)
    p.invite_code_id = invite.id
    p.invite_code_at = clock.now()  # LNK-3: which code, and when
    p.pending_email = None
    await session.commit()


async def _accepted_invite(session: AsyncSession, p: LinkProgress) -> InviteCode:
    """The invite code accepted in step 1, if it is still active (SET-4)."""
    if p.invite_code_id is None:
        raise AppError("invite_required", "Enter your invite code first", 409)
    invite = await session.get(InviteCode, p.invite_code_id)
    if invite is None or not invite.is_active:
        p.invite_code_id = p.invite_code_at = p.pending_email = None
        await session.commit()
        raise AppError("invite_inactive", "This invite code is no longer active. Enter a valid one.", 409)
    return invite


async def request_code(session: AsyncSession, settings: Settings, user: User, raw_email: str | None = None) -> None:
    """Steps 2 and "Resend code": email a fresh verification code. `raw_email` empty resends to the
    email already entered. Commits.

    The code is saved first and the transaction closed before the email goes out, so the database is
    never kept waiting for the mail server. If sending fails the code is removed again, which also
    means the failed attempt doesn't count against the hourly limit (EXT-15)."""
    await _must_be_unlinked(session, user)
    p = await _progress(session, user.id)
    await _accepted_invite(session, p)
    email = normalize_email(raw_email) if raw_email is not None else p.pending_email
    if not email:
        raise AppError("email_required", "Enter the email of your UseMinute account", 409)
    if await session.scalar(select(DoppiLink.id).where(DoppiLink.email == email, DoppiLink.unlinked_at.is_(None))):
        raise AppError("email_taken", TAKEN, 409)  # LNK-5
    await _must_be_account(session, email)

    now = clock.now()
    sends = await _send_times(session, user.id)
    if sends and now - sends[-1] < RESEND_AFTER:
        wait = sends[-1] + RESEND_AFTER
        raise AppError("resend_wait", "You can ask for a new code in {seconds} s.", 429,
                       seconds=math.ceil((wait - now).total_seconds()), resend_at=wait.isoformat())
    if len(sends) >= CODES_PER_HOUR:
        wait = sends[0] + timedelta(hours=1)
        raise AppError("too_many_codes", "Too many codes were requested. Try again in {minutes} min.", 429,
                       minutes=math.ceil((wait - now).total_seconds() / 60), resend_at=wait.isoformat())

    code = f"{secrets.randbelow(10**6):06d}"
    previous = [a.id for a in await session.scalars(select(VerificationAttempt).where(
        VerificationAttempt.user_id == user.id, VerificationAttempt.used_at.is_(None), VerificationAttempt.cancelled_at.is_(None)))]
    if previous:
        await session.execute(update(VerificationAttempt).where(VerificationAttempt.id.in_(previous)).values(cancelled_at=now))
    attempt = VerificationAttempt(user_id=user.id, email=email, code_hash=hash_code(settings, user.id, email, code),
                                  sent_at=now, expires_at=now + CODE_TTL, wrong_count=0)
    session.add(attempt)
    before = p.pending_email
    p.pending_email = email
    bot = (await session.get(AppState, "bot")) or AppState(value={})
    bot_name, bot_username, language = bot.value.get("name"), bot.value.get("username"), user.language
    await session.commit()

    try:
        await mailer.send_verification(settings, email, code, language, bot_name, bot_username)
    except mailer.MailError:
        await session.execute(delete(VerificationAttempt).where(VerificationAttempt.id == attempt.id))
        await session.execute(update(LinkProgress).where(LinkProgress.user_id == user.id).values(pending_email=before))
        await session.commit()
        raise AppError("email_failed", "The email could not be sent. Please try again.", 502)


async def _must_be_account(session: AsyncSession, email: str) -> None:
    """The email must be an active account on UseMinute, so a typo is caught before a code goes out. Until
    the first sync has brought the account list there is nothing to check against."""
    if not await session.scalar(select(DoppiAccount.email).limit(1)):
        return
    account = await session.get(DoppiAccount, email)
    if account is None:
        raise AppError("email_unknown", "There is no UseMinute account with this email. Use the email you sign in to the UseMinute app with.")
    if not account.active:
        raise AppError("account_off", "This UseMinute account is switched off. Please contact us.", 409)


async def change_email(session: AsyncSession, user: User) -> None:
    """Back from the code step to correct a mistyped email (LNK-10). Commits."""
    p = await _progress(session, user.id)
    p.pending_email = None
    await session.execute(
        update(VerificationAttempt)
        .where(VerificationAttempt.user_id == user.id, VerificationAttempt.used_at.is_(None), VerificationAttempt.cancelled_at.is_(None))
        .values(cancelled_at=clock.now())
    )
    await session.commit()


@dataclass
class Linked:
    link: DoppiLink
    staff_id: int | None  # the staff member the invite code assigned the worker to, if it did


async def verify(session: AsyncSession, settings: Settings, user: User, raw_code: str | None) -> Linked:
    """Step 3: the code proves the worker reads that mailbox, and the email becomes their phone. Commits."""
    await _must_be_unlinked(session, user)
    p = await _progress(session, user.id)
    invite = await _accepted_invite(session, p)
    email = p.pending_email
    attempt = await _active_attempt(session, user.id, email) if email else None
    now = clock.now()
    if attempt is None:
        raise AppError("code_cancelled", "This code no longer works. Ask for a new one.", 410)
    if attempt.expires_at <= now:
        raise AppError("code_expired", "This code has expired. Ask for a new one.", 410)
    code = "".join(ch for ch in (raw_code or "") if ch.isdigit())
    if not hmac.compare_digest(hash_code(settings, user.id, email, code), attempt.code_hash):
        attempt.wrong_count += 1
        if attempt.wrong_count >= MAX_WRONG_CODES:
            attempt.cancelled_at = now  # LNK-8
            await session.commit()
            raise AppError("code_cancelled", "Too many wrong entries. Ask for a new code.", 410)
        left = MAX_WRONG_CODES - attempt.wrong_count
        await session.commit()
        raise AppError("code_wrong", "Wrong code. Check the email and try again.", attempts_left=left)

    if await session.scalar(select(DoppiLink.id).where(DoppiLink.email == email, DoppiLink.unlinked_at.is_(None))):
        raise AppError("email_taken", TAKEN, 409)
    attempt.used_at = now
    return await _create_link(session, settings, user, p, invite, email)


async def link_company_phone(session: AsyncSession, settings: Settings, user: User, raw_invite: str | None,
                             raw_phone_id: str | None, raw_email: str | None) -> Linked:
    """A phone the company handed out. The QR code that comes with it carries the invite code, the phone's
    ID and the UseMinute email it records under; scanning it stands in for the three steps above. No code
    goes to the email: that mailbox is the company's, the worker can't read it. Commits."""
    await _must_be_unlinked(session, user)
    phone_id = normalize_phone_id(raw_phone_id)
    email = normalize_email(raw_email)
    p = await _progress(session, user.id)
    invite = await _checked_invite(session, p, raw_invite)
    if await session.scalar(select(DoppiLink.id).where(DoppiLink.email == email, DoppiLink.unlinked_at.is_(None))):
        raise AppError("email_taken", TAKEN, 409)  # LNK-5
    await _must_be_account(session, email)
    # a code they asked for on the "Own phone" form before scanning is of no use any more
    await session.execute(
        update(VerificationAttempt)
        .where(VerificationAttempt.user_id == user.id, VerificationAttempt.used_at.is_(None), VerificationAttempt.cancelled_at.is_(None))
        .values(cancelled_at=clock.now())
    )
    return await _create_link(session, settings, user, p, invite, email, phone_id)


async def _create_link(session: AsyncSession, settings: Settings, user: User, p: LinkProgress, invite: InviteCode,
                       email: str, phone_id: str | None = None) -> Linked:
    """The email becomes the worker's phone. `phone_id`: a company phone, linked by its QR code. Commits."""
    now = clock.now()
    link = DoppiLink(user_id=user.id, email=email, invite_code_id=invite.id, verified_at=now, keep_recordings=True, phone_id=phone_id)
    session.add(link)
    try:
        await session.flush()
    except IntegrityError:  # the unique index is the last word on "one email, one user"
        await session.rollback()
        raise AppError("email_taken", TAKEN, 409)

    # The phone exists from now on, even before UseMinute has recordings for it (LNK-12)
    if await session.get(Phone, email) is None:
        session.add(Phone(email=email, recordings=0))
    # Rejections from before the link are in the app; the chat gets only new ones
    await session.execute(
        update(Recording)
        .where(Recording.email == email, Recording.status == REC_REJECTED, Recording.rejection_notified_at.is_(None))
        .values(rejection_notified_at=now)
    )
    staff = await _assign_from_invite(session, settings, user, invite)
    await session.delete(p)
    audit.record(session, user.id, "link.created", target_user_id=user.id, entity="link", entity_id=link.id,
                 email=email, invite_code=invite.code, **({"phone_id": phone_id, "method": "company_phone"} if phone_id else {}))
    if staff is not None:
        notify.assigned(session, user, staff)
    await session.commit()
    return Linked(link, staff.id if staff else None)


async def _assign_from_invite(session: AsyncSession, settings: Settings, user: User, invite: InviteCode) -> User | None:
    """USR-11, SET-6: a code that belongs to a staff member assigns the worker to them. An assignment an
    Admin already made is left alone, and nobody becomes their own staff member (USR-15)."""
    if not invite.staff_id or invite.staff_id == user.id:
        return None
    has_staff = await session.scalar(
        select(StaffAssignment.id).where(StaffAssignment.worker_id == user.id, StaffAssignment.ended_at.is_(None))
    )
    staff = await session.get(User, invite.staff_id)
    if has_staff or staff is None or staff.is_blocked or not roles.is_staff(staff, settings):
        return None
    session.add(StaffAssignment(worker_id=user.id, staff_id=staff.id, started_at=clock.now(), set_by_id=None, source="invite_code"))
    audit.record(session, None, "staff.assigned", target_user_id=user.id, entity="user", entity_id=user.id,
                 staff_id=staff.id, source="invite_code", invite_code=invite.code)
    return staff


# ---- logging out of the linked email, to link another one


SWITCH_REASON_MAX = 300
DECLINE_SHOWN = timedelta(days=14)


async def account_active(session: AsyncSession, email: str) -> bool:
    """Whether UseMinute still has this account switched on. Before the first sync nothing is known, so it
    counts as on; once the account list is in, an email missing from it is off like a switched-off one."""
    account = await session.get(DoppiAccount, email)
    if account is not None:
        return account.active
    return not await session.scalar(select(DoppiAccount.email).limit(1))


async def open_switch(session: AsyncSession, user_id: int) -> EmailSwitchRequest | None:
    return await session.scalar(select(EmailSwitchRequest).where(
        EmailSwitchRequest.user_id == user_id, EmailSwitchRequest.decided_at.is_(None)))


def switch_out(r: EmailSwitchRequest | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "email": r.email, "reason": r.reason, "created_at": r.created_at.isoformat(),
            "outcome": r.outcome, "decided_at": r.decided_at.isoformat() if r.decided_at else None}


async def _linked_state(session: AsyncSession, user: User, link: DoppiLink) -> dict:
    """The linked email, whether UseMinute still has it on, and where a request to switch it stands."""
    latest = await session.scalar(
        select(EmailSwitchRequest).where(EmailSwitchRequest.user_id == user.id, EmailSwitchRequest.email == link.email)
        .order_by(EmailSwitchRequest.created_at.desc(), EmailSwitchRequest.id.desc()).limit(1))
    active = await account_active(session, link.email)
    return {
        "step": "linked",
        "email": link.email,
        "phone_id": link.phone_id,  # a company phone, linked by its QR code
        "linked_at": link.verified_at.isoformat(),
        # Off on UseMinute: the worker may log out on their own. On: an Admin approves a switch first
        "account_active": active,
        "can_leave": not active,
        "switch_request": switch_out(latest if latest and latest.decided_at is None else None),
        # Shown once so a declined request doesn't silently vanish; the bot told them as well
        "switch_declined": switch_out(latest if latest and latest.outcome == "declined"
                                      and clock.now() - latest.decided_at < DECLINE_SHOWN else None),
    }


async def release(session: AsyncSession, link: DoppiLink, actor_id: int | None, *, keep_recordings: bool = True,
                  outcome: str = "closed", carry_invite: bool = False) -> None:
    """End a link: the email is free again and an open switch request is closed with `outcome`. With
    `carry_invite` the worker goes straight to the email step with the invite code they linked with,
    as long as it is still active, instead of having to ask for a new one. Doesn't commit."""
    now = clock.now()
    link.unlinked_at = now
    link.unlinked_by_id = actor_id
    link.keep_recordings = keep_recordings
    pending = await open_switch(session, link.user_id)
    if pending is not None:
        pending.decided_at, pending.decided_by_id, pending.outcome = now, actor_id, outcome
    progress = await session.get(LinkProgress, link.user_id)
    invite = await session.get(InviteCode, link.invite_code_id) if carry_invite and link.invite_code_id else None
    if invite is not None and invite.is_active:
        if progress is None:
            progress = LinkProgress(user_id=link.user_id, wrong_codes=0)
            session.add(progress)
        progress.invite_code_id, progress.invite_code_at = invite.id, now
        progress.wrong_codes, progress.locked_until, progress.pending_email = 0, None, None
    elif progress is not None:
        progress.invite_code_id = progress.invite_code_at = progress.pending_email = None
    await session.flush()


async def _linked(session: AsyncSession, user: User) -> DoppiLink:
    link = await current_link(session, user.id)
    if link is None:
        raise AppError("not_linked", "No UseMinute email is linked", 409)
    return link


async def leave(session: AsyncSession, settings: Settings, user: User) -> str:
    """Log out of a UseMinute email that UseMinute has switched off, so another one can be linked. Its
    recordings stay in the worker's earnings. An active email needs an Admin's approval instead
    (`request_switch`). Returns the email. Commits."""
    link = await _linked(session, user)
    if await account_active(session, link.email):
        raise AppError("switch_needs_approval",
                       "Your UseMinute account is active, so an administrator has to approve the switch. Send a request.", 409)
    email = link.email
    await release(session, link, user.id, outcome="closed", carry_invite=True)
    audit.record(session, user.id, "link.left", target_user_id=user.id, entity="link", entity_id=link.id,
                 email=email, reason="account_off")
    await notify.left_switched_off(session, settings, user, email)
    await session.commit()
    return email


async def request_switch(session: AsyncSession, settings: Settings, user: User, reason: str | None) -> EmailSwitchRequest:
    """Ask the Admins to log this worker out of their active UseMinute email. One open request at a time. Commits."""
    link = await _linked(session, user)
    if not await account_active(session, link.email):
        raise AppError("switch_not_needed", "This UseMinute account is switched off, so you can log out without asking.", 409)
    if await open_switch(session, user.id):
        raise AppError("switch_pending", "Your request is already waiting for an administrator", 409)
    text = " ".join((reason or "").split())[:SWITCH_REASON_MAX]
    r = EmailSwitchRequest(user_id=user.id, email=link.email, reason=text, created_at=clock.now())
    session.add(r)
    await session.flush()
    audit.record(session, user.id, "link.switch_requested", target_user_id=user.id, entity="switch_request",
                 entity_id=r.id, email=link.email, reason=text)
    await notify.switch_requested(session, settings, user, r)
    await session.commit()
    return r


async def cancel_switch(session: AsyncSession, user: User) -> None:
    """The worker changed their mind. Commits."""
    r = await open_switch(session, user.id)
    if r is None:
        raise AppError("switch_not_found", "There is no request waiting", 409)
    r.decided_at, r.decided_by_id, r.outcome = clock.now(), user.id, "cancelled"
    audit.record(session, user.id, "link.switch_cancelled", target_user_id=user.id, entity="switch_request", entity_id=r.id)
    await session.commit()


async def recordings_found(session: AsyncSession, email: str) -> int:
    return int(await session.scalar(select(func.count()).select_from(Recording).where(Recording.email == email)) or 0)
