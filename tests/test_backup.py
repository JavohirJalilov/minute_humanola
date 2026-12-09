"""The daily database backup (NFR-12): one a day, checked after it is written, and a failure doesn't
pass quietly."""

from datetime import timedelta

from backend import backup, clock, jobs
from tests.conftest import outbox_rows


def backups_in(folder) -> list:
    return sorted(folder.glob("*")) if folder.exists() else []


async def test_one_backup_a_day_and_it_holds_the_data(team, settings, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    monkeypatch.setattr(settings, "backup_time", "00:00")
    monkeypatch.setattr(settings, "backup_dir", str(folder))
    assert await jobs.backup_if_due(settings) is True
    (file,) = folder.glob("doppi-*.db")
    assert backup.verify(file)["users"] == 8  # opens like a restore would, with everyone in it
    assert backups_in(folder) == [file]  # one file is the whole backup: checking it leaves nothing beside it
    assert await jobs.backup_if_due(settings) is False  # one a day

    # what the check used to leave beside older backups is cleared away; a -wal with something in it is not
    (folder / "doppi-20260101-033000.db-shm").write_bytes(b"x" * 64)
    (folder / "doppi-20260101-033000.db-wal").write_bytes(b"")
    (folder / "doppi-20260102-033000.db-wal").write_bytes(b"frames")
    clock.shift(timedelta(days=1))
    assert await jobs.backup_if_due(settings) is True
    names = [f.name for f in backups_in(folder)]
    assert len(names) == 3 and "doppi-20260102-033000.db-wal" in names and not any(n.endswith("-shm") for n in names)
    assert len(list(folder.glob("doppi-*.db"))) == 2


async def test_a_failed_backup_is_reported_and_tried_again(team, settings, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    monkeypatch.setattr(settings, "backup_time", "00:00")
    monkeypatch.setattr(settings, "backup_dir", str(folder))
    working, tries = backup.copy, []

    def disk_full(source, target):
        tries.append(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"half a file")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup, "copy", disk_full)
    days = {settings.today()}
    assert await jobs.backup_if_due(settings) is False
    assert backups_in(folder) == []  # the half-written copy doesn't stay around looking like a backup
    (alert,) = await outbox_rows("backup.failed")
    assert alert.chat_id == team.boss.telegram_id and "No space left on device" in alert.text

    assert await jobs.backup_if_due(settings) is False and len(tries) == 1  # not every five minutes
    clock.shift(jobs.BACKUP_RETRY + timedelta(seconds=1))
    days.add(settings.today())
    assert await jobs.backup_if_due(settings) is False and len(tries) == 2  # but again after an hour
    assert len(await outbox_rows("backup.failed")) == len(days)  # the Super Admins hear once a day, not every hour

    monkeypatch.setattr(backup, "copy", working)
    clock.shift(jobs.BACKUP_RETRY + timedelta(seconds=1))
    assert await jobs.backup_if_due(settings) is True  # the disk has room again: today's backup is made after all
    assert len(list(folder.glob("doppi-*.db"))) == 1
    assert await jobs.backup_if_due(settings) is False
