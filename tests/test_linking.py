"""Section 7.1: linking a UseMinute account (LNK-1..16), through the Web App API. No invite code is typed:
the email and the code sent to it are enough."""

from datetime import timedelta

from sqlalchemy import select

from backend import clock, db
from backend.models import AuditLog, DoppiAccount, DoppiLink, EntityLink, Phone, StaffAssignment, VerificationAttempt
from backend.services import mailer
from tests.conftest import add_code, add_phone, add_recording, add_user, assign, auth, link, outbox_rows

EMAIL = "cam-07@example.com"


async def step(client, user) -> dict:
    r = await client.get("/api/link", headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


async def post(client, user, path: str, **body):
    return await client.post(f"/api/link/{path}", json=body, headers=auth(user))


async def to_code_step(client, user, mailbox, email: str = EMAIL) -> str:
    r = await post(client, user, "email", email=email)
    assert r.status_code == 200, r.text
    return mailbox.code


async def test_email_then_code_links_the_phone(client, mailbox, team):
    await add_code()  # the invite code for the Minute Data app: shown once they are in, never asked for
    assert await step(client, team.bek) == {"step": "email", "locked_until": None, "attempts_left": 5}
    assert (await client.post("/api/link/invite", json={"code": "87GSGM84"}, headers=auth(team.bek))).status_code == 404  # no such step

    r = await post(client, team.bek, "email", email="  CAM-07@Example.com ")
    state = r.json()
    assert state["step"] == "code" and state["email"] == EMAIL and "invite_code" not in state  # LNK-4
    assert state["code_active"] is True
    assert mailbox.sent[-1]["to"] == EMAIL and len(mailbox.code) == 6 and mailbox.code.isdigit()  # LNK-6

    r = await post(client, team.bek, "verify", code=mailbox.code)
    assert r.status_code == 200 and r.json()["step"] == "linked" and r.json()["email"] == EMAIL
    assert r.json()["invite_code"] == "87GSGM84"  # now they see it, to sign up in the Minute Data app

    async with db.ReadSession() as s:
        row = await s.scalar(select(DoppiLink).where(DoppiLink.user_id == team.bek.id))
        assert (row.email, row.invite_code_id, row.unlinked_at) == (EMAIL, None, None)
        assert row.verified_at is not None
        assert await s.get(Phone, EMAIL) is not None
    # It appears in My Progress as one phone, identified by that email (LNK-12: even with no recordings yet)
    r = await client.get("/api/progress", headers=auth(team.bek))
    assert [p["email"] for p in r.json()["phones"]] == [EMAIL] and r.json()["total"]["minutes"] == 0
    (note,) = await outbox_rows("link.created")
    assert EMAIL in note.text and "You do not have any recordings yet" in note.text


async def test_linked_notice_counts_recordings_already_stored(client, mailbox, team):
    await add_code()
    await add_recording(EMAIL, 30)  # EXT-12: stored before anyone linked the email
    await add_recording(EMAIL, 45, "rejected")
    code = await to_code_step(client, team.bek, mailbox)
    await post(client, team.bek, "verify", code=code)
    (note,) = await outbox_rows("link.created")
    assert "Recordings found: <b>2</b>" in note.text
    r = await client.get("/api/progress", headers=auth(team.bek))
    assert r.json()["total"]["minutes"] == 75


async def test_email_must_look_like_an_email(client, mailbox, team):
    await add_code()
    for bad in ["", "cam-07", "cam@", "a b@example.com", "cam@example", "@example.com"]:
        r = await post(client, team.bek, "email", email=bad)
        assert r.status_code == 400 and r.json()["detail"]["code"] == "email_invalid", bad
    assert mailbox.sent == [] and (await step(client, team.bek))["step"] == "email"


async def test_email_linked_to_another_user_is_refused(client, mailbox, team):
    await add_code()
    r = await post(client, team.bek, "email", email="Cam-01@example.com")  # ali's
    assert r.status_code == 409 and r.json()["detail"]["code"] == "email_taken"  # LNK-5
    assert "administrator" in r.json()["detail"]["message"] and mailbox.sent == []


async def test_code_expires_after_10_minutes_and_works_once(client, mailbox, team):
    await add_code()
    code = await to_code_step(client, team.bek, mailbox)
    clock.shift(timedelta(minutes=10, seconds=1))
    r = await post(client, team.bek, "verify", code=code)
    assert r.status_code == 410 and r.json()["detail"]["code"] == "code_expired"  # LNK-6
    assert (await step(client, team.bek))["code_active"] is False

    r = await post(client, team.bek, "resend")
    assert r.status_code == 200 and mailbox.code != code or len(mailbox.sent) == 2
    assert (await post(client, team.bek, "verify", code=mailbox.code)).status_code == 200
    # usable once: the same code does nothing for anyone afterwards
    r = await post(client, team.bek, "verify", code=mailbox.code)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_linked"


async def test_an_older_code_stops_working_when_a_new_one_is_sent(client, mailbox, team):
    await add_code()
    first = await to_code_step(client, team.bek, mailbox)
    clock.shift(timedelta(seconds=61))
    await post(client, team.bek, "resend")
    second = mailbox.code
    if first != second:
        assert (await post(client, team.bek, "verify", code=first)).status_code == 400
    assert (await post(client, team.bek, "verify", code=second)).status_code == 200


async def test_resend_waits_60_seconds_and_stops_at_5_an_hour(client, mailbox, team):
    await add_code()
    await to_code_step(client, team.bek, mailbox)
    r = await post(client, team.bek, "resend")
    assert r.status_code == 429 and r.json()["detail"]["code"] == "resend_wait"  # LNK-7
    assert 0 < r.json()["detail"]["params"]["seconds"] <= 60
    for _ in range(4):
        clock.shift(timedelta(seconds=61))
        assert (await post(client, team.bek, "resend")).status_code == 200
    assert len(mailbox.sent) == 5
    clock.shift(timedelta(seconds=61))
    r = await post(client, team.bek, "resend")
    assert r.status_code == 429 and r.json()["detail"]["code"] == "too_many_codes"
    clock.shift(timedelta(minutes=56))  # an hour after the first one
    assert (await post(client, team.bek, "resend")).status_code == 200


async def test_five_wrong_entries_cancel_the_code(client, mailbox, team):
    await add_code()
    code = await to_code_step(client, team.bek, mailbox)
    wrong = "000000" if code != "000000" else "111111"
    for attempt in range(1, 5):
        r = await post(client, team.bek, "verify", code=wrong)
        assert r.status_code == 400 and r.json()["detail"]["code"] == "code_wrong"
        assert r.json()["detail"]["params"]["attempts_left"] == 5 - attempt
    r = await post(client, team.bek, "verify", code=wrong)
    assert r.status_code == 410 and r.json()["detail"]["code"] == "code_cancelled"  # LNK-8
    r = await post(client, team.bek, "verify", code=code)  # the right code is dead too
    assert r.status_code == 410
    state = await step(client, team.bek)
    assert state["step"] == "code" and state["code_active"] is False
    clock.shift(timedelta(seconds=61))
    await post(client, team.bek, "resend")
    assert (await post(client, team.bek, "verify", code=mailbox.code)).status_code == 200


async def test_going_back_to_correct_a_mistyped_email(client, mailbox, team):
    await add_code()
    wrong_code = await to_code_step(client, team.bek, mailbox, email="cam-70@example.com")
    r = await post(client, team.bek, "change-email")
    assert r.json() == {"step": "email", "locked_until": None, "attempts_left": 5}  # LNK-10
    clock.shift(timedelta(seconds=61))
    r = await post(client, team.bek, "email", email=EMAIL)
    assert r.json()["email"] == EMAIL
    assert (await post(client, team.bek, "verify", code=mailbox.code)).status_code == 200
    async with db.ReadSession() as s:
        assert (await s.scalar(select(DoppiLink.email).where(DoppiLink.user_id == team.bek.id))) == EMAIL
    assert wrong_code  # the first code went to the mistyped address and was never used


async def test_failed_email_shows_an_error_and_does_not_count(client, mailbox, team):
    await add_code()
    mailbox.fail = True
    for _ in range(6):  # more than the hourly limit: failures are not counted (EXT-15)
        r = await post(client, team.bek, "email", email=EMAIL)
        assert r.status_code == 502 and r.json()["detail"]["code"] == "email_failed"
    assert (await step(client, team.bek))["step"] == "email"
    async with db.ReadSession() as s:
        assert list(await s.scalars(select(VerificationAttempt))) == []
    mailbox.fail = False
    assert (await post(client, team.bek, "email", email=EMAIL)).status_code == 200  # and the retry works at once


async def test_the_code_is_stored_hashed(client, mailbox, team):
    await add_code()
    code = await to_code_step(client, team.bek, mailbox)
    async with db.ReadSession() as s:
        attempt = await s.scalar(select(VerificationAttempt))
    assert code not in attempt.code_hash and len(attempt.code_hash) == 64  # NFR-5


def test_the_email_is_in_the_workers_language_and_names_the_bot(settings):
    for lang, word in (("uz", "kodingiz"), ("ru", "код"), ("en", "code")):
        message = mailer.build(settings, EMAIL, "419302", lang, "Humanola Pay", "humanola_pay_bot")  # LNK-9
        body = message.get_content()
        assert "419302" in body and "Humanola Pay (@humanola_pay_bot)" in body and word in body
        assert "Humanola Pay" in message["Subject"] and "419302" in message["Subject"]


async def test_one_worker_links_one_email(client, mailbox, team):
    await add_code()
    r = await post(client, team.ali, "email", email=EMAIL)  # ali already has cam-01
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_linked"  # LNK-13
    assert (await step(client, team.ali)) | {"linked_at": None} == {
        "step": "linked", "email": "cam-01@example.com", "phone_id": None, "invite_code": "87GSGM84", "linked_at": None, "account_active": True,
        "can_leave": False, "switch_request": None, "switch_declined": None}


async def test_linking_assigns_nobody_to_a_staff_member(client, mailbox, team):
    """Staff members are assigned by an Admin in Users, whatever code there is."""
    await add_code("STAFF001", staff=team.staff2)
    await post(client, team.bek, "verify", code=await to_code_step(client, team.bek, mailbox))
    async with db.ReadSession() as s:
        assert await s.scalar(select(StaffAssignment).where(StaffAssignment.worker_id == team.bek.id)) is None
    assert not await outbox_rows("staff.assigned")


async def test_linking_fetches_from_doppi_right_away(client, mailbox, team, settings, monkeypatch):
    from backend.services import doppi

    calls = []

    async def run(settings, days=None):
        calls.append(days)
        return doppi.Stats()

    monkeypatch.setattr(doppi, "run", run)
    monkeypatch.setattr(type(settings), "doppi_configured", property(lambda self: True))
    await add_code()
    code = await to_code_step(client, team.bek, mailbox)
    await post(client, team.bek, "verify", code=code)
    assert calls == [None]  # LNK-11: the worker doesn't wait for the scheduled sync


async def test_a_replaced_account_keeps_its_recordings_in_the_earnings(client, mailbox, team):
    """LNK-14, LNK-15: the Admin unlinks the old email, the worker links the new one."""
    from tests.conftest import add_rate

    await add_rate(60_000)
    await add_code()
    await add_recording("cam-01@example.com", 60)
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={}, headers=auth(team.ali))
    assert r.status_code == 403  # a worker cannot unlink an email themselves
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={}, headers=auth(team.admin))
    assert r.status_code == 200 and r.json()["email"] == "cam-01@example.com"
    assert (await step(client, team.ali))["step"] == "email"

    code = await to_code_step(client, team.ali, mailbox, email="cam-01b@example.com")
    assert (await post(client, team.ali, "verify", code=code)).status_code == 200
    await add_recording("cam-01b@example.com", 30)
    r = await client.get("/api/payments/me", headers=auth(team.ali))
    body = r.json()
    assert body["summary"]["earned"] == 90_000  # 60 min under the old email + 30 under the new
    assert [(p["email"], p["current"]) for p in body["phones"]] == [("cam-01b@example.com", True), ("cam-01@example.com", False)]


async def test_an_email_linked_to_the_wrong_person_moves_with_its_recordings(client, mailbox, team):
    from tests.conftest import add_rate

    await add_rate(60_000)
    await add_code()
    await add_recording("cam-01@example.com", 60)
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={"keep_recordings": False}, headers=auth(team.admin))
    assert r.status_code == 200
    assert (await client.get("/api/payments/me", headers=auth(team.ali))).json()["summary"]["earned"] in (0, None)
    code = await to_code_step(client, team.bek, mailbox, email="cam-01@example.com")
    assert (await post(client, team.bek, "verify", code=code)).status_code == 200
    assert (await client.get("/api/payments/me", headers=auth(team.bek))).json()["summary"]["earned"] == 60_000


def test_the_sender_is_the_bots_name_with_a_plain_address(settings, monkeypatch):
    """SMTP_FROM written with a name ("UseMinute <x@…>") once produced a broken From line, so the email
    landed in spam or was dropped."""
    from email.utils import parseaddr

    monkeypatch.setattr(settings, "smtp_from", "UseMinute <codes@example.com>")
    message = mailer.build(settings, "worker@example.com", "123456", "uz", "Döppi Camera", "doppicambot")
    assert parseaddr(message["From"]) == ("Döppi Camera", "codes@example.com")
    monkeypatch.setattr(settings, "smtp_from", "codes@example.com")
    assert parseaddr(mailer.build(settings, "worker@example.com", "1", "en")["From"])[1] == "codes@example.com"


# ---- a phone the company handed out: linked in one step, by the QR code that comes with it

PHONE = {"invite_code": "87GSGM84", "phone_id": "PHN-0002", "email": "cam-07@example.com"}


async def scan(client, user, **change):
    return await post(client, user, "company-phone", **(PHONE | change))


async def test_a_company_phone_is_linked_by_its_qr_code(client, mailbox, team):
    await add_code()
    await add_phone()
    await add_recording(EMAIL, 30)
    # as scanned: the case of the letters and spaces around the values don't matter
    r = await scan(client, team.bek, invite_code=" 87gsgm84 ", phone_id=" phn-0002 ", email=" CAM-07@Example.com ")
    assert r.status_code == 200, r.text
    state = r.json()
    assert (state["step"], state["email"], state["phone_id"]) == ("linked", EMAIL, "PHN-0002")
    assert state["invite_code"] is None  # the company set this phone up: nothing for the worker to sign up for
    assert not mailbox.sent  # no code by email: that mailbox is the company's
    async with db.ReadSession() as s:
        row = await s.scalar(select(DoppiLink).where(DoppiLink.user_id == team.bek.id))
        assert (row.email, row.phone_id, row.invite_code_id, row.unlinked_at) == (EMAIL, "PHN-0002", None, None)
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "link.created"))
        assert (entry.actor_id, entry.details["phone_id"], entry.details["method"], entry.details["email"]) == (team.bek.id, "PHN-0002", "company_phone", EMAIL)
    # the phone is theirs from here on, as after the three typed steps: My Progress, and the bot says so
    progress = (await client.get("/api/progress", headers=auth(team.bek))).json()
    assert progress["linked"] and [(p["email"], p["phone_id"], p["current"]) for p in progress["phones"]] == [(EMAIL, "PHN-0002", True)]
    assert progress["total"]["minutes"] == 30
    (note,) = await outbox_rows("link.created")
    assert note.chat_id == team.bek.telegram_id and EMAIL in note.text
    assert (await step(client, team.bek))["phone_id"] == "PHN-0002"
    # one worker, one phone
    r = await scan(client, team.bek, phone_id="PHN-0003", email="cam-08@example.com")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_linked"


async def test_a_phone_linked_with_an_emailed_code_has_no_phone_id(client, mailbox, team):
    await add_code()
    await post(client, team.bek, "verify", code=await to_code_step(client, team.bek, mailbox))
    assert (await step(client, team.bek))["phone_id"] is None
    assert (await client.get("/api/progress", headers=auth(team.bek))).json()["phones"][0]["phone_id"] is None


async def test_a_scanned_code_is_checked_like_the_typed_one(client, mailbox, team):
    await add_code()
    await add_code("OLDCODE1", active=False)
    await add_phone()
    await add_phone("PHN-0001", "cam-01@example.com")
    # what the QR code says must be a phone ID and an email
    for change, code in (({"phone_id": ""}, "phone_id_invalid"), ({"phone_id": "PHN 0002"}, "phone_id_invalid"), ({"phone_id": "P" * 40}, "phone_id_invalid"),
                         ({"email": "not-an-email"}, "email_invalid"), ({"email": ""}, "email_invalid")):
        r = await scan(client, team.bek, **change)
        assert r.status_code == 400 and r.json()["detail"]["code"] == code, change
    # the phone of somebody else
    r = await scan(client, team.bek, phone_id="PHN-0001", email="cam-01@example.com")  # ali has it
    assert r.status_code == 409 and r.json()["detail"]["code"] == "email_taken"
    # the invite code printed in the QR code is for the Minute Data app: whatever it says, the phone links
    assert (await scan(client, team.bek, invite_code="WRONG123")).json()["step"] == "linked"
    async with db.ReadSession() as s:
        assert len(list(await s.scalars(select(DoppiLink).where(DoppiLink.user_id == team.bek.id)))) == 1


async def test_a_company_phone_must_be_an_active_useminute_account(client, mailbox, team):
    await add_code()
    async with db.WriteSession() as s:
        for email, on in ((EMAIL, True), ("cam-08@example.com", False)):
            s.add(DoppiAccount(email=email, active=on, uploads=0, duration_ms=0, synced_at=clock.now()))
        await s.commit()
    for phone_id, email in (("PHN-0002", EMAIL), ("PHN-0008", "cam-08@example.com"), ("PHN-0099", "cam-99@example.com")):
        await add_phone(phone_id, email)
    r = await scan(client, team.bek, phone_id="PHN-0099", email="cam-99@example.com")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "email_unknown"
    r = await scan(client, team.bek, phone_id="PHN-0008", email="cam-08@example.com")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "account_off"
    assert (await step(client, team.bek))["step"] == "email"  # nothing was linked, and no step was taken for them
    assert (await scan(client, team.bek)).json()["step"] == "linked"


async def test_scanning_ends_a_typed_start(client, mailbox, team):
    await add_phone()
    code = await to_code_step(client, team.bek, mailbox, email="cam-08@example.com")  # began on "Own phone"
    r = await scan(client, team.bek)
    assert r.status_code == 200 and r.json()["email"] == EMAIL
    async with db.ReadSession() as s:
        assert await s.scalar(select(VerificationAttempt).where(VerificationAttempt.user_id == team.bek.id, VerificationAttempt.cancelled_at.is_(None))) is None
    r = await post(client, team.bek, "verify", code=code)  # the emailed code is of no use any more
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_linked"
    # a company worker logged in with a Unique ID logs out of it first
    async with db.WriteSession() as s:
        s.add(EntityLink(user_id=team.cem.id, participant_id="25177", linked_at=clock.now()))
        await s.commit()
    r = await scan(client, team.cem, phone_id="PHN-0003", email="cam-09@example.com")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "entity_linked"


async def test_users_shows_who_has_which_company_phone(client, mailbox, team):
    await add_code()
    await add_phone()
    assert (await scan(client, team.bek)).status_code == 200
    rows = {r["name"]: r for r in (await client.get("/api/users", headers=auth(team.admin))).json()["rows"]}
    assert (rows["Bek Worker"]["phone_id"], rows["Bek Worker"]["linked"], rows["Bek Worker"]["not_linked"]) == ("PHN-0002", True, False)
    assert rows["Ali Worker"]["phone_id"] is None  # linked with an emailed code
    found = (await client.get("/api/users", params={"q": "phn-0002"}, headers=auth(team.admin))).json()
    assert [r["name"] for r in found["rows"]] == ["Bek Worker"]
    profile = (await client.get(f"/api/users/{team.bek.id}", headers=auth(team.admin))).json()
    assert (profile["email"], profile["phone_id"]) == (EMAIL, "PHN-0002")
    assert (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.admin))).json()["phone_id"] is None
    # an Admin unlinks it: the phone is free for the next worker, who scans the same code
    r = await client.post(f"/api/users/{team.bek.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert r.status_code == 200, r.text
    assert (await scan(client, team.cem)).json()["phone_id"] == "PHN-0002"
    rows = {r["name"]: r for r in (await client.get("/api/users", headers=auth(team.admin))).json()["rows"]}
    assert (rows["Bek Worker"]["phone_id"], rows["Cem Worker"]["phone_id"]) == (None, "PHN-0002")


async def test_a_company_phone_handed_on_keeps_each_workers_recordings(client, mailbox, team):
    """The phone goes from one worker to the next: each has what was recorded while it was theirs."""
    await add_code()
    await add_phone()
    first = await add_recording(EMAIL, 30)
    assert (await scan(client, team.bek)).status_code == 200
    r = await client.post(f"/api/users/{team.bek.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert r.status_code == 200, r.text
    clock.shift(timedelta(days=1))
    assert (await scan(client, team.cem)).status_code == 200
    notes = [n for n in await outbox_rows("link.created") if n.chat_id == team.cem.telegram_id]
    assert "You do not have any recordings yet" in notes[-1].text  # the 30 minutes are the worker's before them
    second = await add_recording(EMAIL, 45, day=(clock.now() + timedelta(days=1)).date())

    async def seen(user):
        progress = (await client.get("/api/progress", headers=auth(user))).json()
        rows = (await client.get("/api/recordings", headers=auth(user))).json()["recordings"]
        days = (await client.get("/api/recordings/days", headers=auth(user))).json()["days"]
        return progress["total"]["minutes"], [p["current"] for p in progress["phones"]], [r["id"] for r in rows], len(days)

    assert await seen(team.bek) == (30, [False], [first], 1)
    assert await seen(team.cem) == (45, [True], [second], 1)
    # and nobody opens the other's videos
    r = await client.get(f"/api/recordings/{first}/video", headers=auth(team.cem))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    # the phone comes back to the first worker: one card, with both of their stretches
    clock.shift(timedelta(days=2))  # past the second recording
    r = await client.post(f"/api/users/{team.cem.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert r.status_code == 200, r.text
    clock.shift(timedelta(days=3))
    assert (await scan(client, team.bek)).status_code == 200
    third = await add_recording(EMAIL, 10, day=(clock.now() + timedelta(days=1)).date())
    assert await seen(team.bek) == (40, [True], [third, first], 2)
    assert await seen(team.cem) == (45, [False], [second], 1)


async def test_a_workers_own_email_goes_whole_to_whoever_links_it_next(client, mailbox, team):
    """Not a company phone: the email's recordings all follow the link, as before (LNK-14)."""
    await add_code()
    await add_recording("cam-01@example.com", 20)  # ali's email
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert r.status_code == 200, r.text
    clock.shift(timedelta(days=1))
    await post(client, team.bek, "verify", code=await to_code_step(client, team.bek, mailbox, email="cam-01@example.com"))
    assert (await client.get("/api/progress", headers=auth(team.bek))).json()["total"]["minutes"] == 20
    assert (await client.get("/api/progress", headers=auth(team.ali))).json()["total"]["minutes"] == 0


async def test_only_a_phone_an_admin_added_can_be_linked_by_its_qr_code(client, mailbox, team):
    """What a QR code says comes from the worker's phone: it is checked against the company's list, so
    nobody links whatever UseMinute email they name."""
    await add_code()
    await add_recording("cam-50@example.com", 60)  # somebody's account, which nobody has linked
    r = await scan(client, team.bek)  # no phones are listed yet
    assert r.status_code == 400 and r.json()["detail"]["code"] == "phone_unknown"
    await add_phone()
    # the ID and the email must be the same phone's
    for change in ({"email": "cam-50@example.com"}, {"phone_id": "PHN-0050"}, {"phone_id": "PHN-0050", "email": "cam-50@example.com"}):
        r = await scan(client, team.bek, **change)
        assert r.status_code == 400 and r.json()["detail"]["code"] == "phone_unknown", change
    assert (await step(client, team.bek))["attempts_left"] == 1
    assert (await client.get("/api/progress", headers=auth(team.bek))).json()["linked"] is False
    # trying one after another is stopped by a lock
    r = await scan(client, team.bek, email="cam-51@example.com")
    assert r.status_code == 429 and r.json()["detail"]["code"] == "invite_locked"
    assert (await scan(client, team.bek)).status_code == 429  # even the right phone waits
    assert (await step(client, team.bek))["locked_until"] is not None
    clock.shift(timedelta(minutes=16))
    assert (await scan(client, team.bek)).json()["step"] == "linked"


async def test_admins_keep_the_list_of_company_phones_in_settings(client, mailbox, team):
    await add_code()
    add = lambda who, **body: client.post("/api/settings/company-phones", json=body, headers=auth(who))  # noqa: E731
    assert (await add(team.staff, phone_id="PHN-0002", email=EMAIL)).status_code == 403
    r = await add(team.admin, phone_id=" phn-0002 ", email=" CAM-07@Example.com ")
    assert r.status_code == 200 and (r.json()["phone_id"], r.json()["email"]) == ("PHN-0002", EMAIL)
    assert (await add(team.admin, phone_id="PHN-0002", email="cam-08@example.com")).json()["detail"]["code"] == "phone_exists"
    assert (await add(team.admin, phone_id="PHN-0003", email=EMAIL)).json()["detail"]["code"] == "phone_email_exists"
    assert (await add(team.admin, phone_id="", email=EMAIL)).json()["detail"]["code"] == "phone_id_invalid"
    assert (await scan(client, team.bek)).json()["step"] == "linked"
    settings = (await client.get("/api/settings", headers=auth(team.admin))).json()
    (phone,) = settings["company_phones"]
    assert (phone["phone_id"], phone["email"], phone["user"]["id"], phone["created_by"]) == ("PHN-0002", EMAIL, team.bek.id, team.admin.full_name)
    assert settings["history"][0]["action"] == "settings.company_phone.added"
    # taken off the list: whoever has it stays linked, nobody links it again
    assert (await client.delete(f"/api/settings/company-phones/{phone['id']}", headers=auth(team.staff))).status_code == 403
    assert (await client.delete(f"/api/settings/company-phones/{phone['id']}", headers=auth(team.admin))).status_code == 200
    assert (await client.delete(f"/api/settings/company-phones/{phone['id']}", headers=auth(team.admin))).status_code == 404
    assert (await client.get("/api/progress", headers=auth(team.bek))).json()["linked"] is True
    await client.post(f"/api/users/{team.bek.id}/unlink", json={"keep_recordings": True}, headers=auth(team.admin))
    assert (await scan(client, team.cem)).json()["detail"]["code"] == "phone_unknown"
