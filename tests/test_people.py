"""Section 6: the Users section — lists, profile, role changes, assigning workers to staff."""

from datetime import timedelta

from sqlalchemy import select, update

from backend import clock, db
from backend.models import AuditLog, EntityLink, InviteCode, StaffAssignment, User
from tests.conftest import add_code, add_rate, add_recording, add_user, assign, auth, fund, link, outbox_rows, pay

CAM = "cam-01@example.com"


async def users(client, who, **params) -> dict:
    r = await client.get("/api/users", params=params, headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def current_staff(worker) -> int | None:
    async with db.ReadSession() as s:
        return await s.scalar(select(StaffAssignment.staff_id).where(StaffAssignment.worker_id == worker.id, StaffAssignment.ended_at.is_(None)))


async def company_login(worker, pid: str, ago: timedelta = timedelta(0)) -> None:
    """The worker logged in with a Unique ID this long ago (a login lasts an hour)."""
    async with db.WriteSession() as s:
        # one open login per user: an earlier one was closed when its hour ended
        await s.execute(update(EntityLink).where(EntityLink.user_id == worker.id, EntityLink.unlinked_at.is_(None)).values(unlinked_at=clock.now() - ago))
        s.add(EntityLink(user_id=worker.id, participant_id=pid, linked_at=clock.now() - ago))
        await s.commit()


async def test_the_workers_list_has_only_workers_with_what_needs_attention_first(client, team):
    await add_rate(60_000)
    await add_recording(CAM, 60)
    await link(team.cem, "cam-03@example.com")  # linked, but no staff member
    body = await users(client, team.admin)
    assert body["tab"] == "workers"
    assert body["counts"] == {"workers": 3, "staff": 2, "admins": 3}  # USR-1: everyone is in one list, by their role
    assert [r["name"] for r in body["rows"]] == ["Bek Worker", "Cem Worker", "Ali Worker"]  # USR-4: attention first
    rows = {r["name"]: r for r in body["rows"]}
    assert rows["Bek Worker"]["not_linked"] and rows["Bek Worker"]["no_staff"]
    assert not rows["Cem Worker"]["not_linked"] and rows["Cem Worker"]["no_staff"]
    ali = rows["Ali Worker"]  # USR-2
    assert (ali["linked"], ali["staff"]["name"], ali["remaining"], ali["role"], ali["team"]) == (True, "Sam Staff", 60_000, "worker", None)
    assert ali["phone_masked"].startswith("+998 ••") and team.ali.phone not in str(ali)
    assert body["filters"] == {"switch": 0, "not_linked": 1, "no_staff": 2, "owed": 1, "blocked": 0}
    assert body["total"] == 3 and "found" not in body
    # someone made Staff leaves the Workers list
    await client.post(f"/api/users/{team.bek.id}/role", json={"role": "staff"}, headers=auth(team.admin))
    body = await users(client, team.admin)
    assert body["counts"] == {"workers": 2, "staff": 3, "admins": 3}
    assert "Bek Worker" not in [r["name"] for r in body["rows"]]


async def test_search_and_quick_filters(client, team):
    await add_rate(60_000)
    await add_recording(CAM, 60)
    names = lambda body: sorted(r["name"] for r in body["rows"])  # noqa: E731
    assert names(await users(client, team.admin, q="worker")) == ["Ali Worker", "Bek Worker", "Cem Worker"]  # USR-3: name
    assert names(await users(client, team.admin, q=team.bek.phone[-7:])) == ["Bek Worker"]  # phone
    assert names(await users(client, team.admin, q="CAM-01@")) == ["Ali Worker"]  # linked email
    assert names(await users(client, team.admin, filter="not_linked")) == ["Bek Worker", "Cem Worker"]
    assert names(await users(client, team.admin, filter="no_staff")) == ["Bek Worker", "Cem Worker"]
    assert names(await users(client, team.admin, filter="owed")) == ["Ali Worker"]
    await client.post(f"/api/users/{team.cem.id}/block", json={"blocked": True}, headers=auth(team.admin))
    assert names(await users(client, team.admin, filter="blocked")) == ["Cem Worker"]
    assert names(await users(client, team.admin, filter="owed", q="bek")) == []


async def test_a_search_says_in_which_other_list_the_person_is(client, team):
    body = await users(client, team.admin, q="sam")  # a staff member, looked for among the workers
    assert body["rows"] == [] and body["found"] == {"workers": 0, "staff": 1, "admins": 0}
    body = await users(client, team.admin, q="a", tab="staff")
    assert sorted(r["name"] for r in body["rows"]) == ["Sam Staff", "Sara Staff"]
    assert body["found"] == {"workers": 1, "staff": 2, "admins": 2}  # Ali; Sam, Sara; Ada, Adam
    # a search that picks a person looks at everyone
    body = await users(client, team.admin, q="a", tab="all", limit=3)
    assert (body["tab"], body["total"], len(body["rows"])) == ("all", 5, 3)


async def test_workers_are_filtered_by_how_they_signed_in(client, team):
    """Email (their UseMinute account), Unique ID (a company worker), or only the phone number they registered with."""
    dan = await add_user(4, "Dan Worker")
    await company_login(team.bek, "25100", ago=timedelta(days=3))  # an old login, long over ...
    await company_login(team.bek, "25177", ago=timedelta(hours=2))  # ... and a later one, over too: still a company worker
    await company_login(dan, "30012")  # logged in right now
    names = lambda body: sorted(r["name"] for r in body["rows"])  # noqa: E731
    body = await users(client, team.admin)
    assert body["methods"] == {"email": 1, "id": 2, "phone": 1}
    rows = {r["name"]: r for r in body["rows"]}
    assert [(rows[n]["linked"], rows[n]["entity_id"]) for n in ("Ali Worker", "Bek Worker", "Cem Worker", "Dan Worker")] == [
        (True, None), (False, "25177"), (False, None), (False, "30012")]
    assert names(await users(client, team.admin, method="email")) == ["Ali Worker"]
    assert names(await users(client, team.admin, method="id")) == ["Bek Worker", "Dan Worker"]
    assert names(await users(client, team.admin, method="phone")) == ["Cem Worker"]
    assert (await users(client, team.admin, method="id"))["methods"] == {"email": 1, "id": 2, "phone": 1}  # the counts stay whole
    # a company worker records with the company's cameras and is not paid here: no email and no staff
    # member is nothing to fix, so they are not marked and don't come first
    assert [(rows[n]["not_linked"], rows[n]["no_staff"]) for n in ("Bek Worker", "Dan Worker", "Cem Worker")] == [
        (False, False), (False, False), (True, True)]
    assert (body["filters"]["not_linked"], body["filters"]["no_staff"]) == (1, 1)
    assert [r["name"] for r in body["rows"]] == ["Cem Worker", "Ali Worker", "Bek Worker", "Dan Worker"]
    # with a quick filter and a search
    assert names(await users(client, team.admin, method="phone", filter="no_staff")) == ["Cem Worker"]
    assert names(await users(client, team.admin, method="id", filter="no_staff")) == []
    assert names(await users(client, team.admin, method="id", q="bek")) == ["Bek Worker"]
    assert names(await users(client, team.admin, method="nonsense")) == ["Ali Worker", "Bek Worker", "Cem Worker", "Dan Worker"]
    # the Unique ID is searched like a phone number: the one last used, not an earlier one
    assert names(await users(client, team.admin, q="25177")) == ["Bek Worker"]
    assert names(await users(client, team.admin, q="25100")) == []
    # a worker who links an email after working with a Unique ID is under both, and with an email
    # they are paid like anyone: now they need a staff member
    await link(team.bek, "cam-02@example.com")
    assert names(await users(client, team.admin, method="email")) == ["Ali Worker", "Bek Worker"]
    body = await users(client, team.admin)
    assert body["methods"] == {"email": 2, "id": 2, "phone": 1}
    bek = {r["name"]: r for r in body["rows"]}["Bek Worker"]
    assert (bek["not_linked"], bek["no_staff"]) == (False, True)
    await assign(team.bek, team.staff)
    assert names(await users(client, team.admin, filter="no_staff")) == ["Cem Worker"]


async def test_the_profile_keeps_a_company_workers_unique_id_after_their_login_ended(client, team):
    await company_login(team.bek, "25177", ago=timedelta(hours=2))
    body = (await client.get(f"/api/users/{team.bek.id}", headers=auth(team.admin))).json()
    assert body["entity_id"] is None and body["entity_last"]["id"] == "25177" and not body["actions"]["entity_logout"]
    await company_login(team.cem, "30012")  # logged in now: shown as before
    body = (await client.get(f"/api/users/{team.cem.id}", headers=auth(team.admin))).json()
    assert body["entity_id"] == "30012" and body["entity_last"] is None and body["actions"]["entity_logout"]
    body = (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.admin))).json()
    assert body["entity_id"] is None and body["entity_last"] is None


async def test_the_staff_list_and_the_admins_list(client, team):
    await add_rate(60_000)
    await add_recording(CAM, 60)
    await assign(team.bek, team.staff)
    await assign(team.cem, team.admin)
    body = await users(client, team.admin, tab="staff")
    rows = {r["name"]: r for r in body["rows"]}
    assert list(rows) == ["Sam Staff", "Sara Staff"] and body["tab"] == "staff"  # USR-5: Staff only
    sam = rows["Sam Staff"]  # USR-6: workers, their phones, total remaining owed to them
    assert sam["team"] == {"workers": 2, "phones": 1, "remaining": 60_000} and sam["role"] == "staff"
    assert rows["Sara Staff"]["team"]["workers"] == 0
    assert not sam["not_linked"] and not sam["no_staff"]  # staff who don't record are not flagged
    body = await users(client, team.admin, tab="admins")
    rows = {r["name"]: r for r in body["rows"]}
    assert {n: r["role"] for n, r in rows.items()} == {"Ada Admin": "admin", "Adam Admin": "admin", "Boss Super": "super_admin"}
    assert rows["Ada Admin"]["team"] == {"workers": 1, "phones": 0, "remaining": 0}
    # an Admin who also records: their own email, money and staff member are on their row
    await link(team.admin2, "cam-09@example.com")
    await add_recording("cam-09@example.com", 30)
    adam = {r["name"]: r for r in (await users(client, team.admin, tab="admins"))["rows"]}["Adam Admin"]
    assert (adam["linked"], adam["remaining"], adam["no_staff"]) == (True, 30_000, True)
    assert [r["name"] for r in (await users(client, team.admin, tab="admins"))["rows"]][0] == "Adam Admin"  # attention first
    assert (await users(client, team.admin, tab="nonsense"))["tab"] == "workers"


async def test_the_profile(client, team):
    await add_rate(60_000)
    await add_recording(CAM, 60)
    await pay(team.staff, team.ali, 10_000)
    body = (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.admin))).json()
    user = body["user"]  # USR-7
    assert (user["name"], user["phone"], user["role"], user["phone_verified"]) == ("Ali Worker", team.ali.phone, "worker", True)
    assert user["registered_at"] and body["email"] == CAM and body["staff"]["name"] == "Sam Staff"
    assert (body["summary"]["earned"], body["summary"]["paid"], body["summary"]["remaining"]) == (60_000, 10_000, 50_000)
    assert body["actions"] == {"make_staff": True, "remove_staff": False, "make_admin": False, "remove_admin": False,
                               "assign_staff": True, "block": True, "edit": False, "unlink": True, "decide_switch": False, "entity_logout": False}
    boss_view = (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.boss))).json()["actions"]
    assert boss_view["make_admin"] and boss_view["edit"]
    assert (await client.get("/api/users/424242", headers=auth(team.admin))).status_code == 404


async def test_a_staff_members_profile_lists_their_workers(client, team):
    await add_rate(60_000)
    await add_recording(CAM, 60)
    await assign(team.bek, team.staff)  # not linked yet
    await assign(team.cem, team.staff)
    await company_login(team.cem, "25177", ago=timedelta(hours=2))  # a company worker
    await assign(team.admin2, team.staff)  # an Admin can have a staff member too
    body = (await client.get(f"/api/users/{team.staff.id}", headers=auth(team.admin))).json()
    assert body["workers"] == 4
    assert [r["name"] for r in body["team"]] == ["Bek Worker", "Adam Admin", "Ali Worker", "Cem Worker"]  # attention first
    rows = {r["name"]: r for r in body["team"]}
    ali = rows["Ali Worker"]  # the same row as in the Users lists
    assert (ali["id"], ali["linked"], ali["remaining"], ali["role"], ali["staff"]["name"]) == (team.ali.id, True, 60_000, "worker", "Sam Staff")
    assert ali["phone_masked"].startswith("+998 ••") and team.ali.phone not in str(body["team"])
    assert (rows["Bek Worker"]["not_linked"], rows["Bek Worker"]["no_staff"]) == (True, False)
    assert (rows["Cem Worker"]["entity_id"], rows["Cem Worker"]["not_linked"]) == ("25177", False)
    assert rows["Adam Admin"]["role"] == "admin"
    # a worker moved to someone else leaves the list; a person with no workers has an empty one
    r = await client.post(f"/api/users/{team.bek.id}/staff", json={"staff_id": team.staff2.id}, headers=auth(team.admin))
    assert r.status_code == 200, r.text
    body = (await client.get(f"/api/users/{team.staff.id}", headers=auth(team.admin))).json()
    assert "Bek Worker" not in [r["name"] for r in body["team"]] and body["workers"] == 3
    assert [r["name"] for r in (await client.get(f"/api/users/{team.staff2.id}", headers=auth(team.admin))).json()["team"]] == ["Bek Worker"]
    for nobody in (team.ali, team.admin):
        body = (await client.get(f"/api/users/{nobody.id}", headers=auth(team.admin))).json()
        assert body["team"] == [] and body["workers"] == 0
    # only Admins open a profile
    assert (await client.get(f"/api/users/{team.staff.id}", headers=auth(team.staff))).status_code == 403


async def test_make_staff_and_remove_staff(client, team):
    r = await client.post(f"/api/users/{team.bek.id}/role", json={"role": "staff"}, headers=auth(team.admin))
    assert r.status_code == 200 and r.json()["role"] == "staff"
    me = (await client.get("/api/me", headers=auth(team.bek))).json()
    assert me["payments"] == ["money", "workers", "funds"]  # they gain My workers in Payments
    (told,) = await outbox_rows("user.role")  # USR-9: announced to the affected user
    assert told.chat_id == team.bek.telegram_id and "Staff" in told.text and "My workers" in told.text
    r = await client.post(f"/api/users/{team.bek.id}/role", json={"role": "worker"}, headers=auth(team.admin))
    assert r.status_code == 200
    assert (await client.get("/api/me", headers=auth(team.bek))).json()["payments"] == ["money"]
    async with db.ReadSession() as s:
        log = list(await s.scalars(select(AuditLog).where(AuditLog.action == "user.role_changed").order_by(AuditLog.id)))
    assert [(e.details["old"], e.details["new"], e.actor_id, e.target_user_id) for e in log] == [
        ("worker", "staff", team.admin.id, team.bek.id), ("staff", "worker", team.admin.id, team.bek.id)]


async def test_make_admin_and_remove_admin(client, team):
    r = await client.post(f"/api/users/{team.bek.id}/role", json={"role": "admin"}, headers=auth(team.boss))
    assert r.status_code == 200  # Worker becomes Admin
    assert "users" in (await client.get("/api/me", headers=auth(team.bek))).json()["sections"]
    r = await client.post(f"/api/users/{team.bek.id}/role", json={"role": "staff"}, headers=auth(team.boss))
    assert r.status_code == 200 and r.json()["role"] == "staff"  # Remove Admin: Admin becomes Staff
    r = await client.post(f"/api/users/{team.admin2.id}/role", json={"role": "worker"}, headers=auth(team.boss))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "role_change_invalid"  # not in one step
    r = await client.post(f"/api/users/{team.bek.id}/role", json={"role": "owner"}, headers=auth(team.boss))
    assert r.status_code == 400


async def test_removing_staff_is_refused_while_they_have_workers(client, team):
    await assign(team.bek, team.staff)
    code = await add_code("SAMSTAFF", staff=team.staff)
    r = await client.post(f"/api/users/{team.staff.id}/role", json={"role": "worker"}, headers=auth(team.admin))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "has_workers" and r.json()["detail"]["params"]["count"] == 2  # USR-14
    assert await current_staff(team.ali) == team.staff.id

    r = await client.post(f"/api/users/{team.staff.id}/role", json={"role": "worker", "move_workers_to": team.staff.id}, headers=auth(team.admin))
    assert r.status_code == 400
    r = await client.post(f"/api/users/{team.staff.id}/role", json={"role": "worker", "move_workers_to": team.cem.id}, headers=auth(team.admin))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "not_staff"

    r = await client.post(f"/api/users/{team.staff.id}/role", json={"role": "worker", "move_workers_to": team.staff2.id}, headers=auth(team.admin))
    assert r.status_code == 200 and r.json()["moved_workers"] == 2  # moved in one step
    assert await current_staff(team.ali) == team.staff2.id and await current_staff(team.bek) == team.staff2.id
    async with db.ReadSession() as s:
        assert (await s.get(InviteCode, code.id)).staff_id is None  # their code no longer assigns workers to them
        history = list(await s.scalars(select(StaffAssignment).where(StaffAssignment.worker_id == team.ali.id).order_by(StaffAssignment.id)))
    assert [(a.staff_id, a.ended_at is None) for a in history] == [(team.staff.id, False), (team.staff2.id, True)]
    told = await outbox_rows("staff.assigned")
    assert {m.chat_id for m in told} == {team.ali.telegram_id, team.bek.telegram_id, team.staff2.telegram_id}
    summary = next(m.text for m in told if m.chat_id == team.staff2.telegram_id)
    assert "2 workers were moved to you" in summary and "Ali Worker" in summary and "Bek Worker" in summary


async def test_a_removed_staff_member_who_still_holds_cash_stays_in_the_admin_totals(client, team):
    """The company's money must not drop out of the Admins' totals together with the role."""
    held = await fund(team.admin, team.staff2, 700_000)
    waiting = await fund(team.admin, team.staff2, 300_000, "awaiting")
    r = await client.post(f"/api/users/{team.staff2.id}/role", json={"role": "worker"}, headers=auth(team.admin))
    assert r.status_code == 200

    d = (await client.get("/api/admin/staff", headers=auth(team.admin))).json()
    row = next(s for s in d["staff"] if s["id"] == team.staff2.id)
    assert (row["former"], row["role"], row["cash_on_hand"], row["funding_awaiting"]) == (True, "worker", 700_000, 300_000)
    assert d["totals"]["staff_cash"] == 700_000
    assert d["totals"]["staff"] == 4 and not any(s["former"] for s in d["staff"] if s["id"] != team.staff2.id)

    # settled: the funding is voided and the one still waiting is cancelled, so they leave the list
    r = await client.post(f"/api/transfers/{held.id}/void", json={"reason": "returned the cash"}, headers=auth(team.boss))
    assert r.status_code == 200, r.text
    assert (await client.post(f"/api/transfers/{waiting.id}/cancel", json={}, headers=auth(team.admin))).status_code == 200
    d = (await client.get("/api/admin/staff", headers=auth(team.admin))).json()
    assert team.staff2.id not in [s["id"] for s in d["staff"]] and d["totals"]["staff_cash"] == 0


async def test_assigning_and_changing_the_responsible_staff_member(client, team):
    r = await client.post(f"/api/users/{team.bek.id}/staff", json={"staff_id": team.staff.id}, headers=auth(team.admin))
    assert r.status_code == 200 and await current_staff(team.bek) == team.staff.id
    told = {m.chat_id: m.text for m in await outbox_rows("staff.assigned")}
    assert "Sam Staff" in told[team.bek.telegram_id] and "+998 90" in told[team.bek.telegram_id]  # each other's name and phone
    assert "Bek Worker" in told[team.staff.telegram_id]

    clock.shift(timedelta(minutes=5))
    r = await client.post(f"/api/users/{team.bek.id}/staff", json={"staff_id": team.staff2.id}, headers=auth(team.admin))
    assert r.json() == {"staff_id": team.staff2.id, "previous_staff_id": team.staff.id}
    async with db.ReadSession() as s:
        rows = list(await s.scalars(select(StaffAssignment).where(StaffAssignment.worker_id == team.bek.id).order_by(StaffAssignment.id)))
    # USR-10: at most one at a time; the earlier one is kept as history, with who set it
    assert [(a.staff_id, a.ended_at is None, a.set_by_id) for a in rows] == [(team.staff.id, False, team.admin.id), (team.staff2.id, True, team.admin.id)]
    assert any("no longer your worker" in m.text for m in await outbox_rows("staff.unassigned", team.staff.telegram_id))

    r = await client.post(f"/api/users/{team.bek.id}/staff", json={"staff_id": None}, headers=auth(team.admin))
    assert r.status_code == 200 and await current_staff(team.bek) is None
    row = next(r for r in (await users(client, team.admin))["rows"] if r["id"] == team.bek.id)
    assert row["no_staff"] is True  # listed as No staff assigned


async def test_who_can_be_a_responsible_staff_member(client, team):
    post = lambda worker, staff: client.post(f"/api/users/{worker.id}/staff", json={"staff_id": staff.id}, headers=auth(team.admin))  # noqa: E731
    r = await post(team.staff, team.staff)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "own_staff"  # USR-15
    r = await post(team.bek, team.cem)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "not_staff"
    assert (await post(team.bek, team.admin2)).status_code == 200  # an Admin can be responsible for workers
    assert (await post(team.staff, team.staff2)).status_code == 200  # a staff member who records has a staff member too
    options = (await client.get("/api/staff-options", headers=auth(team.admin))).json()["staff"]
    assert {o["name"] for o in options} == {"Sam Staff", "Sara Staff", "Ada Admin", "Adam Admin", "Boss Super"}
    await client.post(f"/api/users/{team.staff2.id}/block", json={"blocked": True}, headers=auth(team.admin))
    r = await post(team.cem, team.staff2)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "staff_blocked"


async def test_blocking_and_unblocking_are_announced(client, team):
    await client.post(f"/api/users/{team.bek.id}/block", json={"blocked": True}, headers=auth(team.admin))
    (blocked,) = await outbox_rows("user.blocked")
    assert blocked.chat_id == team.bek.telegram_id and "disabled" in blocked.text
    await client.post(f"/api/users/{team.bek.id}/block", json={"blocked": True}, headers=auth(team.admin))  # again: nothing new
    assert len(await outbox_rows("user.blocked")) == 1
    await client.post(f"/api/users/{team.bek.id}/block", json={"blocked": False}, headers=auth(team.admin))
    (restored,) = await outbox_rows("user.unblocked")
    assert "restored" in restored.text


async def test_the_super_admin_corrects_registration_data(client, team):
    r = await client.patch(f"/api/users/{team.bek.id}", json={"full_name": "Bek"}, headers=auth(team.boss))
    assert r.status_code == 400 and r.json()["detail"]["code"] == "name_words"
    r = await client.patch(f"/api/users/{team.bek.id}", json={"phone": team.ali.phone}, headers=auth(team.boss))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "phone_taken"
    r = await client.patch(f"/api/users/{team.bek.id}", json={"full_name": "Bekzod Aliyev", "phone": "90 777 00 11"}, headers=auth(team.boss))
    assert r.json() == {"name": "Bekzod Aliyev", "phone": "+998907770011"}
    async with db.ReadSession() as s:
        bek = await s.get(User, team.bek.id)
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "user.edited"))
    assert bek.phone_verified is False and entry.actor_id == team.boss.id and set(entry.details["changes"]) == {"full_name", "phone"}


async def test_unlinking_an_email(client, team):
    r = await client.post(f"/api/users/{team.bek.id}/unlink", json={}, headers=auth(team.admin))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_linked"
    r = await client.post(f"/api/users/{team.ali.id}/unlink", json={}, headers=auth(team.admin))
    assert r.json() == {"email": CAM}
    assert (await client.get(f"/api/users/{team.ali.id}", headers=auth(team.admin))).json()["email"] is None
    async with db.ReadSession() as s:
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "link.removed"))
    assert entry.details == {"email": CAM, "keep_recordings": True} and entry.target_user_id == team.ali.id


async def test_the_audit_log_cannot_be_edited_or_deleted(client, team):
    """NFR-10: there is no endpoint for it, and the database itself refuses."""
    import pytest
    from sqlalchemy import delete, update
    from sqlalchemy.exc import DBAPIError

    await client.post(f"/api/users/{team.bek.id}/block", json={"blocked": True}, headers=auth(team.admin))
    for statement in (update(AuditLog).values(action="nothing"), delete(AuditLog)):
        async with db.WriteSession() as s:
            with pytest.raises(DBAPIError, match="audit log"):
                await s.execute(statement)
    async with db.ReadSession() as s:
        assert [e.action for e in await s.scalars(select(AuditLog))] == ["user.blocked"]
