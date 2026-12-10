"""Company workers (backend/services/entity.py): they log in with the Unique ID on their badge, and see
the cameras they wore day by day with accepted, pending and rejected time and the reasons. No money, no
videos. Their days come from the camera bot, faked here."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from backend import clock, db
from backend.models import EntityLink
from backend.services import entity
from tests.conftest import TODAY, add_recording, auth

YESTERDAY = TODAY - timedelta(days=1)
PHONE = "phn-0066@gmail.com"
NEW = "phn-0066-new@gmail.com"


def day(d, camera, *, phone=True, emails=(), hours=None, start="19:00", shift=None):
    """A camera day as the camera bot sends it: Tashkent days run 19:00 UTC the day before to 19:00 UTC."""
    prev = (d - timedelta(days=1)).isoformat()
    window = (f"{prev}T{start}:00+00:00", f"{d.isoformat()}T19:00:00+00:00")
    return {"date": d.isoformat(), "camera": camera, "camera_type": "Phone" if phone else "GoPro", "phone": phone,
            "shift": shift, "from": window[0], "to": window[1], "hours": hours,
            "emails": [{"email": e, "from": f or window[0], "to": t or window[1]} for e, f, t in emails]}


@pytest.fixture
def report(monkeypatch, settings):
    """The camera bot: Unique ID → its answer (None: never wore a camera)."""
    settings.report_api_key = "read-key"
    known = {}
    calls = []

    async def fetch(_settings, pid):
        calls.append(pid)
        if pid == "500":
            raise entity.ReportError("down")
        return known.get(pid)

    monkeypatch.setattr(entity, "fetch", fetch)
    known["calls"] = calls
    return known


async def login(client, user, pid):
    return await client.post("/api/entity/login", json={"id": pid}, headers=auth(user))


async def test_company_worker_sees_hours_by_camera_and_day_without_money(client, team, report):
    # yesterday a GoPro (platform hours); today a phone that switched email at 12:30 Tashkent (07:30 UTC)
    report["25177"] = {"first_day": YESTERDAY.isoformat(), "days": [
        day(YESTERDAY, "GP-01", phone=False, hours=2.5),
        day(TODAY, "PHN-0066", emails=[(PHONE, None, f"{TODAY}T07:30:00+00:00"), (NEW, f"{TODAY}T07:30:00+00:00", None)]),
    ]}
    await add_recording(PHONE, 30)  # just after 07:00 UTC: the old email
    await add_recording(NEW, 10)  # the new email before the phone switched to it: another phone's
    await add_recording(PHONE, 20, "rejected", rejection_reason="Face visible", verdict="feedback")
    await add_recording(PHONE, 45, day=YESTERDAY)  # the phone yesterday: someone else wore it

    r = await login(client, team.bek, " 25177 ")
    assert r.status_code == 200, r.text
    me = (await client.get("/api/me", headers=auth(team.bek))).json()
    assert (me["mode"], me["entity_id"], me["linked"]) == ("entity", "25177", True)
    assert me["sections"] == ["progress"]  # hours only: no Payments

    p = (await client.get("/api/entity/progress", headers=auth(team.bek))).json()
    assert p["participant_id"] == "25177" and p["first_day"] == YESTERDAY.isoformat() and p["days"] == 2
    assert p["cameras"] == ["GP-01", "PHN-0066"]
    assert p["worn"] == [YESTERDAY.isoformat(), TODAY.isoformat()]
    assert p["total"]["accepted"]["minutes"] == 150 + 30 and p["total"]["rejected"]["minutes"] == 20
    assert "amount" not in p["total"]["accepted"]

    today = (await client.get("/api/entity/progress", params={"start": TODAY, "end": TODAY}, headers=auth(team.bek))).json()
    assert today["total"]["minutes"] == 50 and today["cameras"] == ["PHN-0066"]

    days = (await client.get("/api/entity/days", headers=auth(team.bek))).json()["days"]
    assert [(d["day"], [c["camera"] for c in d["cameras"]]) for d in days] == [(TODAY.isoformat(), ["PHN-0066"]), (YESTERDAY.isoformat(), ["GP-01"])]
    assert days[1]["cameras"][0]["hours"] == 2.5 and days[0]["cameras"][0]["rejected"]["recordings"] == 1

    recs = (await client.get("/api/entity/recordings", params={"day": TODAY}, headers=auth(team.bek))).json()["recordings"]
    assert [(r["status"], r["reason"], r["camera"]) for r in recs] == [("rejected", "Face visible", "PHN-0066"), ("accepted", None, "PHN-0066")]
    assert "amount" not in recs[0]
    # no videos for company workers: the recording isn't theirs to open
    r = await client.get(f"/api/recordings/{recs[0]['id']}/video", headers=auth(team.bek))
    assert r.status_code == 404


async def test_wrong_unknown_and_taken_ids(client, team, report):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False)]}
    assert (await login(client, team.bek, "12a")).json()["detail"]["code"] == "entity_id_invalid"
    r = await login(client, team.bek, "999")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "entity_unknown"
    assert (await login(client, team.bek, "500")).json()["detail"]["code"] == "entity_unavailable"
    assert (await login(client, team.bek, "777")).status_code == 200
    r = await login(client, team.cem, "777")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "entity_taken"
    # ali has a UseMinute email: one way of logging in at a time
    assert (await login(client, team.ali, "888")).json()["detail"]["code"] == "email_linked"
    r = await client.post("/api/link/email", json={"email": "cam-07@example.com"}, headers=auth(team.bek))
    assert r.json()["detail"]["code"] == "entity_linked"


async def test_an_admin_cannot_end_another_admins_unique_id_login(client, team, report):
    report["888"] = {"first_day": TODAY.isoformat(), "days": []}
    assert (await login(client, team.admin2, "888")).status_code == 200
    profile = (await client.get(f"/api/users/{team.admin2.id}", headers=auth(team.admin))).json()
    assert profile["actions"]["entity_logout"] is False  # the button isn't there ...
    r = await client.post(f"/api/users/{team.admin2.id}/entity-logout", headers=auth(team.admin))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "admin_protected"  # ... and neither is the way around it (ROLE-3)
    assert (await client.get("/api/me", headers=auth(team.admin2))).json()["mode"] == "entity"
    assert (await client.post(f"/api/users/{team.admin2.id}/entity-logout", headers=auth(team.boss))).status_code == 200


async def test_five_wrong_ids_lock_the_form_for_a_while(client, team, report):
    """IDs are short numbers: nobody may try them one after another until one works."""
    for pid in ("777", "778"):
        report[pid] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False)]}
    assert (await login(client, team.cem, "777")).status_code == 200
    for pid in ("990", "991", "777", "992"):  # unknown IDs, and one that is somebody else's
        assert (await login(client, team.bek, pid)).json()["detail"]["code"] in ("entity_unknown", "entity_taken")
    assert (await login(client, team.bek, "12a")).json()["detail"]["code"] == "entity_id_invalid"  # a typo doesn't count
    r = await login(client, team.bek, "993")
    assert r.status_code == 429 and r.json()["detail"]["code"] == "entity_locked"
    assert r.json()["detail"]["params"]["minutes"] == 15

    asked = len(report["calls"])
    r = await login(client, team.bek, "778")  # locked: even a right ID waits, and the camera bot isn't asked
    assert r.status_code == 429 and len(report["calls"]) == asked
    assert (await login(client, team.ali, "778")).json()["detail"]["code"] == "email_linked"  # others are not locked

    clock.shift(entity.ID_LOCK + timedelta(seconds=1))
    assert (await login(client, team.bek, "778")).status_code == 200
    # a right ID doesn't start the count again: typing a known ID between guesses must not keep the lock away
    await client.post("/api/entity/logout", headers=auth(team.bek))
    for pid in ("990", "991", "992", "993"):
        assert (await login(client, team.bek, pid)).json()["detail"]["code"] == "entity_unknown"
    assert (await login(client, team.bek, "778")).status_code == 200
    await client.post("/api/entity/logout", headers=auth(team.bek))
    assert (await login(client, team.bek, "994")).json()["detail"]["code"] == "entity_locked"
    # wrong IDs from long ago are forgotten: a typo now and then never adds up to a lock
    clock.shift(entity.ID_LOCK + timedelta(seconds=1))
    for pid in ("990", "991", "992", "993"):
        assert (await login(client, team.bek, pid)).json()["detail"]["code"] == "entity_unknown"
    clock.shift(entity.WRONG_FORGOTTEN + timedelta(seconds=1))
    assert (await login(client, team.bek, "994")).json()["detail"]["code"] == "entity_unknown"


async def test_log_out_and_an_admin_frees_an_id(client, team, report):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False)]}
    await login(client, team.bek, "777")
    assert (await client.post("/api/entity/logout", headers=auth(team.bek))).status_code == 200
    me = (await client.get("/api/me", headers=auth(team.bek))).json()
    assert me["mode"] is None and "payments" in me["sections"]
    assert (await client.get("/api/entity/progress", headers=auth(team.bek))).json()["detail"]["code"] == "entity_not_linked"

    await login(client, team.cem, "777")
    profile = (await client.get(f"/api/users/{team.cem.id}", headers=auth(team.admin))).json()
    assert profile["entity_id"] == "777" and profile["actions"]["entity_logout"] is True
    assert (await client.post(f"/api/users/{team.cem.id}/entity-logout", headers=auth(team.cem))).status_code == 403
    assert (await client.post(f"/api/users/{team.cem.id}/entity-logout", headers=auth(team.admin))).status_code == 200
    async with db.ReadSession() as s:
        rows = list(await s.scalars(select(EntityLink).order_by(EntityLink.id)))
    assert [(r.user_id, r.unlinked_by_id) for r in rows] == [(team.bek.id, team.bek.id), (team.cem.id, team.admin.id)]
    assert (await login(client, team.bek, "777")).status_code == 200  # free again


async def test_days_are_fetched_again_once_old(client, team, report):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False, hours=1)]}
    await login(client, team.bek, "777")
    report["777"] = {"first_day": YESTERDAY.isoformat(), "days": [day(YESTERDAY, "GP-02", phone=False, hours=3), day(TODAY, "GP-01", phone=False, hours=1)]}
    assert (await client.get("/api/entity/progress", headers=auth(team.bek))).json()["days"] == 1  # still fresh
    clock.shift(entity.FRESH + timedelta(seconds=1))
    p = (await client.get("/api/entity/progress", headers=auth(team.bek))).json()
    assert p["days"] == 2 and p["total"]["accepted"]["minutes"] == 240 and not p["stale"]


async def test_company_login_off_without_a_key(client, team, settings):
    settings.report_api_key = ""
    r = await login(client, team.bek, "777")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "entity_off"
    assert (await client.get("/api/me", headers=auth(team.bek))).json()["entity_login"] is False


async def test_the_refresh_button_asks_the_camera_bot_now(client, team, report, monkeypatch):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False, hours=1)]}
    await login(client, team.bek, "777")
    report["777"] = {"first_day": YESTERDAY.isoformat(), "days": [day(YESTERDAY, "GP-02", phone=False, hours=3), day(TODAY, "GP-01", phone=False, hours=1)]}
    calls = len(report["calls"])
    assert (await client.post("/api/entity/refresh", headers=auth(team.bek))).status_code == 200
    assert len(report["calls"]) == calls  # just fetched at login: a tap within TAP_GAP doesn't ask again
    clock.shift(entity.TAP_GAP + timedelta(seconds=1))
    assert (await client.post("/api/entity/refresh", headers=auth(team.bek))).status_code == 200
    assert len(report["calls"]) == calls + 1
    assert (await client.get("/api/entity/progress", headers=auth(team.bek))).json()["days"] == 2  # well before FRESH

    # the camera bot is down: the button says so, the copy stays
    async def down(_settings, pid):
        raise entity.ReportError("down")
    monkeypatch.setattr(entity, "fetch", down)
    clock.shift(entity.TAP_GAP + timedelta(seconds=1))
    r = await client.post("/api/entity/refresh", headers=auth(team.bek))
    assert r.status_code == 502 and r.json()["detail"]["code"] == "entity_refresh_failed"
    assert (await client.post("/api/entity/refresh", headers=auth(team.ali))).json()["detail"]["code"] == "entity_not_linked"


async def test_a_unique_id_login_lasts_an_hour(client, team, report):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False, hours=1)]}
    await login(client, team.bek, "777")
    me = (await client.get("/api/me", headers=auth(team.bek))).json()
    assert me["mode"] == "entity" and me["entity_expires_at"] and not me["entity_ended"]

    clock.shift(entity.SESSION + timedelta(seconds=1))
    me = (await client.get("/api/me", headers=auth(team.bek))).json()
    assert (me["mode"], me["entity_id"], me["linked"], me["entity_ended"]) == (None, None, False, True)
    assert (await client.get("/api/entity/progress", headers=auth(team.bek))).json()["detail"]["code"] == "entity_not_linked"
    profile = (await client.get(f"/api/users/{team.bek.id}", headers=auth(team.admin))).json()
    assert profile["entity_id"] is None

    # the ID is free for anyone; the old login is closed as ended by time
    assert (await login(client, team.cem, "777")).status_code == 200
    async with db.ReadSession() as s:
        rows = list(await s.scalars(select(EntityLink).order_by(EntityLink.id)))
    assert rows[0].unlinked_at is not None and rows[0].unlinked_by_id is None
    assert (await login(client, team.bek, "778")).json()["detail"]["code"] != "entity_linked"

    # logging out by hand is not "ended"
    await client.post("/api/entity/logout", headers=auth(team.cem))
    assert (await client.get("/api/me", headers=auth(team.cem))).json()["entity_ended"] is False


async def test_everyone_can_be_logged_out_at_once(client, team, report):
    report["777"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-01", phone=False)]}
    report["778"] = {"first_day": TODAY.isoformat(), "days": [day(TODAY, "GP-02", phone=False)]}
    await login(client, team.bek, "777")
    await login(client, team.cem, "778")
    async with db.WriteSession() as s:
        assert await entity.expire(s, everyone=True) == 2
        await s.commit()
    for u in (team.bek, team.cem):
        me = (await client.get("/api/me", headers=auth(u))).json()
        assert me["mode"] is None and me["entity_ended"]
    assert (await login(client, team.bek, "777")).status_code == 200
