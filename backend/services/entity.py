"""Company workers ("Entity"): people who record with a camera or phone the company hands them each day.
They log in with the Unique ID on their badge instead of a UseMinute email, and see only hours: which
camera they wore on which day, its accepted, pending and rejected time and the reasons for rejections.
No money, and no videos.

Their days come from the camera bot (humanola-report, GET /api/v1/export/participants/{id}), copied into
`entity_days` and refreshed when they look and the copy is older than FRESH. A phone's day lists the
UseMinute emails it recorded under in that time, so the worker's recordings are the ones of those emails
recorded inside that window; other cameras bring the platform's counted hours, shown as accepted.
"""

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import clock, db
from backend.config import Settings
from backend.errors import AppError
from backend.models import REC_REJECTED, DoppiLink, EntityAttempt, EntityDay, EntityLink, EntitySync, LinkProgress, Recording, User
from backend.services import amounts, audit
from backend.services.amounts import STATUSES, Split

log = logging.getLogger(__name__)

FRESH = timedelta(minutes=10)
# A login with a Unique ID lasts this long; then the worker logs in again
SESSION = timedelta(hours=1)
# A tap on the refresh button asks again unless the copy is newer than this
TAP_GAP = timedelta(seconds=15)
ID_LENGTH = (1, 12)
# An ID is a short number, so it must not be guessable by trying one after another: this many wrong IDs
# in a row lock the user's login form for a while (as wrong invite codes do, LNK-2)
MAX_WRONG_IDS = 5
ID_LOCK = timedelta(minutes=15)
# Wrong IDs count together while each comes within this long of the one before. Logging in with a right
# ID does not clear the count: otherwise one known ID, typed between guesses, would keep the lock away
WRONG_FORGOTTEN = timedelta(hours=1)
MS_PER_HOUR = 3_600_000


class ReportError(Exception):
    """The camera bot didn't answer, or refused the key."""


def clean_id(raw: str | None) -> str:
    """Digits only, any length the company uses; spaces are ignored."""
    pid = "".join((raw or "").split())
    if not pid.isdigit() or not ID_LENGTH[0] <= len(pid) <= ID_LENGTH[1]:
        raise AppError("entity_id_invalid", "A Unique ID is digits only, as on your badge")
    return pid


def enabled(settings: Settings) -> bool:
    return bool(settings.report_url and settings.report_api_key)


def live():
    """A login that is still on: not logged out and less than SESSION old. Older rows stay open in the
    table until a write closes them (expire), so every read asks this, never `unlinked_at IS NULL` alone."""
    return and_(EntityLink.unlinked_at.is_(None), EntityLink.linked_at > clock.now() - SESSION)


async def current(session: AsyncSession, user_id: int) -> EntityLink | None:
    return await session.scalar(select(EntityLink).where(EntityLink.user_id == user_id, live()))


async def expire(session: AsyncSession, *, everyone: bool = False) -> int:
    """Close the logins older than SESSION (all open ones with `everyone`), as ended by time: no one logged
    them out. Returns how many."""
    now = clock.now()
    q = select(EntityLink).where(EntityLink.unlinked_at.is_(None))
    if not everyone:
        q = q.where(EntityLink.linked_at <= now - SESSION)
    rows = list(await session.scalars(q))
    for link in rows:
        link.unlinked_at = now if everyone else min(now, link.linked_at + SESSION)
        audit.record(session, None, "entity.expired", target_user_id=link.user_id, entity="entity_link",
                     entity_id=link.id, participant_id=link.participant_id)
    return len(rows)


async def ended(session: AsyncSession, user_id: int) -> bool:
    """The user's last Unique ID login ran out (rather than them or an admin logging out)."""
    last = await session.scalar(select(EntityLink).where(EntityLink.user_id == user_id).order_by(EntityLink.id.desc()).limit(1))
    return last is not None and (last.unlinked_at is None or last.unlinked_by_id is None) and not await current(session, user_id)


async def fetch(settings: Settings, pid: str) -> dict | None:
    """The ID's camera days from the camera bot; None when it has never worn a camera."""
    url = settings.report_url.rstrip("/") + f"/api/v1/export/participants/{pid}"
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            r = await http.get(url, headers={"X-API-Key": settings.report_api_key})
    except httpx.HTTPError as e:
        raise ReportError(f"The camera bot didn't answer: {type(e).__name__}") from e
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise ReportError(f"The camera bot answered {r.status_code}")
    return r.json()


def _moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


async def store(session: AsyncSession, pid: str, data: dict | None) -> None:
    """Replace the ID's days with what the camera bot sent."""
    now = clock.now()
    await session.execute(delete(EntityDay).where(EntityDay.participant_id == pid))
    for d in (data or {}).get("days", []):
        shift = d.get("shift") or {}
        session.add(EntityDay(
            participant_id=pid, day=date.fromisoformat(d["date"]), camera=d["camera"], camera_type=d.get("camera_type"),
            phone=bool(d.get("phone")), shift=shift.get("number"), shift_start=shift.get("start"), shift_end=shift.get("end"),
            window_from=_moment(d["from"]), window_to=_moment(d["to"]),
            emails=[{**e, "email": e["email"].strip().lower()} for e in d.get("emails") or []], hours=d.get("hours"),
        ))
    sync = await session.get(EntitySync, pid) or EntitySync(participant_id=pid)
    sync.synced_at = sync.tried_at = now
    sync.error = None
    sync.first_day = date.fromisoformat(data["first_day"]) if data and data.get("first_day") else None
    session.add(sync)


async def _failed(pid: str, error: str) -> None:
    async with db.WriteSession() as s:
        sync = await s.get(EntitySync, pid) or EntitySync(participant_id=pid)
        sync.tried_at, sync.error = clock.now(), error
        s.add(sync)
        await s.commit()


async def refresh(settings: Settings, pid: str, *, force: bool = False) -> bool:
    """Ask the camera bot again when the copy is older than FRESH, or, with `force` (the refresh button),
    older than TAP_GAP. A failure keeps the copy and is remembered, so the screen can say how old it is; the
    next look tries again after a minute. False when the camera bot didn't answer."""
    async with db.ReadSession() as s:
        sync = await s.get(EntitySync, pid)
    now = clock.now()
    if sync and sync.synced_at and now - sync.synced_at < (TAP_GAP if force else FRESH):
        return True
    if not force and sync and sync.error and sync.tried_at and now - sync.tried_at < timedelta(minutes=1):
        return False
    try:
        data = await fetch(settings, pid)
    except ReportError as e:
        log.warning("Camera days of %s: %s", pid, e)
        await _failed(pid, str(e))
        return False
    async with db.WriteSession() as s:
        await store(s, pid, data)
        await s.commit()
    return True


# ---- logging in and out


async def check_login(session: AsyncSession, settings: Settings, user: User, raw: str | None) -> str:
    """What has to hold before the camera bot is asked: the company login is on, the user isn't logged in to
    an ID or a UseMinute email, and nobody else has this ID."""
    if not enabled(settings):
        raise AppError("entity_off", "Company login isn't set up yet. Please contact an administrator.", 409)
    pid = clean_id(raw)
    await expire(session)
    if await current(session, user.id):
        raise AppError("entity_linked", "You are already logged in with a Unique ID", 409)
    if await session.scalar(select(DoppiLink.id).where(DoppiLink.user_id == user.id, DoppiLink.unlinked_at.is_(None))):
        raise AppError("email_linked", "You are logged in with a UseMinute email. Log out of it first.", 409)
    taken = await session.scalar(select(EntityLink.user_id).where(EntityLink.participant_id == pid, live()))
    if taken is not None:
        raise AppError("entity_taken", "This Unique ID is already used by another account. Please contact an administrator.", 409)
    return pid


def _locked(until: datetime, now: datetime) -> AppError:
    minutes = max(math.ceil((until - now).total_seconds() / 60), 1)
    return AppError("entity_locked", "Too many wrong IDs. Try again in {minutes} min.", 429, minutes=minutes, locked_until=until.isoformat())


async def _must_not_be_locked(session: AsyncSession, user: User) -> None:
    attempt = await session.get(EntityAttempt, user.id)
    now = clock.now()
    if attempt is not None and attempt.locked_until and attempt.locked_until > now:
        raise _locked(attempt.locked_until, now)


async def _wrong_id(session: AsyncSession, user: User) -> None:
    """Count an ID nobody has, or one that is somebody else's right now. The fifth locks the form (and is
    answered with that instead); a login in between doesn't start the count over. Commits."""
    attempt = await session.get(EntityAttempt, user.id)
    if attempt is None:
        attempt = EntityAttempt(user_id=user.id, wrong=0)
        session.add(attempt)
    now = clock.now()
    if attempt.wrong_at is not None and now - attempt.wrong_at > WRONG_FORGOTTEN:
        attempt.wrong = 0
    attempt.wrong += 1
    attempt.wrong_at = now
    if attempt.wrong < MAX_WRONG_IDS:
        await session.commit()
        return
    attempt.wrong, attempt.locked_until = 0, now + ID_LOCK
    audit.record(session, user.id, "entity.locked", target_user_id=user.id, entity="user", entity_id=user.id)
    await session.commit()
    raise _locked(attempt.locked_until, now)


async def login(session: AsyncSession, settings: Settings, user: User, raw: str | None) -> EntityLink:
    """Log in with a Unique ID. The camera bot must know it: an ID that never wore a camera is most likely
    a typo. Nothing waits on the database while the camera bot answers."""
    await _must_not_be_locked(session, user)
    try:
        pid = await check_login(session, settings, user, raw)
    except AppError as e:
        if e.code == "entity_taken":
            await _wrong_id(session, user)
        raise
    await session.commit()
    try:
        data = await fetch(settings, pid)
    except ReportError as e:
        log.warning("Company login %s: %s", pid, e)
        raise AppError("entity_unavailable", "We couldn't check this ID right now. Please try again in a minute.", 502)
    if data is None:
        await _wrong_id(session, user)
        raise AppError("entity_unknown", "We couldn't find this ID. Check the number on your badge, or ask your supervisor.", 404)
    pid = await check_login(session, settings, user, pid)  # again, in the write transaction
    link = EntityLink(user_id=user.id, participant_id=pid, linked_at=clock.now())
    session.add(link)
    await session.execute(delete(LinkProgress).where(LinkProgress.user_id == user.id))
    await store(session, pid, data)
    audit.record(session, user.id, "entity.login", target_user_id=user.id, entity="entity_link", participant_id=pid)
    await session.commit()
    return link


async def logout(session: AsyncSession, user: User, actor: User | None = None) -> None:
    link = await current(session, user.id)
    if link is None:
        raise AppError("entity_not_linked", "You are not logged in with a Unique ID", 409)
    link.unlinked_at = clock.now()
    link.unlinked_by_id = (actor or user).id
    audit.record(session, (actor or user).id, "entity.logout", target_user_id=user.id, entity="entity_link",
                 entity_id=link.id, participant_id=link.participant_id)
    await session.commit()


# ---- hours


@dataclass
class DayHours:
    """One camera on one day: the worker's recordings on it, by review status."""

    row: EntityDay
    split: Split = field(default_factory=Split)
    recordings: list[Recording] = field(default_factory=list)


def _windows(rows: list[EntityDay]) -> list[tuple[str, datetime, datetime, int]]:
    """(email, from, to, index of the row) for every phone email window."""
    out = []
    for i, r in enumerate(rows):
        for e in r.emails or []:
            start, end = _moment(e.get("from")) or r.window_from, _moment(e.get("to")) or r.window_to
            out.append((e["email"], start, end, i))
    return out


async def day_hours(session: AsyncSession, pid: str, start: date | None, end: date | None, *, with_rows: bool = False) -> list[DayHours]:
    """The ID's camera days in start..end, oldest first, each with its recordings' time by status. Cameras
    that aren't phones count the platform's hours as accepted."""
    q = select(EntityDay).where(EntityDay.participant_id == pid)
    if start is not None:
        q = q.where(EntityDay.day >= start)
    if end is not None:
        q = q.where(EntityDay.day <= end)
    rows = list(await session.scalars(q.order_by(EntityDay.day, EntityDay.window_from, EntityDay.camera)))
    out = [DayHours(r) for r in rows]
    for d in out:
        if not d.row.phone and d.row.hours:
            d.split.ms["accepted"] += int(round(d.row.hours * MS_PER_HOUR))
    windows = _windows(rows)
    if not windows:
        return out
    emails = sorted({w[0] for w in windows})
    lo, hi = min(w[1] for w in windows), max(w[2] for w in windows)
    if with_rows:
        found = await session.scalars(select(Recording).where(
            Recording.email.in_(emails), Recording.recorded_at >= lo, Recording.recorded_at < hi))
        recs = [(r.email, r.recorded_at, r.status, r.duration_ms, r) for r in found]
    else:
        found = await session.execute(select(Recording.email, Recording.recorded_at, Recording.status, Recording.duration_ms).where(
            Recording.email.in_(emails), Recording.recorded_at >= lo, Recording.recorded_at < hi))
        recs = [(*row, None) for row in found.all()]
    by_email = defaultdict(list)
    for w in windows:
        by_email[w[0]].append(w)
    for email, at, status, ms, rec in recs:
        hit = next((w for w in by_email[email] if w[1] <= at < w[2]), None)
        if hit is None or status not in STATUSES:
            continue
        d = out[hit[3]]
        d.split.ms[status] += int(ms or 0)
        d.split.counts[status] += 1
        if rec is not None:
            d.recordings.append(rec)
    return out


def split_out(split: Split) -> dict:
    total = split.total_ms
    out = {"minutes": total / amounts.MS_PER_MINUTE, "recordings": sum(split.counts.values())}
    for s in STATUSES:
        out[s] = {"minutes": split.minutes(s), "recordings": split.counts[s],
                  "percent": round(split.ms[s] / total * 100, 1) if total else 0.0}
    return out


def camera_out(d: DayHours) -> dict:
    r = d.row
    return {
        "camera": r.camera,
        "camera_type": r.camera_type,
        "phone": r.phone,
        "shift": {"number": r.shift, "start": r.shift_start, "end": r.shift_end} if r.shift else None,
        # cameras: hours counted by the platform, None until it has them
        "hours": None if r.phone else r.hours,
        **split_out(d.split),
    }


async def _sync_info(session: AsyncSession, pid: str) -> dict:
    sync = await session.get(EntitySync, pid)
    return {
        "synced_at": sync.synced_at.isoformat() if sync and sync.synced_at else None,
        "first_day": sync.first_day.isoformat() if sync and sync.first_day else None,
        "stale": bool(sync and sync.error),
    }


async def _linked(session: AsyncSession, user: User) -> EntityLink:
    link = await current(session, user.id)
    if link is None:
        raise AppError("entity_not_linked", "You are not logged in with a Unique ID", 409)
    return link


async def progress(session: AsyncSession, user: User, start: date | None, end: date | None) -> dict:
    """The total for the period, and how many days and which cameras it covers."""
    link = await _linked(session, user)
    days = await day_hours(session, link.participant_id, start, end)
    total = Split()
    for d in days:
        total.add(d.split)
    cameras = sorted({d.row.camera for d in days})
    worn = await session.scalars(select(EntityDay.day).where(EntityDay.participant_id == link.participant_id).distinct())
    return {
        "participant_id": link.participant_id,
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "total": split_out(total),
        "days": len({d.row.day for d in days}),
        "cameras": cameras,
        # every day the ID wore a camera, for marking them in the calendar
        "worn": sorted(d.isoformat() for d in worn),
        **await _sync_info(session, link.participant_id),
    }


async def days(session: AsyncSession, user: User, start: date | None, end: date | None, limit: int = 30, offset: int = 0) -> dict:
    """Day by day, newest first: the cameras worn that day with their time."""
    link = await _linked(session, user)
    rows = await day_hours(session, link.participant_id, start, end)
    by_day: dict[date, list[DayHours]] = defaultdict(list)
    for d in rows:
        by_day[d.row.day].append(d)
    ordered = sorted(by_day, reverse=True)
    out = []
    for day in ordered[offset:offset + limit]:
        total = Split()
        for d in by_day[day]:
            total.add(d.split)
        out.append({"day": day.isoformat(), "cameras": [camera_out(d) for d in by_day[day]], **split_out(total)})
    return {"days": out, "has_more": len(ordered) > offset + limit, **await _sync_info(session, link.participant_id)}


async def recordings(session: AsyncSession, user: User, day: date) -> dict:
    """The worker's recordings on one day with UseMinute's reason for each rejection. No videos: company
    workers see why, not the footage."""
    link = await _linked(session, user)
    out = []
    for d in await day_hours(session, link.participant_id, day, day, with_rows=True):
        for r in d.recordings:
            out.append({
                "id": r.id,
                "camera": d.row.camera,
                "recorded_at": r.recorded_at.isoformat(),
                "minutes": r.duration_ms / amounts.MS_PER_MINUTE,
                "status": r.status,
                "reason": r.rejection_reason or None,
                "verdict": r.verdict if r.status == REC_REJECTED else None,
                "flagged_videos": r.flagged_videos,
                "videos": r.chunks,
                "task": r.task_name,
            })
    out.sort(key=lambda x: x["recorded_at"], reverse=True)
    return {"recordings": out}


async def last(session: AsyncSession, user_id: int) -> EntityLink | None:
    """The user's latest login with a Unique ID, whether or not it is still on."""
    q = select(EntityLink).where(EntityLink.user_id == user_id).order_by(EntityLink.linked_at.desc(), EntityLink.id.desc())
    return await session.scalar(q.limit(1))


async def last_ids(session: AsyncSession) -> dict[int, str]:
    """user id → the Unique ID they last logged in with, for everyone who ever did: the company workers.
    A login lasts an hour (SESSION), so who is logged in right now says little about who they are."""
    q = select(EntityLink.user_id, EntityLink.participant_id).order_by(EntityLink.linked_at, EntityLink.id)
    return dict((await session.execute(q)).all())  # a later login replaces an earlier one


async def ids_of(session: AsyncSession, user_ids) -> dict[int, str]:
    """user id → current Unique ID."""
    q = select(EntityLink.user_id, EntityLink.participant_id).where(live())
    if user_ids is not None:
        q = q.where(EntityLink.user_id.in_(list(user_ids)))
    return dict((await session.execute(q)).all())

