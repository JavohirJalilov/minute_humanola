"""Section 10: invite codes, the pay rate, the UseMinute connection and the change history."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from backend import clock, db
from backend.models import InviteCode, Rate, StaffAssignment
from tests.conftest import add_code, add_rate, add_recording, add_user, assign, auth, link, outbox_rows

CAM = "cam-01@example.com"


async def useminute(client, who) -> dict:
    r = await client.get("/api/useminute", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def page(client, who) -> dict:
    r = await client.get("/api/settings", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


# ---- the invite code: one at a time, changed by the Super Admin


async def put_code(client, who, code):
    return await client.put("/api/settings/invite-code", json={"code": code}, headers=auth(who))


async def test_the_super_admin_sets_and_changes_the_invite_code(client, team):
    first = await page(client, team.admin)
    assert first["invite_code"] is None and first["can_change_invite_code"] is False
    assert (await page(client, team.boss))["can_change_invite_code"] is True
    r = await put_code(client, team.admin, "87GSGM84")  # an Admin sees it but doesn't change it
    assert r.status_code == 403 and r.json()["detail"]["code"] == "super_admin_only"
    r = await put_code(client, team.boss, " 87gsgm84 ")  # case and spaces around it don't matter
    assert r.status_code == 200 and r.json() == {"code": "87GSGM84"}
    shown = (await page(client, team.admin))["invite_code"]
    assert (shown["code"], shown["changed_by"]) == ("87GSGM84", "Boss Super") and shown["changed_at"]

    clock.shift(timedelta(minutes=1))
    assert (await put_code(client, team.boss, "NEWCODE2")).json() == {"code": "NEWCODE2"}
    assert (await page(client, team.admin))["invite_code"]["code"] == "NEWCODE2"
    async with db.ReadSession() as s:  # the earlier one is kept, switched off
        assert {c.code: c.is_active for c in await s.scalars(select(InviteCode))} == {"87GSGM84": False, "NEWCODE2": True}
    # back to an earlier code: it is the current one again, and there is still one
    clock.shift(timedelta(minutes=1))
    assert (await put_code(client, team.boss, "87GSGM84")).status_code == 200
    assert (await page(client, team.admin))["invite_code"]["code"] == "87GSGM84"
    async with db.ReadSession() as s:
        assert {c.code: c.is_active for c in await s.scalars(select(InviteCode))} == {"87GSGM84": True, "NEWCODE2": False}
    history = (await page(client, team.admin))["history"]
    assert [(h["action"], h["by"]["name"], h["details"]["before"], h["details"]["code"]) for h in history] == [
        ("settings.invite_code.changed", "Boss Super", "NEWCODE2", "87GSGM84"),
        ("settings.invite_code.changed", "Boss Super", "87GSGM84", "NEWCODE2"),
        ("settings.invite_code.changed", "Boss Super", None, "87GSGM84"),
    ]
    # saving the same code again changes nothing
    assert (await put_code(client, team.boss, "87GSGM84")).status_code == 200
    assert len((await page(client, team.admin))["history"]) == 3


@pytest.mark.parametrize("code", ["", "SHORT", "TOOLONG123", "87GSGM8!", "87GSGM 4", "АБВГДЕЖЗ"])
async def test_a_code_is_8_latin_letters_and_digits(client, team, code):
    r = await put_code(client, team.boss, code)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "code_format"
    assert (await page(client, team.boss))["invite_code"] is None


async def test_a_worker_sees_the_invite_code_once_logged_in_with_their_email(client, team, mailbox):
    """Nobody types an invite code to get in: the email is enough. Logged in, they are shown the code to
    use in the Minute Data app."""
    await put_code(client, team.boss, "87GSGM84")
    state = (await client.get("/api/link", headers=auth(team.bek))).json()
    assert state["step"] == "email" and "invite_code" not in state  # not before they are in
    assert (await client.post("/api/link/email", json={"email": "cam-07@example.com"}, headers=auth(team.bek))).json()["step"] == "code"
    linked = (await client.post("/api/link/verify", json={"code": mailbox.code}, headers=auth(team.bek))).json()
    assert linked["step"] == "linked" and linked["invite_code"] == "87GSGM84"
    await put_code(client, team.boss, "NEWCODE2")  # changed: everyone sees the new one at once
    for worker in (team.bek, team.ali):
        assert (await client.get("/api/link", headers=auth(worker))).json()["invite_code"] == "NEWCODE2"


# ---- the pay rate


@pytest.mark.parametrize("amount", [0, -1, 10_000_001, None])
async def test_the_rate_is_a_whole_number_between_1_and_10_million(client, team, amount):
    r = await client.post("/api/settings/rates", json={"amount": amount}, headers=auth(team.admin))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "rate_invalid"  # SET-7
    assert (await client.post("/api/settings/rates", json={"amount": 20_000.5}, headers=auth(team.admin))).status_code == 422


async def test_a_new_rate_keeps_the_previous_ones(client, team, settings):
    today = settings.today()
    assert (await page(client, team.admin))["rates"]["company"] is None
    for amount, start in ((20_000, today - timedelta(days=30)), (25_000, today), (30_000, today + timedelta(days=10))):
        r = await client.post("/api/settings/rates", json={"amount": amount, "start_date": start.isoformat()}, headers=auth(team.admin))
        assert r.status_code == 200
    rates = (await page(client, team.admin))["rates"]
    assert rates["company"]["amount"] == 25_000 and rates["company"]["start_date"] == today.isoformat()  # in force today
    assert [r["amount"] for r in rates["upcoming"]] == [30_000]
    assert [r["amount"] for r in rates["history"]] == [30_000, 25_000, 20_000]  # SET-8: nothing is overwritten
    assert all(r["created_by"] == "Ada Admin" for r in rates["history"])
    async with db.ReadSession() as s:
        assert len(list(await s.scalars(select(Rate)))) == 3
    # 1 and 10 000 000 are the limits
    for amount in (1, 10_000_000):
        assert (await client.post("/api/settings/rates", json={"amount": amount}, headers=auth(team.admin))).status_code == 200


async def test_a_rate_without_a_start_date_starts_today(client, team, settings):
    await client.post("/api/settings/rates", json={"amount": 20_000}, headers=auth(team.admin))
    assert (await page(client, team.admin))["rates"]["company"]["start_date"] == settings.today().isoformat()


async def test_a_staff_member_or_a_worker_can_have_their_own_rate(client, team, settings):
    await add_rate(20_000)
    await add_recording(CAM, 60, day=settings.today())
    post = lambda **body: client.post("/api/settings/rates", json=body, headers=auth(team.admin))  # noqa: E731
    assert (await post(scope="staff", user_id=team.cem.id, amount=25_000)).status_code == 400  # not a staff member
    assert (await post(scope="worker", user_id=4242, amount=25_000)).status_code == 404
    assert (await post(scope="team", amount=25_000)).status_code == 400
    assert (await post(scope="staff", user_id=team.staff.id, amount=25_000)).status_code == 200
    assert (await client.get("/api/payments/me", headers=auth(team.ali))).json()["summary"]["earned"] == 25_000  # SET-9
    assert (await post(scope="worker", user_id=team.ali.id, amount=30_000)).status_code == 200
    assert (await client.get("/api/payments/me", headers=auth(team.ali))).json()["summary"]["earned"] == 30_000
    overrides = (await page(client, team.admin))["rates"]["overrides"]
    assert [(o["scope"], o["user"]["name"], o["amount"]) for o in overrides] == [("staff", "Sam Staff", 25_000), ("worker", "Ali Worker", 30_000)]
    # ending the worker's own rate brings the staff member's back
    assert (await post(scope="worker", user_id=team.ali.id, amount=None)).status_code == 200
    assert (await client.get("/api/payments/me", headers=auth(team.ali))).json()["summary"]["earned"] == 25_000
    assert [o["scope"] for o in (await page(client, team.admin))["rates"]["overrides"]] == ["staff"]
    r = await post(scope="worker", user_id=team.bek.id, amount=None)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "rate_nothing_to_end"


async def test_a_rate_change_is_announced_to_the_workers_it_affects(client, team, settings):
    await link(team.bek, "cam-02@example.com")
    await assign(team.bek, team.staff2)
    today = settings.today().isoformat()
    r = await client.post("/api/settings/rates", json={"amount": 20_000, "start_date": today}, headers=auth(team.admin))
    assert r.json()["affected"] == 2  # SET-11: the linked workers; Cem has no phone
    told = {m.chat_id: m.text for m in await outbox_rows("rate.changed")}
    assert set(told) == {team.ali.telegram_id, team.bek.telegram_id}
    assert "20 000" in told[team.ali.telegram_id] and settings.today().strftime("%d/%m/%Y") in told[team.ali.telegram_id]

    # a rate for one staff member reaches only that staff member's workers
    await client.post("/api/settings/rates", json={"scope": "staff", "user_id": team.staff2.id, "amount": 22_000}, headers=auth(team.admin))
    assert [m.chat_id for m in (await outbox_rows("rate.changed"))[2:]] == [team.bek.telegram_id]
    # saving the same amount again changes nobody's rate, so nobody is told
    r = await client.post("/api/settings/rates", json={"amount": 20_000, "start_date": today}, headers=auth(team.admin))
    assert r.json()["affected"] == 0 and len(await outbox_rows("rate.changed")) == 3


async def test_a_worker_whose_rate_changes_later_than_the_start_date_is_told_too(client, team, settings):
    """Bek moved to Staff Two's team five days ago. A rate for that team from ten days ago changes his pay
    from the day he joined, not from the rate's first day, and he hears about it with that date."""
    today = settings.today()
    await add_rate(20_000)
    await link(team.bek, "cam-02@example.com")
    moved = clock.now() - timedelta(days=5)
    async with db.WriteSession() as s:
        s.add(StaffAssignment(worker_id=team.bek.id, staff_id=team.staff.id, started_at=moved - timedelta(days=30), ended_at=moved, source="admin"))
        s.add(StaffAssignment(worker_id=team.bek.id, staff_id=team.staff2.id, started_at=moved, source="admin"))
        await s.commit()
    await add_recording("cam-02@example.com", 60, day=today - timedelta(days=7))  # with the old team: 20 000
    await add_recording("cam-02@example.com", 60, day=today - timedelta(days=1))  # with Staff Two
    assert (await client.get("/api/payments/me", headers=auth(team.bek))).json()["summary"]["earned"] == 40_000

    r = await client.post("/api/settings/rates", headers=auth(team.admin), json={
        "scope": "staff", "user_id": team.staff2.id, "amount": 50_000, "start_date": (today - timedelta(days=10)).isoformat()})
    assert r.status_code == 200 and r.json()["affected"] == 1
    assert (await client.get("/api/payments/me", headers=auth(team.bek))).json()["summary"]["earned"] == 70_000
    (told,) = await outbox_rows("rate.changed")
    joined = moved.astimezone(settings.tz).date()
    assert told.chat_id == team.bek.telegram_id and "50\xa0000" in told.text and joined.strftime("%d/%m/%Y") in told.text

    # his own rate, ending next week: from then on the team's rate is his again, and that is what he is told
    ends = today + timedelta(days=7)
    await client.post("/api/settings/rates", headers=auth(team.admin), json={"scope": "worker", "user_id": team.bek.id, "amount": 30_000})
    await client.post("/api/settings/rates", headers=auth(team.admin), json={"scope": "worker", "user_id": team.bek.id, "amount": None, "start_date": ends.isoformat()})
    r = await client.post("/api/settings/rates", headers=auth(team.admin), json={"scope": "staff", "user_id": team.staff2.id, "amount": 60_000})
    assert r.json()["affected"] == 1  # nothing changes for him today, but it does from next week
    last = (await outbox_rows("rate.changed"))[-1]
    assert last.chat_id == team.bek.telegram_id and "60\xa0000" in last.text and ends.strftime("%d/%m/%Y") in last.text


# ---- the UseMinute connection and the change history


async def test_the_useminute_section_shows_the_last_sync(client, team, settings):
    from backend.services import doppi

    body = (await useminute(client, team.admin))["sync"]
    assert body["configured"] is False and body["last_sync_at"] is None and body["running"] is False
    await add_recording("stranger@example.com", 10, phone_model="iPhone 13")
    await add_recording(CAM, 10)
    await doppi.store([])  # nothing new; phones are refreshed by a real sync, so add them as one would
    async with db.WriteSession() as s:
        from backend.models import Phone

        s.add(Phone(email="stranger@example.com", model="iPhone 13", recordings=1))
        await s.commit()
    await doppi._save(finished_at=None, error="The UseMinute login has expired: put a new DOPPI_REFRESH_TOKEN in the server configuration and restart")
    body = (await useminute(client, team.admin))["sync"]
    assert body["ok"] is False and "login has expired" in body["error"]  # SET-12


async def test_the_doppi_login_is_never_shown(client, team, settings, monkeypatch):
    monkeypatch.setattr(settings, "doppi_api_key", "AIza-secret-key")
    monkeypatch.setattr(settings, "doppi_refresh_token", "refresh-secret-token")
    monkeypatch.setattr(settings, "doppi_org", "org-secret")
    text = (await client.get("/api/settings", headers=auth(team.admin))).text + (await client.get("/api/useminute", headers=auth(team.admin))).text
    assert (await useminute(client, team.admin))["sync"]["configured"] is True
    for secret in ("AIza-secret-key", "refresh-secret-token", "org-secret", settings.bot_token):
        assert secret not in text  # SET-15, NFR-4


async def test_sync_now_starts_a_sync_and_a_second_press_is_refused(client, team, settings, monkeypatch):
    import asyncio

    from backend.services import doppi

    monkeypatch.setattr(type(settings), "doppi_configured", property(lambda self: True))
    release = asyncio.Event()

    async def slow_report(settings, days, beat=None):
        await release.wait()
        return []

    async def no_accounts(settings, beat=None):
        return []

    monkeypatch.setattr(doppi, "fetch_report", slow_report)
    monkeypatch.setattr(doppi, "fetch_accounts", no_accounts)
    r = await client.post("/api/settings/sync", json={}, headers=auth(team.admin))
    assert r.status_code == 200 and r.json() == {"started": True}  # SET-13
    await asyncio.sleep(0.05)
    assert (await useminute(client, team.admin))["sync"]["running"] is True
    r = await client.post("/api/settings/sync", json={}, headers=auth(team.admin))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "sync_running"
    release.set()
    for _ in range(100):
        await asyncio.sleep(0.02)
        if not (await useminute(client, team.admin))["sync"]["running"]:
            break
    body = (await useminute(client, team.admin))["sync"]
    assert body["running"] is False and body["ok"] is True and body["last_success_at"] is not None


async def test_every_settings_change_is_listed_with_who_and_when(client, team):
    await put_code(client, team.boss, "87GSGM84")
    await client.post("/api/settings/rates", json={"amount": 20_000}, headers=auth(team.admin))
    await client.post("/api/settings/rates", json={"scope": "worker", "user_id": team.ali.id, "amount": 30_000}, headers=auth(team.admin2))
    history = (await page(client, team.admin))["history"]  # SET-16, newest first
    assert [(h["action"], h["by"]["name"]) for h in history] == [
        ("settings.rate.added", "Adam Admin"),
        ("settings.rate.added", "Ada Admin"),
        ("settings.invite_code.changed", "Boss Super"),
    ]
    assert all(h["at"] for h in history)
    assert history[0]["about"]["name"] == "Ali Worker" and history[0]["details"]["amount"] == 30_000
