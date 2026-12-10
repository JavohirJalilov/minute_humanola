"""Company phones (Settings): the phones the company hands out to record on.

An Admin adds each one with the ID on its label and the UseMinute email it records under. A worker links
such a phone by scanning its QR code (backend/services/linking.py), and only a phone listed here can be
linked that way: the QR code's words arrive from the worker's own phone, so they are checked against
this list instead of being believed.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import clock
from backend.config import Settings
from backend.errors import AppError, not_found
from backend.models import CompanyPhone, DoppiLink, User
from backend.services import audit, linking, people


async def add(session: AsyncSession, settings: Settings, actor: User, *, phone_id: str | None, email: str | None) -> CompanyPhone:
    """Add a phone. Its ID and its email each belong to one phone. Commits."""
    people.require_admin(actor, settings)
    pid, address = linking.normalize_phone_id(phone_id), linking.normalize_email(email)
    if await session.scalar(select(CompanyPhone.id).where(CompanyPhone.phone_id == pid)):
        raise AppError("phone_exists", "This phone ID is already added", 409)
    if await session.scalar(select(CompanyPhone.id).where(CompanyPhone.email == address)):
        raise AppError("phone_email_exists", "This email already belongs to another company phone", 409)
    phone = CompanyPhone(phone_id=pid, email=address, created_by_id=actor.id, created_at=clock.now())
    session.add(phone)
    await session.flush()
    audit.record(session, actor.id, "settings.company_phone.added", entity="company_phone", entity_id=phone.id,
                 code=pid, email=address)
    await session.commit()
    return phone


async def remove(session: AsyncSession, settings: Settings, actor: User, phone_pk: int) -> None:
    """Take a phone off the list: it can no longer be linked. A worker who has it linked stays linked. Commits."""
    people.require_admin(actor, settings)
    phone = await session.get(CompanyPhone, phone_pk)
    if phone is None:
        raise not_found("This company phone was not found")
    audit.record(session, actor.id, "settings.company_phone.removed", entity="company_phone", entity_id=phone.id,
                 code=phone.phone_id, email=phone.email)
    await session.delete(phone)
    await session.commit()


async def listing(session: AsyncSession) -> list[dict]:
    """Every company phone with who has it linked now, by its ID."""
    phones = list(await session.scalars(select(CompanyPhone).order_by(CompanyPhone.phone_id)))
    holders = {email: (uid, name) for email, uid, name in (await session.execute(
        select(DoppiLink.email, User.id, User.full_name).join(User, User.id == DoppiLink.user_id)
        .where(DoppiLink.unlinked_at.is_(None), DoppiLink.phone_id.is_not(None)))).all()}
    ids = {p.created_by_id for p in phones} - {None}
    names = dict((await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()) if ids else {}
    out = []
    for p in phones:
        holder = holders.get(p.email)
        out.append({"id": p.id, "phone_id": p.phone_id, "email": p.email, "created_by": names.get(p.created_by_id),
                    "created_at": p.created_at.isoformat(), "user": {"id": holder[0], "name": holder[1]} if holder else None})
    return out
