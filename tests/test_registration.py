"""Section 4: registration in the bot chat (ONB-1..12), end to end: bot handlers → backend API → database."""

import pytest
from sqlalchemy import select

from backend import db
from backend.errors import AppError
from backend.models import AuditLog, User
from backend.services import registration
from tests.conftest import add_user, auth, buttons_of

PROFILE = {"first_name": "Aziz", "last_name": "Karimov", "username": "aziz_k", "language_code": "en"}


async def begin(chat, telegram_id: int, device: str = "iphone") -> None:
    """Press Start from a Telegram set to English, so the tests can read the bot's answers, say which
    phone and that the Minute Data app is installed: the bot now asks for the first name."""
    await chat.say(telegram_id, "/start", **PROFILE)
    await chat.tap(telegram_id, f"dev:{device}", **PROFILE)
    await chat.tap(telegram_id, f"inst:{device}", **PROFILE)


async def name(chat, telegram_id: int, first: str = "Aziz", last: str = "Karimov", **user) -> None:
    """The first name, then the last name: the bot now asks for the phone number."""
    await chat.say(telegram_id, first, **(user or PROFILE))
    await chat.say(telegram_id, last, **(user or PROFILE))


async def the_user(telegram_id: int) -> User | None:
    async with db.ReadSession() as s:
        return await s.scalar(select(User).where(User.telegram_id == telegram_id))


# ---- the whole flow


async def test_start_phone_app_name_number_registers_a_worker(chat, client):
    await chat.say(7, "/start", **PROFILE)
    welcome, which = chat.telegram.messages(7)
    # no language question: the bot speaks the language of their Telegram (English here) straight away
    assert "Welcome" in welcome["text"] and not buttons_of(welcome)
    # first, which phone they have: a button each, under the message
    assert "Which phone" in which["text"] and "inline_keyboard" in which["reply_markup"]
    assert [(b["text"], b["callback_data"]) for b in buttons_of(which)] == [
        ("iPhone 12 or newer", "dev:iphone"), ("Pixel 6 or newer", "dev:pixel"), ("Galaxy S21 or newer", "dev:galaxy"),
        ("Company worker", "dev:company"), ("Other phone", "dev:other")]
    assert "choose “Company worker”" in which["text"]
    assert all(len(row) == 1 for row in which["reply_markup"]["inline_keyboard"])  # one under another

    # then the Minute Data app, from the store of that phone, and a button to say it is installed
    await chat.tap(7, "dev:iphone", **PROFILE)
    install = chat.telegram.last(7)
    download, installed = buttons_of(install)
    assert "Minute Data" in install["text"] and "inline_keyboard" in install["reply_markup"]
    assert download["url"] == "https://apps.apple.com/us/app/minute-data/id6760918280"
    assert (installed["text"], installed["callback_data"]) == ("✅ I have installed the app", "inst:iphone")
    assert await the_user(7) is None

    await chat.tap(7, "inst:iphone", **PROFILE)
    question = chat.telegram.last(7)
    assert "first name" in question["text"]
    assert [b["text"] for b in buttons_of(question)] == ["Aziz"]  # ONB-2: one-tap suggestion

    await chat.say(7, "  Aziz ", **PROFILE)
    question = chat.telegram.last(7)
    assert "last name" in question["text"] and [b["text"] for b in buttons_of(question)] == ["Karimov"]
    assert await the_user(7) is None

    await chat.say(7, " Karimov  ", **PROFILE)
    ask_phone = chat.telegram.last(7)
    assert "Thanks, Aziz Karimov" in ask_phone["text"] and "phone number" in ask_phone["text"]
    assert buttons_of(ask_phone)[0]["request_contact"] is True  # the Share phone number button

    await chat.share_contact(7, "998901234567", **PROFILE)
    done, open_app = chat.telegram.messages(7)[-2:]
    assert "You are registered, Aziz Karimov" in done["text"]
    assert done["reply_markup"] == {"remove_keyboard": True}
    assert buttons_of(open_app)[0]["web_app"]["url"].startswith("https://pay.test/webapp/v/")  # ONB-5: Open app

    user = await the_user(7)
    assert (user.full_name, user.phone, user.phone_verified, user.role) == ("Aziz Karimov", "+998901234567", True, "worker")
    assert (user.username, user.language, user.is_blocked) == ("aziz_k", "en", False)  # ONB-12
    assert user.registered_at is not None
    # ONB-10: no approval step, the Web App works at once
    r = await client.get("/api/me", headers=auth(7))
    assert r.status_code == 200 and r.json()["user"]["role"] == "worker" and r.json()["start"] == "progress"


async def test_a_typed_phone_number_is_not_taken(chat):
    """Only the Share button: it sends the number of their own Telegram, a typed one could be anybody's."""
    await begin(chat, 8)
    await name(chat, 8)
    for text in ("90 123-45 (67)", "+998 90 123 45 67"):
        await chat.say(8, text, **PROFILE)
        last = chat.telegram.last(8)
        assert "with the button below" in last["text"] and buttons_of(last)[0]["request_contact"]
    assert await the_user(8) is None
    await chat.share_contact(8, "+998 90 123 45 67", **PROFILE)
    user = await the_user(8)
    assert user.phone == "+998901234567" and user.phone_verified is True  # ONB-5


async def test_registration_is_audited(chat):
    await begin(chat, 8)
    await name(chat, 8)
    await chat.share_contact(8, "998901234567", **PROFILE)
    async with db.ReadSession() as s:
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "user.registered"))
    assert entry is not None and entry.details == {"phone_verified": True, "device": "iphone"}  # and the phone they said


@pytest.mark.parametrize("text, code", [
    ("", "name_length"), ("x" * 65, "name_length"), ("Aziz2", "name_chars"), ("@ziz", "name_chars"), ("- -", "name_chars"),
    ("/Aziz", "name_command"),
])
def test_first_and_last_names_that_are_refused(text, code):
    with pytest.raises(AppError) as e:
        registration.clean_name_part(text)
    assert e.value.code == code


@pytest.mark.parametrize("text, part", [
    ("  Aziz ", "Aziz"), ("O'g'iloy", "O'g'iloy"), ("Mirzo-Ulug'bek  qizi", "Mirzo-Ulug'bek qizi"), ("Каримов", "Каримов"), ("x" * 64, "x" * 64),
])
def test_first_and_last_names_that_are_accepted(text, part):
    assert registration.clean_name_part(text) == part


# ---- each rule


@pytest.mark.parametrize("text, code", [
    ("Aziz", "name_words"),  # one word
    ("A", "name_length"),
    ("x" * 70 + " " + "y" * 70, "name_length"),  # 141 characters
    ("Aziz Karimov 2", "name_chars"),
    ("Aziz K@rimov", "name_chars"),
    ("/Aziz Karimov", "name_command"),
    ("- -", "name_words"),
])
def test_names_that_are_refused(text, code):
    with pytest.raises(AppError) as e:
        registration.clean_name(text)
    assert e.value.code == code


@pytest.mark.parametrize("text, name", [
    ("Aziz Karimov", "Aziz Karimov"),
    ("  Aziz \n  Karimov  ", "Aziz Karimov"),  # extra spaces are trimmed
    ("O'g'iloy Mirzo-Ulug'bek qizi", "O'g'iloy Mirzo-Ulug'bek qizi"),
    ("Азиз Каримов", "Азиз Каримов"),
    ("x" * 63 + " " + "y" * 64, "x" * 63 + " " + "y" * 64),  # exactly 128
])
def test_names_that_are_accepted(text, name):
    assert registration.clean_name(text) == name


@pytest.mark.parametrize("text, phone", [
    ("901234567", "+998901234567"),
    ("+998 (90) 123-45-67", "+998901234567"),
    ("998901234567", "+998901234567"),
    ("+7 912 345 67 89", "+79123456789"),
    ("+123456789012345", "+123456789012345"),  # 15 digits
])
def test_phones_that_are_accepted(text, phone):
    assert registration.clean_phone(text) == phone


@pytest.mark.parametrize("text", ["12345678", "+1234567890123456", "90 123 45 6x", "", "phone", "++998901234567"])
def test_phones_that_are_refused(text):
    with pytest.raises(AppError) as e:
        registration.clean_phone(text)
    assert e.value.code == "phone_invalid"


async def test_invalid_name_repeats_the_question(chat):
    await begin(chat, 7)
    await chat.say(7, "Aziz 2", **PROFILE)
    assert chat.telegram.last(7)["text"] == "A name has only letters. Please send your first name."  # ONB-6
    await chat.send_photo(7, **PROFILE)
    assert "first name as a text message" in chat.telegram.last(7)["text"]  # ONB-1: text only
    await chat.share_contact(7, "998901234567", **PROFILE)  # not yet
    assert "first name as a text message" in chat.telegram.last(7)["text"]
    await chat.say(7, "/skip", **PROFILE)
    assert chat.telegram.last(7)["text"] == "That is a command, not a name. Please send your first name."  # no Skip (ONB-6)
    await chat.say(7, "Aziz", **PROFILE)
    assert "last name" in chat.telegram.last(7)["text"]
    await chat.say(7, "x" * 65, **PROFILE)
    assert chat.telegram.last(7)["text"] == "A name is up to 64 characters. Please send your last name."
    await chat.send_photo(7, **PROFILE)
    assert "last name as a text message" in chat.telegram.last(7)["text"]
    assert await the_user(7) is None
    await chat.say(7, "Karimov", **PROFILE)
    assert "phone number" in chat.telegram.last(7)["text"]


async def test_someone_elses_contact_is_refused(chat):
    await begin(chat, 7)
    await name(chat, 7)
    await chat.share_contact(7, "998901234567", owner_id=555, **PROFILE)  # ONB-3: a forwarded contact
    assert "your own" in chat.telegram.last(7)["text"]
    assert await the_user(7) is None


async def test_anything_but_the_share_button_repeats_the_phone_question(chat):
    await begin(chat, 7)
    await name(chat, 7)
    for send in (lambda: chat.say(7, "12345", **PROFILE), lambda: chat.send_photo(7, **PROFILE),
                 lambda: chat.say(7, "/skip", **PROFILE)):  # no Skip at this step either
        await send()
        last = chat.telegram.last(7)
        assert last["text"] == "Please share your phone number with the button below." and buttons_of(last)[0]["request_contact"]
    assert await the_user(7) is None


async def test_phone_of_another_account_is_refused(chat):
    other = await add_user(50, "Other Person")
    await begin(chat, 7)
    await name(chat, 7)
    await chat.share_contact(7, other.phone, **PROFILE)
    assert "already used by another account" in chat.telegram.last(7)["text"]  # ONB-7
    assert await the_user(7) is None
    await chat.share_contact(7, "+998 90 000 00 01", **PROFILE)  # still on the phone step
    assert (await the_user(7)).phone == "+998900000001"


async def test_start_again_after_registering_greets_by_name(chat):
    await add_user(7, "Aziz Karimov")  # language: English
    await chat.say(7, "/start", **PROFILE)
    (greeting,) = chat.telegram.messages(7)
    assert "Hello, Aziz Karimov" in greeting["text"] and buttons_of(greeting)[0]["web_app"]  # ONB-8
    async with db.ReadSession() as s:
        assert len(list(await s.scalars(select(User)))) == 1


async def test_start_in_the_middle_restarts_from_the_phone_they_have(chat):
    await begin(chat, 7)
    await name(chat, 7, "Wrong", "Person")
    assert "phone number" in chat.telegram.last(7)["text"]
    await chat.say(7, "/start", **PROFILE)  # ONB-9
    welcome, which = chat.telegram.messages(7)[-2:]
    assert welcome["reply_markup"] == {"remove_keyboard": True}  # the Share phone number button goes away
    assert "Which phone" in which["text"]
    await chat.say(7, "Aziz", **PROFILE)  # not yet: the phone comes first
    assert "Which phone" in chat.telegram.last(7)["text"] and await the_user(7) is None
    await chat.tap(7, "dev:galaxy", **PROFILE)
    await chat.tap(7, "inst:galaxy", **PROFILE)
    assert "first name" in chat.telegram.last(7)["text"]  # the name of the earlier try is forgotten
    await name(chat, 7)
    await chat.share_contact(7, "998901234567", **PROFILE)
    assert (await the_user(7)).full_name == "Aziz Karimov"


# ---- the phone they have, and the Minute Data app


@pytest.mark.parametrize("device, store", [
    ("iphone", "https://apps.apple.com/us/app/minute-data/id6760918280"),
    ("pixel", "https://play.google.com/store/apps/details?id=com.bakerdata.minute&hl=en"),
    ("galaxy", "https://play.google.com/store/apps/details?id=com.bakerdata.minute&hl=en"),
])
async def test_each_supported_phone_gets_the_app_from_its_own_store(chat, device, store):
    await chat.say(7, "/start", **PROFILE)
    await chat.tap(7, f"dev:{device}", **PROFILE)
    download, installed = buttons_of(chat.telegram.last(7))
    assert download["url"] == store and installed["callback_data"] == f"inst:{device}"
    await chat.tap(7, f"inst:{device}", **PROFILE)
    await name(chat, 7)
    await chat.share_contact(7, "998901234567", **PROFILE)
    async with db.ReadSession() as s:
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "user.registered"))
    assert (await the_user(7)) is not None and entry.details["device"] == device


async def test_another_phone_cannot_register(chat):
    await chat.say(7, "/start", **PROFILE)
    await chat.tap(7, "dev:other", **PROFILE)
    refusal = chat.telegram.last(7)
    assert refusal["text"] == "Unfortunately, you cannot proceed with your current phone." and not buttons_of(refusal)
    # nothing they send gets them further: the bot asks about the phone again
    for text in ("Aziz Karimov", "901234567", "/app"):
        await chat.say(7, text, **PROFILE)
        assert "Which phone" in chat.telegram.last(7)["text"]
    await chat.share_contact(7, "998901234567", **PROFILE)
    assert "Which phone" in chat.telegram.last(7)["text"]
    await chat.send_photo(7, **PROFILE)
    assert "Which phone" in chat.telegram.last(7)["text"]
    assert await the_user(7) is None
    # tapped the wrong button: the others still work
    await chat.tap(7, "dev:pixel", **PROFILE)
    assert "Minute Data" in chat.telegram.last(7)["text"]


async def test_a_company_worker_registers_whatever_their_own_phone(chat):
    """They record with a camera or phone the company hands them: no phone model to pass, no app to install."""
    await chat.say(7, "/start", **PROFILE)
    await chat.tap(7, "dev:other", **PROFILE)  # an older phone of their own: refused ...
    assert "cannot proceed" in chat.telegram.last(7)["text"]
    await chat.tap(7, "dev:company", **PROFILE)  # ... but that is not what they record with
    question = chat.telegram.last(7)
    assert "first name" in question["text"] and [b["text"] for b in buttons_of(question)] == ["Aziz"]
    assert not any("Minute Data" in text for text in chat.telegram.texts(7))  # the app was never brought up
    await name(chat, 7)
    await chat.share_contact(7, "998901234567", **PROFILE)
    assert "You are registered, Aziz Karimov" in chat.telegram.messages(7)[-2]["text"]
    async with db.ReadSession() as s:
        entry = await s.scalar(select(AuditLog).where(AuditLog.action == "user.registered"))
    assert (await the_user(7)).role == "worker" and entry.details == {"phone_verified": True, "device": "company"}


async def test_the_name_is_not_asked_before_the_app_is_installed(chat):
    await chat.say(7, "/start", **PROFILE)
    await chat.tap(7, "dev:iphone", **PROFILE)
    for send in (lambda: chat.say(7, "Aziz Karimov", **PROFILE), lambda: chat.send_photo(7, **PROFILE),
                 lambda: chat.share_contact(7, "998901234567", **PROFILE), lambda: chat.say(7, "/app", **PROFILE)):
        await send()
        again = chat.telegram.last(7)  # the same step again, with its buttons
        assert "Minute Data" in again["text"] and [b.get("callback_data") for b in buttons_of(again)] == [None, "inst:iphone"]
    assert await the_user(7) is None
    await chat.tap(7, "inst:iphone", **PROFILE)
    assert "first name" in chat.telegram.last(7)["text"]
    # the button tapped again after a name was given: the name is kept
    await chat.say(7, "Aziz", **PROFILE)
    await chat.tap(7, "inst:iphone", **PROFILE)
    assert "last name" in chat.telegram.last(7)["text"]
    await chat.say(7, "Karimov", **PROFILE)
    await chat.tap(7, "inst:iphone", **PROFILE)
    assert "Thanks, Aziz Karimov" in chat.telegram.last(7)["text"]
    await chat.share_contact(7, "998901234567", **PROFILE)
    assert (await the_user(7)).full_name == "Aziz Karimov"


async def test_a_button_of_the_registration_does_nothing_to_a_registered_person(chat):
    await add_user(7, "Aziz Karimov")
    for data in ("dev:other", "dev:iphone", "dev:company", "inst:iphone"):
        await chat.tap(7, data, **PROFILE)
        last = chat.telegram.last(7)
        assert "Hello, Aziz Karimov" in last["text"] and buttons_of(last)[0]["web_app"]


@pytest.mark.parametrize("language, which, company, refusal, app, asked", [
    ("ru", "Какой у вас телефон", "Сотрудник компании", "К сожалению", "Minute Data", ("своё <b>имя</b>", "<b>фамилию</b>", "кнопкой ниже")),
    ("uz", "Telefoningiz qaysi", "Kompaniya xodimi", "Afsuski", "Minute Data", ("<b>ismingizni</b>", "<b>familiyangizni</b>", "tugma orqali")),
])
async def test_the_new_steps_speak_uzbek_and_russian(chat, language, which, company, refusal, app, asked):
    person = {"first_name": "Aziz", "last_name": "Karimov", "language_code": language}
    await chat.say(7, "/start", **person)
    question = chat.telegram.last(7)
    assert which in question["text"] and f"«{company}»" in question["text"]  # the hint names the button as it is written
    assert company in [b["text"] for b in buttons_of(question)]
    assert all("or newer" not in b["text"] and b["text"] not in ("Other phone", "Company worker") for b in buttons_of(question))
    await chat.tap(7, "dev:other", **person)
    assert refusal in chat.telegram.last(7)["text"]
    await chat.tap(7, "dev:galaxy", **person)
    install = chat.telegram.last(7)
    assert app in install["text"] and all("Download" not in b["text"] and "installed" not in b["text"] for b in buttons_of(install))
    await chat.tap(7, "inst:galaxy", **person)
    assert asked[0] in chat.telegram.last(7)["text"]
    await chat.say(7, "Aziz", **person)
    assert asked[1] in chat.telegram.last(7)["text"]
    await chat.say(7, "Karimov", **person)
    assert asked[2] in chat.telegram.last(7)["text"]
    await chat.say(7, "901234567", **person)  # typed: the button is asked for again
    assert asked[2] in chat.telegram.last(7)["text"] and await the_user(7) is None


async def test_language_follows_telegram_and_can_be_changed(chat):
    await chat.say(7, "/start", first_name="Азиз", last_name="Каримов", language_code="ru")  # NFR-15
    assert "Какой у вас телефон" in chat.telegram.last(7)["text"]
    await chat.say(8, "/start", first_name="Aziz", last_name="Karimov", language_code="de")
    assert "Telefoningiz qaysi" in chat.telegram.last(8)["text"]  # Uzbek unless Telegram is Russian or English
    await chat.say(9, "/start", first_name="Aziz", last_name="Karimov", language_code="en-GB")
    assert "Which phone" in chat.telegram.last(9)["text"]
    # the language changed in the middle: the step they are at is asked again in it
    await chat.tap(8, "lang:en", first_name="Aziz", last_name="Karimov", language_code="de")
    assert "Which phone" in chat.telegram.last(8)["text"]
    await chat.tap(8, "dev:pixel", first_name="Aziz", last_name="Karimov", language_code="de")
    await chat.tap(8, "lang:ru", first_name="Aziz", last_name="Karimov", language_code="de")
    assert "Установите его на телефон" in chat.telegram.last(8)["text"]
    await chat.tap(8, "lang:en", first_name="Aziz", last_name="Karimov", language_code="de")
    await chat.tap(8, "inst:pixel", first_name="Aziz", last_name="Karimov", language_code="de")
    assert "first name" in chat.telegram.last(8)["text"]
    await chat.say(8, "Aziz", language_code="de")
    await chat.tap(8, "lang:ru", first_name="Aziz", last_name="Karimov", language_code="de")
    assert "<b>фамилию</b>" in chat.telegram.last(8)["text"]  # the last name is asked again, in Russian
    await chat.tap(8, "lang:en", first_name="Aziz", last_name="Karimov", language_code="de")
    await chat.say(8, "Karimov", language_code="de")
    await chat.share_contact(8, "998901234567", language_code="de")
    assert (await the_user(8)).language == "en"


async def test_language_change_after_registering_is_remembered(chat, client):
    user = await add_user(7, "Aziz Karimov", language="uz")
    await chat.tap(7, "lang:ru")
    assert (await the_user(7)).language == "ru"  # APP-8: one choice for the bot and the Web App
    r = await client.post("/api/me/language", json={"language": "en"}, headers=auth(user))
    assert r.status_code == 200 and (await the_user(7)).language == "en"
    r = await client.post("/api/me/language", json={"language": "de"}, headers=auth(user))
    assert r.status_code == 400


async def test_unregistered_person_is_sent_to_start(chat, client):
    await chat.say(7, "hello", **PROFILE)
    assert "/start" in chat.telegram.last(7)["text"]
    r = await client.get("/api/me", headers=auth(7))  # ONB-11
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_registered"


async def test_blocked_person_is_told_access_is_disabled(chat, client):
    await add_user(7, "Aziz Karimov", is_blocked=True)
    await chat.say(7, "/start", **PROFILE)
    (only,) = chat.telegram.messages(7)
    assert "access has been disabled" in only["text"] and not buttons_of(only)  # ROLE-6
    r = await client.get("/api/me", headers=auth(7))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "blocked"


async def test_one_telegram_account_is_one_user(chat):
    await begin(chat, 7)
    await name(chat, 7)
    await chat.share_contact(7, "998901234567", **PROFILE)
    r = await chat.backend.register(telegram_id=7, username=None, full_name="Someone Else", phone="+998900000009",
                                    phone_verified=False, language="uz")
    assert r["user"]["name"] == "Aziz Karimov"  # ONB-8: registering again changes nothing
    async with db.ReadSession() as s:
        assert len(list(await s.scalars(select(User)))) == 1


async def test_the_bot_api_needs_the_bot_key(client):
    r = await client.post("/internal/users/lookup", json={"telegram_id": 7})
    assert r.status_code == 401
    r = await client.post("/internal/users/lookup", json={"telegram_id": 7}, headers={"X-Bot-Key": "wrong"})
    assert r.status_code == 401
