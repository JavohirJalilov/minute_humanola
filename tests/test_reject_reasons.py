"""UseMinute's rejection reasons in the user's language (backend/services/reject_reasons.py), copied from the
camera bot. The web app reads the same list from backend/webapp/reasons.js."""

from pathlib import Path

from backend import db
from backend.services import notify, reject_reasons
from tests.conftest import TODAY, add_recording, outbox_rows

WEBAPP = Path(__file__).parent.parent / "backend" / "webapp"


def test_the_web_app_has_the_same_list():
    assert (WEBAPP / "reasons.js").read_text() == reject_reasons.js(), \
        "regenerate: python -m backend.services.reject_reasons js > backend/webapp/reasons.js"
    assert '<script src="reasons.js"></script>' in (WEBAPP / "index.html").read_text()


def test_reasons_are_read_from_useminutes_text():
    text = "User's face visible: 25% or more of the user's face is visible\nUser's face visible: again\nCamera obstruction: blocked"
    first, other = reject_reasons.parse(text)  # each reason once
    assert first.text("uz").title == "Yuz ko‘rinib qolgan" and first.text("ru").title == "Видно лицо"
    assert other.key is None and other.text("uz").title == "Camera obstruction"  # not in the list: as UseMinute wrote it


async def test_the_bot_names_the_reason_in_the_workers_language(settings, team):
    async with db.WriteSession() as s:
        ali = await s.get(type(team.ali), team.ali.id)
        ali.language = "uz"
        await s.commit()
    await add_recording("cam-01@example.com", 20, "rejected", day=TODAY,
                        rejection_reason="Incorrect camera setup: Camera in hand, rig-mounted camera")
    async with db.WriteSession() as s:
        await notify.rejections(s, settings)
        await s.commit()
    (summary,) = await outbox_rows("recordings.rejected")
    assert "Kamera noto‘g‘ri o‘rnatilgan" in summary.text and "Camera in hand" not in summary.text
