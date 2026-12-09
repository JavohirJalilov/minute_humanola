"""Logging out of a linked UseMinute email to link another: on your own while UseMinute has the account
switched off, with an Admin's approval while it is active."""

from sqlalchemy import select

from backend import clock, db
from backend.models import DoppiAccount, DoppiLink, EmailSwitchRequest
from tests.conftest import add_code, add_recording, auth, outbox_rows

OLD = "cam-01@example.com"  # ali's, from the team fixture
NEW = "cam-09@example.com"
OFF = "halimovabdumannon99@gmail.com"


async def add_accounts(rows: dict[str, bool]) -> None:
    async with db.WriteSession() as s:
        for email, on in rows.items():
            s.add(DoppiAccount(email=email, active=on, uploads=0, duration_ms=0, synced_at=clock.now()))
        await s.commit()


async def state(client, user) -> dict:
    r = await client.get("/api/link", headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


async def post(client, user, path: str, **body):
    return await client.post(f"/api/link/{path}", json=body, headers=auth(user))


async def current_email(user) -> str | None:
    async with db.ReadSession() as s:
        return await s.scalar(select(DoppiLink.email).where(DoppiLink.user_id == user.id, DoppiLink.unlinked_at.is_(None)))


async def test_switched_off_email_lets_the_worker_log_out_and_link_another(client, mailbox, team):
    code = await add_code()
    async with db.WriteSession() as s:  # ali linked with that invite code
        row = await s.scalar(select(DoppiLink).where(DoppiLink.user_id == team.ali.id))
        row.invite_code_id = code.id
        await s.commit()
    await add_accounts({OLD: False, NEW: True})
    await add_recording(OLD, 30)

    s = await state(client, team.ali)
    assert s["step"] == "linked" and s["account_active"] is False and s["can_leave"] is True

    r = await post(client, team.ali, "leave")
    assert r.status_code == 200, r.text
    # straight to the email step with the invite code used before: no new code needed
    assert r.json() == {"step": "email", "invite_code": "87GSGM84"}
    assert await current_email(team.ali) is None
    notes = await outbox_rows("link.left")  # every Admin, for the record
    assert {m.chat_id for m in notes} >= {team.admin.telegram_id, team.admin2.telegram_id}
    assert team.ali.telegram_id not in {m.chat_id for m in notes} and all(OLD in m.text for m in notes)
    # what was earned on the old email stays
    progress = (await client.get("/api/progress", headers=auth(team.ali))).json()
    assert progress["total"]["minutes"] == 30

    await post(client, team.ali, "email", email=NEW)
    r = await post(client, team.ali, "verify", code=mailbox.code)
    assert r.json()["step"] == "linked" and await current_email(team.ali) == NEW


async def test_active_email_needs_an_admin_to_approve(client, mailbox, team):
    await add_accounts({OLD: True, NEW: True})
    r = await post(client, team.ali, "leave")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "switch_needs_approval"
    assert await current_email(team.ali) == OLD

    r = await post(client, team.ali, "switch-request", reason="  New   phone ")
    assert r.status_code == 200, r.text
    req = r.json()["switch_request"]
    assert req["email"] == OLD and req["reason"] == "New phone"
    assert (await post(client, team.ali, "switch-request")).json()["detail"]["code"] == "switch_pending"
    told = await outbox_rows("link.switch_requested")
    assert {m.chat_id for m in told} >= {team.admin.telegram_id, team.admin2.telegram_id}

    users = (await client.get("/api/users", params={"filter": "switch"}, headers=auth(team.admin))).json()
    assert [row["id"] for row in users["rows"]] == [team.ali.id] and users["filters"]["switch"] == 1
    profile = (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.admin))).json()
    assert profile["switch_request"]["email"] == OLD and profile["actions"]["decide_switch"] is True

    # a worker can't answer their own request
    r = await client.post(f"/api/users/{team.ali.id}/switch-request", json={"approve": True}, headers=auth(team.ali))
    assert r.status_code == 403

    r = await client.post(f"/api/users/{team.ali.id}/switch-request", json={"approve": True}, headers=auth(team.admin))
    assert r.status_code == 200 and r.json() == {"outcome": "approved"}
    assert await current_email(team.ali) is None
    (note,) = await outbox_rows("link.switch_approved")
    assert note.chat_id == team.ali.telegram_id
    # no invite code was used for ali's link, so they start from the invite code
    assert (await state(client, team.ali))["step"] == "invite"


async def test_a_request_from_staff_is_under_email_switch_too(client, team):
    """The bot sends Admins to "Users → Email switch": a request must be there whatever the role of who asked."""
    from tests.conftest import link

    await link(team.staff, NEW)  # a staff member who also records
    await add_accounts({OLD: True, NEW: True})
    assert (await post(client, team.staff, "switch-request", reason="New phone")).status_code == 200
    users = (await client.get("/api/users", headers=auth(team.admin))).json()  # the Workers list, as it opens
    assert users["filters"]["switch"] == 1 and team.staff.id not in [row["id"] for row in users["rows"]]
    assert users["filters"]["no_staff"] == 2 and users["methods"] == {"email": 1, "id": 0, "phone": 2}  # of the workers only
    users = (await client.get("/api/users", params={"filter": "switch"}, headers=auth(team.admin))).json()
    assert [(row["id"], row["role"], row["switch"]) for row in users["rows"]] == [(team.staff.id, "staff", True)]
    assert users["tab"] == "workers" and users["filters"]["no_staff"] == 2  # the other numbers stay the list's
    assert (await post(client, team.ali, "switch-request")).status_code == 200
    users = (await client.get("/api/users", params={"filter": "switch"}, headers=auth(team.admin))).json()
    assert sorted(row["id"] for row in users["rows"]) == sorted([team.staff.id, team.ali.id]) and users["filters"]["switch"] == 2
    staff = (await client.get("/api/users", params={"tab": "staff"}, headers=auth(team.admin))).json()
    assert staff["rows"][0]["id"] == team.staff.id and staff["rows"][0]["switch"]  # and first in the Staff list


async def test_declined_request_keeps_the_email_and_is_shown(client, team):
    await add_accounts({OLD: True})
    await post(client, team.ali, "switch-request")
    r = await client.post(f"/api/users/{team.ali.id}/switch-request", json={"approve": False}, headers=auth(team.admin))
    assert r.json() == {"outcome": "declined"}
    assert await current_email(team.ali) == OLD
    s = await state(client, team.ali)
    assert s["switch_request"] is None and s["switch_declined"]["outcome"] == "declined"
    (note,) = await outbox_rows("link.switch_declined")
    assert note.chat_id == team.ali.telegram_id
    # they may ask again
    assert (await post(client, team.ali, "switch-request")).status_code == 200


async def test_worker_cancels_a_request(client, team):
    await post(client, team.ali, "switch-request")
    r = await post(client, team.ali, "switch-request/cancel")
    assert r.status_code == 200 and r.json()["switch_request"] is None
    assert (await post(client, team.ali, "switch-request/cancel")).json()["detail"]["code"] == "switch_not_found"
    async with db.ReadSession() as s:
        assert (await s.scalar(select(EmailSwitchRequest.outcome))) == "cancelled"


async def test_off_email_needs_no_request(client, team):
    await add_accounts({OLD: False})
    r = await post(client, team.ali, "switch-request")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "switch_not_needed"


async def test_admin_unlink_closes_an_open_request(client, team):
    await post(client, team.ali, "switch-request")
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert r.status_code == 200
    async with db.ReadSession() as s:
        assert (await s.scalar(select(EmailSwitchRequest.outcome))) == "closed"


async def test_switched_off_email_is_refused_on_the_email_step(client, mailbox, team):
    await add_code()
    await add_accounts({OFF: False, NEW: True})
    await post(client, team.bek, "invite", code="87GSGM84")
    r = await post(client, team.bek, "email", email="Halimovabdumannon99@gmail.com")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "account_off" and not mailbox.sent
    # they stay on the email step and can enter another one
    assert (await state(client, team.bek))["step"] == "email"
    assert (await post(client, team.bek, "email", email=NEW)).json()["step"] == "code"


async def test_unlinked_worker_cannot_leave_or_ask(client, team):
    for path in ("leave", "switch-request"):
        r = await post(client, team.bek, path)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "not_linked"
