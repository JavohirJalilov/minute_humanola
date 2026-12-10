"""The invite code (section 10.1): the code a worker types in the Minute Data app when they sign up there.

There is one code at a time. Every worker who logged in with their email sees it in the app, with a button
to copy it; the Super Admin changes it in Settings. Earlier codes stay in the table, switched off, so the
history of who linked with which code is kept.
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend import clock, roles
from backend.config import Settings
from backend.errors import AppError, forbidden
from backend.models import InviteCode, User
from backend.services import audit

INVITE_FORMAT_HINT = "A code is 8 characters: Latin letters and digits"


async def current(session: AsyncSession) -> InviteCode | None:
    """The invite code in force: the active one set last."""
    return await session.scalar(
        select(InviteCode).where(InviteCode.is_active).order_by(InviteCode.created_at.desc(), InviteCode.id.desc()).limit(1))


async def current_code(session: AsyncSession) -> str | None:
    invite = await current(session)
    return invite.code if invite else None


async def replace(session: AsyncSession, settings: Settings, actor: User, code: str | None) -> InviteCode:
    """The Super Admin sets the invite code: 8 Latin letters and digits, case and spaces around it ignored.
    Every earlier code is switched off. Commits."""
    from backend.services.linking import INVITE_FORMAT, normalize_invite  # linking reads the current code from here

    if not roles.is_super_admin(actor, settings):
        raise forbidden("Only the Super Admin can change the invite code", "super_admin_only")
    value = normalize_invite(code)
    if not INVITE_FORMAT.match(value):
        raise AppError("code_format", INVITE_FORMAT_HINT)
    before = await current(session)
    if before is not None and before.code == value:
        return before
    now = clock.now()
    await session.execute(update(InviteCode).where(InviteCode.is_active).values(is_active=False))
    invite = await session.scalar(select(InviteCode).where(InviteCode.code == value))
    if invite is None:
        invite = InviteCode(code=value, label="", staff_id=None, created_by_id=actor.id)
        session.add(invite)
    # set again after an earlier one: it is the newest from now on
    invite.is_active, invite.created_at, invite.created_by_id = True, now, actor.id
    await session.flush()
    audit.record(session, actor.id, "settings.invite_code.changed", entity="invite_code", entity_id=invite.id,
                 code=value, before=before.code if before else None)
    await session.commit()
    return invite


async def shown(session: AsyncSession) -> dict | None:
    """The current code for Settings: who set it and when."""
    invite = await current(session)
    if invite is None:
        return None
    by = await session.get(User, invite.created_by_id) if invite.created_by_id else None
    return {"code": invite.code, "changed_by": by.full_name if by else None, "changed_at": invite.created_at.isoformat()}
