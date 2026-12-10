"""The conversation in the bot chat: registration (section 4), opening the app, the language, and
answering a transfer with the buttons under a message (PAY-2).

The steps of a conversation live in `context.user_data`:
    step      "device" | "install" | "first" | "last" | "phone" (registration), "decline" (typing a decline reason)
    lang      the language to speak
    device    the answer of the device step: a key of DEVICES, or COMPANY
    first     the first name accepted in its step
    last      the last name accepted in its step
    transfer  the transfer being declined
"""

import logging
from html import escape

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
    WebAppInfo,
)
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from bot.backend import Backend, BackendError, BackendUnavailable
from bot.texts import LANGUAGE_NAMES, LANGUAGES, default_language, t

log = logging.getLogger(__name__)
Context = ContextTypes.DEFAULT_TYPE

UNAVAILABLE = "The service is temporarily unavailable. Please try again in a minute."
# The phones the Minute Data app records on, as the person is asked about theirs. Nobody else can register.
DEVICES = {"iphone": "iPhone 12 or newer", "pixel": "Pixel 6 or newer", "galaxy": "Galaxy S21 or newer"}
OTHER_DEVICE = "Other phone"
# A company worker records with a camera or phone the company hands them (and logs in to the app with the
# Unique ID on their badge): their own phone doesn't matter, and it needs no Minute Data app
COMPANY, COMPANY_WORKER = "company", "Company worker"
# Where each of them gets the Minute Data app
APP_STORE = "https://apps.apple.com/us/app/minute-data/id6760918280"
GOOGLE_PLAY = "https://play.google.com/store/apps/details?id=com.bakerdata.minute&hl=en"
STORES = {"iphone": APP_STORE, "pixel": GOOGLE_PLAY, "galaxy": GOOGLE_PLAY}
NOT_REGISTERED = "You are not registered yet. Press /start to register."
BLOCKED = "⛔ Your access has been disabled. Contact an administrator."


def _backend(context: Context) -> Backend:
    return context.application.bot_data["backend"]


def _lang(update: Update, context: Context) -> str:
    return context.user_data.get("lang") or default_language(update.effective_user.language_code)


def _refusal(lang: str, error: BackendError) -> str:
    return t(lang, error.message, **error.params)


def open_app(lang: str, url: str | None) -> InlineKeyboardMarkup | None:
    """ONB-5: Telegram doesn't let a bot open a Web App by itself, so messages carry an Open app button."""
    if not url:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(t(lang, "📱 Open app"), web_app=WebAppInfo(url=url))]])


def language_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(name, callback_data=f"lang:{code}") for code, name in LANGUAGE_NAMES.items()]])


def device_buttons(lang: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(t(lang, label), callback_data=f"dev:{key}")] for key, label in DEVICES.items()]
    rows.append([InlineKeyboardButton(t(lang, COMPANY_WORKER), callback_data=f"dev:{COMPANY}")])
    return InlineKeyboardMarkup([*rows, [InlineKeyboardButton(t(lang, OTHER_DEVICE), callback_data="dev:other")]])


def install_buttons(lang: str, device: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(lang, "⬇️ Download Minute Data"), url=STORES[device])],
        [InlineKeyboardButton(t(lang, "✅ I have installed the app"), callback_data=f"inst:{device}")],
    ])


def phone_keyboard(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[KeyboardButton(t(lang, "📱 Share phone number"), request_contact=True)]],
                               resize_keyboard=True, one_time_keyboard=True)


# ---- registration


async def _ask_device(update: Update, context: Context) -> None:
    """Step 1: which phone they have, or that they record with the company's. Answered with a button."""
    lang = _lang(update, context)
    text = t(lang, "📱 Which phone do you have?") + "\n\n" + t(
        lang, "If the company gives you a camera or phone to record with, choose “{button}”.", button=t(lang, COMPANY_WORKER))
    await update.effective_chat.send_message(text, reply_markup=device_buttons(lang))


async def _ask_install(update: Update, context: Context) -> None:
    """Step 2: the Minute Data app from the store of their phone, and a button to say it is installed."""
    lang, device = _lang(update, context), context.user_data.get("device")
    if device not in DEVICES:
        context.user_data["step"] = "device"
        await _ask_device(update, context)
        return
    text = t(lang, "To record, you need the <b>Minute Data</b> app. Install it on your phone, then come back here and tap the button below.")
    await update.effective_chat.send_message(text, reply_markup=install_buttons(lang, device))


async def _ask_again(update: Update, context: Context) -> bool:
    """The first two steps are answered with a button: anything else shows the question again (ONB-6).
    Says whether the conversation is at one of them."""
    step = context.user_data.get("step")
    if step == "device":
        await _ask_device(update, context)
    elif step == "install":
        await _ask_install(update, context)
    return step in ("device", "install")


# The name is asked in two steps, the first name and then the last name, and the phone number comes only
# from the Share button: the same three steps as in the Report Humanola bot
NAME_QUESTIONS = {"first": "To register, send your <b>first name</b>.", "last": "Now send your <b>last name</b>."}
NAME_AGAIN = {"first": "Please send your first name.", "last": "Please send your last name."}
NAME_AS_TEXT = {"first": "Please send your first name as a text message.", "last": "Please send your last name as a text message."}
SHARE_PHONE = "Please share your phone number with the button below."


def _step(context: Context) -> str | None:
    """The step the conversation is at. Someone who was at the one-message name step when the bot was
    updated goes on from the first name."""
    step = context.user_data.get("step")
    if step == "name":
        step = context.user_data["step"] = "first"
    return step


async def _ask_name(update: Update, context: Context) -> None:
    """Steps 3 and 4: the first name, then the last name. The name in their Telegram profile is offered as
    a one-tap suggestion when it can be one (ONB-2)."""
    lang, tg, step = _lang(update, context), update.effective_user, _step(context)
    text, keyboard = t(lang, NAME_QUESTIONS[step]), ReplyKeyboardRemove()
    try:
        suggestion = await _backend(context).check_name_part((tg.first_name if step == "first" else tg.last_name) or "")
        text += "\n" + t(lang, "If your Telegram name below is right, just tap it.")
        keyboard = ReplyKeyboardMarkup([[KeyboardButton(suggestion)]], resize_keyboard=True, one_time_keyboard=True)
    except BackendError:
        pass  # the profile has no such name, or it is not a name: nothing to suggest
    await update.effective_chat.send_message(text, reply_markup=keyboard)


def _name(context: Context) -> str:
    return " ".join(x for x in (context.user_data.get("first"), context.user_data.get("last")) if x)


async def _ask_phone(update: Update, context: Context) -> None:
    """Step 5: the phone number, with the Share button only, so it is always the number of their Telegram."""
    lang = _lang(update, context)
    text = t(lang, "Thanks, {name}! Now share your <b>phone number</b> with the button below.", name=escape(_name(context)))
    await update.effective_chat.send_message(text, reply_markup=phone_keyboard(lang))


async def _greet(update: Update, context: Context, info: dict) -> None:
    """A registered person: greet by name and show the Open app button (ONB-8)."""
    user = info["user"]
    lang = context.user_data["lang"] = user["language"]
    if user["blocked"]:
        await update.effective_chat.send_message(t(lang, BLOCKED), reply_markup=ReplyKeyboardRemove())  # ROLE-6
        return
    text = t(lang, "Hello, {name}! Open the app to see your recordings and money.", name=escape(user["name"]))
    if not info.get("webapp_url"):
        text += "\n" + t(lang, "The app opens with the button next to the message field.")
    await update.effective_chat.send_message(text, reply_markup=open_app(lang, info.get("webapp_url")) or ReplyKeyboardRemove())


async def start(update: Update, context: Context) -> None:
    """/start. Registered: greet. Otherwise registration starts, or starts over, from the phone they have (ONB-9)."""
    tg = update.effective_user
    info = await _backend(context).lookup(tg.id, tg.username)
    if info["registered"]:
        context.user_data.clear()
        await _greet(update, context, info)
        return
    lang = _lang(update, context)
    context.user_data.clear()
    context.user_data.update(step="device", lang=lang)
    await update.effective_chat.send_message(
        t(lang, "👋 Welcome! This bot shows what you earned for recording on your phone and keeps track of your payments."),
        reply_markup=ReplyKeyboardRemove(),  # starting over: a keyboard of the earlier try goes away
    )  # in the language of their Telegram; /language and the app change it
    await _ask_device(update, context)


async def on_device(update: Update, context: Context) -> None:
    """A button of step 1. One of the listed phones goes on to the Minute Data app, a company worker
    straight to the name; any other phone can't register."""
    query, tg = update.callback_query, update.effective_user
    choice = query.data.split(":", 1)[1]
    info = await _backend(context).lookup(tg.id, tg.username)
    await query.answer()
    if info["registered"]:  # a button of an old message
        await _greet(update, context, info)
        return
    lang = context.user_data["lang"] = _lang(update, context)
    for key in ("first", "last"):
        context.user_data.pop(key, None)
    if choice == COMPANY:
        context.user_data.update(step="first", device=COMPANY)
        await _ask_name(update, context)
        return
    if choice not in DEVICES:
        # still at this step: the buttons stay, for someone who tapped the wrong one
        context.user_data["step"] = "device"
        context.user_data.pop("device", None)
        await update.effective_chat.send_message(t(lang, "Unfortunately, you cannot proceed with your current phone."))
        return
    context.user_data.update(step="install", device=choice)
    await _ask_install(update, context)


async def on_installed(update: Update, context: Context) -> None:
    """"I have installed the app" (step 2): registration goes on with the name."""
    query, tg = update.callback_query, update.effective_user
    device = query.data.split(":", 1)[1]
    info = await _backend(context).lookup(tg.id, tg.username)
    await query.answer()
    if info["registered"]:  # a button of an old message
        await _greet(update, context, info)
        return
    context.user_data["lang"] = _lang(update, context)
    if device not in DEVICES:
        return
    context.user_data["device"] = device
    step = _step(context)
    if step == "phone" and _name(context):  # tapped again later: the name is kept
        await _ask_phone(update, context)
        return
    if step != "last" or not context.user_data.get("first"):
        context.user_data["step"] = "first"
    await _ask_name(update, context)


async def _register(update: Update, context: Context, phone: str, verified: bool) -> None:
    """Save the account. The phone number is marked as shared through Telegram (ONB-5)."""
    tg, lang = update.effective_user, _lang(update, context)
    try:
        info = await _backend(context).register(
            telegram_id=tg.id, username=tg.username, full_name=_name(context), phone=phone,
            phone_verified=verified, language=lang, device=context.user_data.get("device"),
        )
    except BackendError as e:
        # ONB-6, ONB-7: the same question again, with a short explanation
        await update.effective_chat.send_message(_refusal(lang, e), reply_markup=phone_keyboard(lang))
        return
    context.user_data.clear()
    lang = context.user_data["lang"] = info["user"]["language"]
    await update.effective_chat.send_message(t(lang, "✅ You are registered, {name}!", name=escape(info["user"]["name"])),
                                             reply_markup=ReplyKeyboardRemove())
    text = t(lang, "Open the app to link your UseMinute account and see your recordings and money.")
    if not info.get("webapp_url"):
        text += "\n" + t(lang, "The app opens with the button next to the message field.")
    await update.effective_chat.send_message(text, reply_markup=open_app(lang, info.get("webapp_url")))


async def on_text(update: Update, context: Context) -> None:
    """A text message: the answer to the current step, or small talk."""
    step, lang, text = _step(context), _lang(update, context), update.effective_message.text or ""
    backend = _backend(context)
    if step in NAME_QUESTIONS:
        try:
            context.user_data[step] = await backend.check_name_part(text)
        except BackendError as e:
            # ONB-6: the same question again
            await update.effective_chat.send_message(_refusal(lang, e) + " " + t(lang, NAME_AGAIN[step]))
            return
        context.user_data["step"] = "last" if step == "first" else "phone"
        await (_ask_name if step == "first" else _ask_phone)(update, context)
    elif step == "phone":
        # a typed number could be anybody's: only the button, which sends the number of their Telegram
        await update.effective_chat.send_message(t(lang, SHARE_PHONE), reply_markup=phone_keyboard(lang))
    elif step == "decline":
        await _decline(update, context, context.user_data.get("transfer"), text)
    elif not await _ask_again(update, context):
        await _small_talk(update, context)


async def on_contact(update: Update, context: Context) -> None:
    """The Share phone number button. Only the person's own contact counts (ONB-3)."""
    lang, contact = _lang(update, context), update.effective_message.contact
    step = _step(context)
    if step in NAME_QUESTIONS:
        await update.effective_chat.send_message(t(lang, NAME_AS_TEXT[step]))
        return
    if step != "phone":
        if not await _ask_again(update, context):
            await _small_talk(update, context)
        return
    if contact.user_id != update.effective_user.id:
        await update.effective_chat.send_message(
            t(lang, "Please share <b>your own</b> contact with the button below."), reply_markup=phone_keyboard(lang))
        return
    try:
        phone = await _backend(context).check_phone(contact.phone_number)
    except BackendError as e:
        await update.effective_chat.send_message(_refusal(lang, e), reply_markup=phone_keyboard(lang))
        return
    await _register(update, context, phone, verified=True)


async def on_other(update: Update, context: Context) -> None:
    """A photo, a sticker, an unknown command…: during registration the question is asked again (ONB-6)."""
    step, lang = _step(context), _lang(update, context)
    if step in NAME_QUESTIONS:
        text = t(lang, "That is a command, not a name.") + " " + t(lang, NAME_AGAIN[step]) \
            if (update.effective_message.text or "").startswith("/") else t(lang, NAME_AS_TEXT[step])
        await update.effective_chat.send_message(text)
    elif step == "phone":
        await update.effective_chat.send_message(t(lang, SHARE_PHONE), reply_markup=phone_keyboard(lang))
    elif not await _ask_again(update, context):
        await _small_talk(update, context)


async def _small_talk(update: Update, context: Context) -> None:
    tg = update.effective_user
    info = await _backend(context).lookup(tg.id, tg.username)
    if info["registered"]:
        await _greet(update, context, info)
    else:
        await update.effective_chat.send_message(t(_lang(update, context), NOT_REGISTERED))


# ---- commands


async def app_command(update: Update, context: Context) -> None:
    if _step(context) in ("device", "install", "first", "last", "phone"):
        await on_other(update, context)
    else:
        await _small_talk(update, context)


async def language_command(update: Update, context: Context) -> None:
    await update.effective_chat.send_message(t(_lang(update, context), "🌐 Choose your language:"), reply_markup=language_buttons())


async def help_command(update: Update, context: Context) -> None:
    await update.effective_chat.send_message(t(
        _lang(update, context),
        "This bot shows what you earned for recording on your phone and keeps track of the money you are paid.\n\n"
        "/start — register or open the app\n/app — open the app\n/language — change the language",
    ))


async def on_language(update: Update, context: Context) -> None:
    """A language button. The choice also applies to the Web App and to notifications (APP-8)."""
    query, tg = update.callback_query, update.effective_user
    code = query.data.split(":", 1)[1]
    if code not in LANGUAGES:
        await query.answer()
        return
    info = await _backend(context).lookup(tg.id, tg.username)
    if info["registered"]:
        await _backend(context).set_language(tg.id, code)
    context.user_data["lang"] = code
    await query.answer(t(code, "Language: {name} ✅", name=LANGUAGE_NAMES[code]))
    step = _step(context)
    if await _ask_again(update, context):  # registration goes on in the new language
        pass
    elif step in NAME_QUESTIONS:
        await _ask_name(update, context)
    elif step == "phone":
        await _ask_phone(update, context)
    elif info["registered"]:
        await _greet(update, context, {**info, "user": {**info["user"], "language": code}})


# ---- answering a transfer (section 9)


async def on_transfer(update: Update, context: Context) -> None:
    """Accept / Decline (a payment) or Received / Not received (funding) under a bot message."""
    query, tg, lang = update.callback_query, update.effective_user, _lang(update, context)
    _, transfer_id, action = query.data.split(":")
    backend = _backend(context)
    try:
        if action == "a":
            await backend.answer(int(transfer_id), tg.id, True)
            await query.answer(t(lang, "✅ Recorded: received"))
            return
        info = await backend.transfer(int(transfer_id), tg.id)
        if not info["can_answer"]:
            # Answered already, here or in the Web App (PAY-5): asking again makes the backend tidy the buttons
            await backend.answer(int(transfer_id), tg.id, False)
            return
    except BackendError as e:
        await query.answer(_refusal(lang, e), show_alert=True)
        return
    # PAY-3: declining offers an optional reason
    context.user_data.update(step="decline", transfer=int(transfer_id))
    await query.answer()
    await update.effective_chat.send_message(
        t(lang, "You are about to answer <b>not received</b>. Send the reason as a message, or decline without a reason."),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(t(lang, "Decline without a reason"), callback_data=f"trd:{transfer_id}:skip"),
            InlineKeyboardButton(t(lang, "↩️ Back"), callback_data=f"trd:{transfer_id}:back"),
        ]]),
    )


def _leave_decline(context: Context) -> None:
    context.user_data.pop("step", None)
    context.user_data.pop("transfer", None)


async def on_decline_choice(update: Update, context: Context) -> None:
    """The buttons under the "send the reason" message."""
    query, tg, lang = update.callback_query, update.effective_user, _lang(update, context)
    _, transfer_id, choice = query.data.split(":")
    if context.user_data.get("step") == "decline":
        _leave_decline(context)
    if choice == "back":
        await query.answer()
        await query.edit_message_text(t(lang, "Nothing was changed. You can still answer with the buttons above."))
        return
    try:
        await _backend(context).answer(int(transfer_id), tg.id, False)
    except BackendError as e:
        await query.answer(_refusal(lang, e), show_alert=True)
        await query.edit_message_text(_refusal(lang, e))
        return
    await query.answer(t(lang, "⛔ Recorded: not received"))
    await query.edit_message_text(t(lang, "⛔ Recorded: not received. The sender has been told."))


async def _decline(update: Update, context: Context, transfer_id: int | None, reason: str) -> None:
    """The reason arrived as a message."""
    lang = _lang(update, context)
    _leave_decline(context)
    if transfer_id is None:
        return
    try:
        await _backend(context).answer(transfer_id, update.effective_user.id, False, reason)
    except BackendError as e:
        await update.effective_chat.send_message(_refusal(lang, e))
        return
    await update.effective_chat.send_message(t(lang, "⛔ Recorded: not received. The sender has been told."))


# ---- errors


async def on_error(update: object, context: Context) -> None:
    """The backend is down: say so instead of going silent. Anything else is logged without message content."""
    if not isinstance(context.error, BackendUnavailable):
        log.error("Handler failed: %s", type(context.error).__name__, exc_info=context.error)
    if not isinstance(update, Update) or update.effective_chat is None:
        return
    lang = _lang(update, context) if update.effective_user else "uz"
    try:
        if update.callback_query is not None:
            await update.callback_query.answer(t(lang, UNAVAILABLE), show_alert=True)
        else:
            await update.effective_chat.send_message(t(lang, UNAVAILABLE))
    except Exception:
        pass


def add_handlers(application: Application) -> None:
    private = filters.ChatType.PRIVATE
    application.add_handler(CommandHandler("start", start, filters=private))
    application.add_handler(CommandHandler("app", app_command, filters=private))
    application.add_handler(CommandHandler("language", language_command, filters=private))
    application.add_handler(CommandHandler("help", help_command, filters=private))
    application.add_handler(CallbackQueryHandler(on_language, pattern=r"^lang:\w+$"))
    application.add_handler(CallbackQueryHandler(on_device, pattern=r"^dev:\w+$"))
    application.add_handler(CallbackQueryHandler(on_installed, pattern=r"^inst:\w+$"))
    application.add_handler(CallbackQueryHandler(on_transfer, pattern=r"^tr:\d+:[ad]$"))
    application.add_handler(CallbackQueryHandler(on_decline_choice, pattern=r"^trd:\d+:(skip|back)$"))
    application.add_handler(MessageHandler(private & filters.CONTACT, on_contact))
    application.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, on_text))
    application.add_handler(MessageHandler(private, on_other))
    application.add_error_handler(on_error)
