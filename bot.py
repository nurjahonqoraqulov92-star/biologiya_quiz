import asyncio
import csv
import io
import logging
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand, BufferedInputFile, CallbackQuery, ErrorEvent, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove,
)
from dotenv import load_dotenv

import assistant
from answers import (
    AnswerError, Incomplete, format_answers, is_choice, docx_text, is_correct, looks_like_key, pdf_text, ranges,
    parse_typed, read_fix, read_key, read_student,
)
from db import DB, load
from names import BadName, clean_name

BASE = Path(__file__).parent
TASHKENT = timezone(timedelta(hours=5))
DAY_MINUTES = 1440
MAX_DAYS_AHEAD = 365  # undan uzog'i ko'pincha yil xato yozilgani
WEEKDAYS = ("dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba")
WARN_BEFORE = 10 * 60  # tugashiga shuncha soniya qolganda eslatiladi
MAX_KEY_SIZE = 20 * 1024 * 1024  # Telegram botlari uchun yuklab olish chegarasi

BTN_TESTS = "📝 Testlar"
BTN_HELP = "🆘 Yordam"
SUPPORT_ID = 7956307081  # Gemini javob bera olmagan savollar shu odamning shaxsiy chatiga yoziladi
HELP_LENGTH = 500  # savol uzunligi, belgi
HELP_PER_DAY = 20  # bir kishining Gemini'ga kunlik savollari
RATING_TOP = 20
USERS_PAGE = 30
MEDALS = {1: "🥇 ", 2: "🥈 ", 3: "🥉 "}
MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_TESTS), KeyboardButton(text=BTN_HELP)]],
    resize_keyboard=True,
)
# Ro'yxatdan o'tmagan va tasdiq kutayotganlarga
HELP_MENU = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_HELP)]], resize_keyboard=True)
BTN_NEW = "➕ Yangi test"
BTN_RESULTS = "📊 Natijalar"
BTN_RATING = "🏆 Reyting"
BTN_USERS = "👥 O'quvchilar"
BTN_DELETE = "🗑 Testni o'chirish"
ADMIN_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_NEW), KeyboardButton(text=BTN_RESULTS)],
              [KeyboardButton(text=BTN_RATING), KeyboardButton(text=BTN_USERS)],
              [KeyboardButton(text=BTN_DELETE)]],
    resize_keyboard=True, is_persistent=True,
)
# Yangilanishdan keyin hammaga bir marta boradigan xabar. NEWS_ID o'zgarmaguncha qayta yuborilmaydi
NEWS_ID = "2027-01-01"
NEWS = (
    "🎉 <b>Bot yangilandi!</b>\n\n"
    f"🆘 <b>Yordam.</b> Biror narsani tushunmasangiz, pastdagi «{BTN_HELP}» tugmasini bosib savolingizni yozing. "
    "Javob yetarli bo'lmasa, adminga yozishingiz mumkin.\n\n"
    "✍️ <b>Javob yozish osonlashdi.</b> <code>1a 2b 3c</code>, <code>1) A</code> yoki <code>1-savol: A</code> deb yozsangiz ham "
    "bot tushunadi. Tushunmagan joyini o'zi ko'rsatadi.\n\n"
    f"📅 <b>Test sanasi.</b> «{BTN_TESTS}» bo'limida hali ochilmagan testning kuni va soati ko'rinadi."
)
NEWS_DELAY = 60  # soniya: bot shuncha vaqt barqaror ishlagachgina xabar ketadi
HOW_TO = (
    "✍️ <b>Javobni shunday yozing:</b>\n<code>1a 2b 3c</code>\n\n"
    "🔄 O'zgartirish: qayta yuboring, masalan <code>2d</code>"
)
HOW_TO_SHORT = "Shunday yozing: <code>1a 2b 3c</code>"


def split_types(key):
    """(variantli, yoziladigan) savollar raqami"""
    choice = [n for n in sorted(key) if is_choice(key[n])]
    return choice, [n for n in sorted(key) if not is_choice(key[n])]


def how_to(key, short=False):
    choice, written = split_types(key)
    if not written:
        return HOW_TO_SHORT if short else HOW_TO
    lines = []
    if choice:
        letters = " ".join(f"{n}{a}" for n, a in zip(choice, "abc"))
        lines.append(f"🔤 {ranges(choice)}: <code>{letters}</code>")
    example = "\n".join(f"{n}-{word}" for n, word in zip(written, ("hujayra", "12")))
    lines.append(f"📝 {ranges(written)}, har biri yangi qatorda:\n<code>{example}</code>")
    if not short:
        lines.append("\n🔄 O'zgartirish: o'sha savolni qayta yuboring")
    return "✍️ <b>Javobni shunday yozing:</b>\n" + "\n".join(lines)


def questions(key):
    choice, written = split_types(key)
    return f"{len(key)}" + (f" (🔤 {len(choice)} variantli, 📝 {len(written)} yoziladigan)" if written else "")


def shorten(items, sep, limit):
    """Telegram xabari 4096 belgidan oshmasligi uchun. HTML uchun xavfsiz matn qaytaradi."""
    shown, size = [], 0
    for item in items:
        size += len(item) + len(sep)
        if size > limit:
            return escape(sep.join(shown), quote=False) + f"{sep}… yana {len(items) - len(shown)} ta"
        shown.append(item)
    return escape(sep.join(shown), quote=False)


def show_answers(answers, key, limit=1200, sep=", "):
    """Variantlilar bir qatorda, yoziladiganlar har biri yangi qatorda."""
    letters = [f"{n}-{a}" for n, a in sorted(answers.items()) if is_choice(key[n])]
    written = [f"{n}-{a}" for n, a in sorted(answers.items()) if not is_choice(key[n])]
    return "\n".join(filter(None, [sep.join(map(escape, letters)), shorten(written, "\n", limit)]))

BLOCKED = "🚫 Ustoz siz uchun botni yopgan. Savol bo'lsa, ustozingizga murojaat qiling."
WAITING = "🕓 So'rovingiz ustozga yuborilgan. Tasdiqlagach, bot sizga xabar beradi."

log = logging.getLogger("bot")


class Register(StatesGroup):
    name = State()
    confirm = State()


class NewTest(StatesGroup):
    title = State()
    pdf = State()
    key = State()
    check = State()
    date = State()
    window = State()
    minutes = State()
    confirm = State()


class EditTest(StatesGroup):
    date = State()
    window = State()
    minutes = State()


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row] for row in rows
    ])


def clock(ts):
    return datetime.fromtimestamp(ts, TASHKENT).strftime("%H:%M:%S")


def parse_window(text):
    """'19:00-21:00' -> (boshi, oxiri), yarim tundan boshlab daqiqada. Tushunarsiz bo'lsa None."""
    time_re = r"([0-9]{1,2})(?:[:.]([0-9]{2}))?"
    m = re.fullmatch(rf"(?:soat\s+)?{time_re}\s*(?:[-–—]|dan\b|\s)\s*{time_re}\s*(?:gacha)?", (text or "").strip().lower())
    if not m:
        return None
    h1, m1, h2, m2 = (int(x or 0) for x in m.groups())
    if (h2, m2) == (24, 0):
        h2 = 0
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59 or (h1, m1) == (h2, m2):
        return None
    return h1 * 60 + m1, h2 * 60 + m2


def window_minutes(start, end):
    return (end - start) % DAY_MINUTES  # yarim tundan o'tsa ham to'g'ri


def local_date(ts):
    return datetime.fromtimestamp(ts, TASHKENT).date()


def parse_date(text, today):
    """'25.01', '25.01.2027', 'ertaga' -> date. Tushunarsiz yoki mavjud bo'lmagan kun bo'lsa None."""
    text = (text or "").strip().lower()
    if text in ("bugun", "ertaga"):
        return today + timedelta(days=1 if text == "ertaga" else 0)
    m = re.fullmatch(r"([0-9]{1,2})[./]([0-9]{1,2})(?:[./]([0-9]{4}|[0-9]{2}))?\.?", text)
    if not m:
        return None
    year = m[3] and int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    found = []
    for y in [today.year, today.year + 1] if year is None else [year]:
        try:
            found.append(date(y, int(m[2]), int(m[1])))
        except ValueError:  # 31.02 kabi
            pass
    # Yilsiz "10.01" dekabrda kelasi yanvar, 11-yanvarda esa o'tib ketgan kun
    near = [d for d in found if d >= today and (d.year == today.year or (d - today).days <= 180)]
    return (near or found or [None])[0]


def day_window(when, start, end):
    """Tanlangan kundagi oraliq (opens, closes). Yarim tundan o'tsa, ertasi kuni yopiladi."""
    opens = datetime(when.year, when.month, when.day, tzinfo=TASHKENT).timestamp() + start * 60
    return opens, opens + window_minutes(start, end) * 60


def full_date(when):
    return f"{when:%d.%m.%Y}, {WEEKDAYS[when.weekday()]}"


def hour(ts):
    return datetime.fromtimestamp(ts, TASHKENT).strftime("%H:%M")


def day(ts, now):
    when, today = local_date(ts), local_date(now)
    return {0: "bugun", 1: "ertaga"}.get((when - today).days) or when.strftime(
        "%d.%m" if when.year == today.year else "%d.%m.%Y")


def window_text(opens, closes, now):
    return f"{day(opens, now)} {hour(opens)} – {hour(closes)}"


def phase(test, now):
    """waiting (hali ochilmagan) | open | closed"""
    if test["status"] != "open" or (test["closes"] is not None and test["closes"] <= now):
        return "closed"
    return "waiting" if test["opens"] is not None and test["opens"] > now else "open"


PHASE_ICON = {"waiting": "🕓", "open": "🟢", "closed": "🔴"}


def deadline_for(test, now):
    end = now + test["minutes"] * 60
    return end if test["closes"] is None else min(end, test["closes"])


def duration(seconds):
    minutes, sec = divmod(max(0, int(seconds)), 60)
    return f"{minutes} daq {sec} son"


def percent(score, total):
    return round(100 * score / total)


def grade(attempt):
    """To'g'ri javoblar soni."""
    key, given = load(attempt["key"]), load(attempt["answers"])
    return sum(is_correct(answer, given.get(n)) for n, answer in key.items())


def summary(attempt):
    """O'quvchining o'z natijasi. Faqat test yopilgach yuboriladi, aks holda javobni tanlab topish mumkin."""
    key, answers = load(attempt["key"]), load(attempt["answers"])
    total, given, score = len(key), len(answers), grade(attempt)
    # To'g'ri javob aytilmaydi: boshqalar hali shu testni ishlayotgan bo'lishi mumkin
    wrong = {n: a for n, a in answers.items() if not is_correct(key[n], a)}
    empty = [str(n) for n in sorted(key) if n not in answers]
    details = ""
    if wrong:
        details += "\n\n❌ <b>Xato javoblar</b> (savol raqami va siz bergan javob):\n" + show_answers(wrong, key)
    if empty:
        details += "\n\n➖ <b>Javobsiz savollar:</b>\n" + ", ".join(empty)
    return (
        f"📊 <b>{escape(attempt['title'])}</b>\n"
        f"✅ To'g'ri: <b>{score}</b>\n❌ Noto'g'ri: <b>{given - score}</b>\n"
        f"➖ Javobsiz: <b>{total - given}</b>\n\nJami savollar: {total}{details}"
    )


async def ack(call: CallbackQuery, text=None, show_alert=False):
    """Eskirgan tugma yoki tarmoq xatosi asosiy ishni to'xtatib qo'ymasligi kerak."""
    try:
        await call.answer(text, show_alert=show_alert)
    except TelegramAPIError as e:
        log.warning("Tugmaga javob berilmadi: %s", e)


async def notify(bot: Bot, user_id, text, reply_markup=None):
    """True: xabar yetkazildi."""
    for _ in range(3):
        try:
            await bot.send_message(user_id, text, reply_markup=reply_markup)
            return True
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except TelegramNetworkError as e:
            log.warning("Tarmoq xatosi (%s): %s", user_id, e)
            await asyncio.sleep(2)
        except TelegramAPIError as e:
            log.warning("Xabar yuborilmadi (%s): %s", user_id, e)
            return False
    return False


async def expire(bot: Bot, db: DB, attempt):
    """Vaqti tugagan urinishni yopadi va o'quvchini xabardor qiladi."""
    if not db.finish(attempt["id"], "expired", attempt["deadline"], grade(attempt)):
        return
    await send_closed(bot, attempt, "⏰ <b>Vaqt tugadi!</b>")


async def send_closed(bot: Bot, attempt, reason):
    text = f"{reason} Test javoblari endi qabul qilinmaydi.\n\n"
    if load(attempt["answers"]):
        text += "Vaqtida yuborgan javoblaringiz tekshirildi.\n\n" + summary(attempt)
    else:
        text += "Siz javob yubormadingiz."
    await notify(bot, attempt["user_id"], text)


async def stop_test(bot: Bot, db: DB, admin_id, test):
    """Testni muddatidan oldin yopadi va ishlayotganlarning javoblarini tekshiradi."""
    # Avval hammasi kutishlarsiz yopiladi, xabarlar keyin: orada yangi javob kirib qolmaydi
    db.set_status(test["id"], "closed")
    now = time.time()
    stopped = [a for a in db.active_in(test["id"])
               if db.finish(a["id"], "expired", min(now, a["deadline"]), grade(a))]
    await notify(bot, admin_id, f"⏹ «{escape(test['title'])}» yakunlandi va yopildi.\n"
                                f"Ishlayotgan {len(stopped)} kishining javoblari tekshirildi.")
    for attempt in stopped:
        await send_closed(bot, attempt, "⏹ <b>Admin testni yakunladi.</b>")
        await asyncio.sleep(0.05)
    await send_results(bot, admin_id, db, test)


TASKS = set()  # havola saqlanmasa, asyncio vazifani yarim yo'lda o'chirib yuborishi mumkin


def background(coro):
    """Ommaviy xabarlar alohida ketadi: ular ketguncha boshqalarning taymeri kutib qolmaydi."""
    task = asyncio.create_task(coro)
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)


async def broadcast(bot: Bot, messages):
    for user_id, text, buttons in messages:
        await notify(bot, user_id, text, buttons)
        await asyncio.sleep(0.05)


async def send_news(bot: Bot, db: DB, admin_ids):
    """Yangilik xabari. Navbat bazada turadi: bot qayta ishga tushsa, qolganidan davom etadi."""
    await asyncio.sleep(NEWS_DELAY)
    db.queue_news(NEWS_ID)
    sent = failed = 0
    for user_id in db.news_queue():
        if user_id in admin_ids or db.is_blocked(user_id):
            db.drop_news(user_id)
            continue
        # Menyu ham yangilanadi: eski foydalanuvchilarda «Yordam» tugmasi shu xabar bilan paydo bo'ladi
        if await notify(bot, user_id, NEWS, MENU if db.user(user_id) else HELP_MENU):
            sent += 1
        else:
            failed += 1
        db.drop_news(user_id)  # yuborilgandan keyin: yarim yo'lda o'chib qolsa, hech kim xabarsiz qolmaydi
        await asyncio.sleep(0.05)
    if sent or failed:
        log.info("Yangilik xabari: %s yetkazildi, %s yetkazilmadi", sent, failed)
        for admin_id in admin_ids:
            await notify(bot, admin_id, f"📣 Yangilanish haqidagi xabar yuborildi.\n✅ Yetkazildi: {sent}"
                         + (f"\n❌ Yetkazilmadi: {failed} (botni o'chirgan yoki tarmoq xatosi)" if failed else ""))


async def report_closed(bot: Bot, db: DB, admin_ids, test):
    for admin_id in admin_ids:
        await notify(bot, admin_id, f"⏰ «{escape(test['title'])}» vaqti tugadi va yopildi.")
        try:
            await send_results(bot, admin_id, db, test)
        except Exception:
            log.exception("Natijalar adminga yuborilmadi (%s)", admin_id)


async def tick(bot: Bot, db: DB, admin_ids):
    """Vaqti kelgan ishlar. Belgi xabardan oldin yoziladi: qayta ishga tushganda xabar takrorlanmaydi."""
    for attempt in db.overdue(time.time()):
        await expire(bot, db, attempt)
        await asyncio.sleep(0.05)
    now = time.time()
    warnings = []
    for a in db.to_warn(now, WARN_BEFORE):
        db.set_warned(a["id"])
        warnings.append((a["user_id"], f"⏳ «{escape(a['title'])}» tugashiga "
                                       f"<b>{math.ceil((a['deadline'] - now) / 60)} daqiqa</b> qoldi. "
                                       "Javoblaringizni yuborib ulguring!", None))
    if warnings:
        background(broadcast(bot, warnings))
    for test in db.to_announce(now):
        db.set_announced(test["id"])
        text = (f"🔔 <b>Test boshlandi: {escape(test['title'])}</b>\n"
                f"Soat {hour(test['closes'])} gacha ochiq. Sizga {test['minutes']} daqiqa beriladi.")
        buttons = keyboard([("📝 Testni ko'rish", f"test:{test['id']}")])
        background(broadcast(bot, [(u, text, buttons) for u in db.audience(test["id"]) if u not in admin_ids]))
    for test in db.to_close(now):
        db.set_status(test["id"], "closed")
        background(report_closed(bot, db, admin_ids, test))


async def watch_deadlines(bot: Bot, db: DB, admin_ids):
    # Muddat bazada turadi, shuning uchun bot qayta ishga tushsa ham taymer yo'qolmaydi
    while True:
        try:
            await tick(bot, db, admin_ids)
        except Exception:
            log.exception("Taymer xatosi")
        await asyncio.sleep(1)


# ---------------------------------------------------------------- admin
admin_menu = Router()  # pastki tugmalar: har qanday bosqichda ishlashi uchun admin'dan oldin turadi
admin = Router()


async def leave_step(event, state: FSMContext):
    """Menyu tugmasi (xabar yoki eski inline tugma) yarim qolgan amalni bekor qiladi."""
    await state.clear()
    if isinstance(event, CallbackQuery):
        await ack(event)


@admin.message(CommandStart())
async def admin_start(message: Message, state: FSMContext):
    await admin_panel(message, state)


@admin.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "⚙️ <b>Admin panel</b>\nKerakli bo'limni pastdagi tugmalardan tanlang 👇\n"
        "Boshlangan amalni bekor qilish: /cancel",
        reply_markup=ADMIN_MENU,
    )


@admin.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Bekor qilindi.", reply_markup=ADMIN_MENU)


@admin_menu.message(F.text == BTN_NEW)
@admin_menu.callback_query(F.data == "adm:new")
async def new_test(event: Message | CallbackQuery, state: FSMContext, bot: Bot):
    await leave_step(event, state)
    await state.set_state(NewTest.title)
    await bot.send_message(event.from_user.id, "1/6. Test nomini yozing:")


@admin.message(NewTest.title, F.text)
async def new_title(message: Message, state: FSMContext):
    title = message.text.strip()
    if title.startswith("/") or title == BTN_TESTS or len(title) > 60:
        return await message.answer("Test nomini yozing: 60 belgidan oshmasin va / bilan boshlanmasin.")
    await state.update_data(title=title)
    await state.set_state(NewTest.pdf)
    await message.answer("2/6. Savollar yozilgan <b>PDF</b> faylni yuboring:")


def is_pdf(message: Message):
    doc = message.document
    return bool(doc) and (
        doc.mime_type == "application/pdf" or (doc.file_name or "").lower().endswith(".pdf")
    )


async def is_key_file(bot: Bot, document):
    if (document.file_size or 0) > MAX_KEY_SIZE:
        return False
    try:
        data = await bot.download(document)
        return looks_like_key(await asyncio.to_thread(pdf_text, data.read()))
    except Exception:  # o'qilmasa yoki javoblar topilmasa, bu oddiy savollar fayli
        return False


@admin.message(NewTest.pdf, is_pdf)
async def new_pdf(message: Message, state: FSMContext, bot: Bot):
    if await is_key_file(bot, message.document):
        return await message.answer(
            "⚠️ Bu <b>javoblar kaliti</b> ekan! Uni yuborsangiz, o'quvchilar javoblarni ko'radi.\n"
            "Hozir <b>savollar</b> PDF faylini yuboring:"
        )
    await state.update_data(file_id=message.document.file_id)
    await state.set_state(NewTest.key)
    await message.answer(
        f"3/6. <b>Javoblar kaliti</b>ni yuboring: fayl (PDF, Word) yoki qo'lda yozib.\nMasalan:\n{KEY_FORMAT}"
    )


KEY_FORMAT = (
    "<code>1-A 2-B 3-C\n36-mitoxondriya\n37-yadro / nukleus</code>\n"
    "(«/» — ikkalasi ham to'g'ri)"
)


def is_key_document(message: Message):
    name = (message.document.file_name or "").lower() if message.document else ""
    return is_pdf(message) or name.endswith((".docx", ".txt"))


def file_text(name, data):
    """Matn va u qo'lda yozilganidek o'qilsinmi (Word ro'yxatidagi raqamlar matnga tushmaydi)."""
    if name.endswith(".docx"):
        return docx_text(data), True
    if name.endswith(".txt"):
        return data.decode("utf-8-sig", "replace"), True
    return pdf_text(data), False


@admin.message(StateFilter(NewTest.key, NewTest.check, NewTest.date, NewTest.window), is_key_document)
async def new_key_file(message: Message, state: FSMContext, bot: Bot):
    if (message.document.file_size or 0) > MAX_KEY_SIZE:
        return await message.answer("Fayl 20 MB dan katta. Kichikroq fayl yuboring.")
    data = await bot.download(message.document)
    try:
        text, typed = await asyncio.to_thread(file_text, (message.document.file_name or "").lower(), data.read())
    except Exception:
        log.exception("Kalit fayli o'qilmadi")
        return await message.answer("❗️ Fayl o'qilmadi. Boshqa fayl yuboring yoki kalitni shu yerga yozing.")
    if not text.strip():
        return await message.answer(
            f"❗️ Fayl ichida matn yo'q (rasm yoki skaner). Kalitni shu yerga yozing:\n\n{KEY_FORMAT}"
        )
    await accept_key(message, state, text, typed)


@admin.message(NewTest.key, F.text)
async def new_key_text(message: Message, state: FSMContext):
    await accept_key(message, state, message.text, typed=True)


async def accept_key(message: Message, state: FSMContext, text: str, typed: bool):
    skipped = []
    try:
        key, skipped = read_key(text, typed)
    except Incomplete as e:
        if len(e.missing) > len(e.key):
            return await wrong_key(message, e)
        key = e.key
    except AnswerError as e:
        return await wrong_key(message, e)
    await show_key(message, state, key, skipped)


async def wrong_key(message: Message, error):
    await message.answer(f"❗️ {escape(str(error), quote=False)[:600]}\n\n"
                         f"Kalitni qayta yuboring (fayl yoki matn), masalan:\n{KEY_FORMAT}")


def missing_in(key):
    return [n for n in range(1, max(key) + 1) if n not in key]


async def show_key(message: Message, state: FSMContext, key, skipped=()):
    """Hammasi tushunarli bo'lsa darhol vaqt so'raladi, shubhali joyi bo'lsagina tasdiq kerak."""
    await state.update_data(key=key)
    await state.set_state(NewTest.check)
    text = f"🔑 {len(key)} ta javob o'qildi{questions(key)[len(str(len(key))):]}:\n" \
           f"<code>{show_answers(key, key, 1400, '  ')}</code>\n\n"
    if skipped:
        text += f"⚠️ <b>Bu qatorlar hisobga olinmadi:</b>\n{shorten([s[:60] for s in skipped], chr(10), 300)}\n\n"
    if any("," in key[n] for n in split_types(key)[1]):
        text += ("ℹ️ Vergulli javobni o'quvchi to'liq yozishi kerak. Istalgan bittasi to'g'ri bo'lsa, "
                 "«/» bilan ajrating: <code>yadro / nukleus</code>\n\n")
    odd = [f"{n}-{a}" for n, a in key.items() if re.match(r"[A-Ea-e]\s", a) and not is_choice(a)]
    if odd:
        text += f"❓ <b>Shular yoziladigan javobmi?</b>\n{shorten(odd, chr(10), 300)}\n\n"
    missing = missing_in(key)
    if missing:
        return await message.answer(f"{text}❗️ <b>Javobi yo'q savollar: {ranges(missing)}</b>\n"
                                    f"Faqat shularni yuboring, masalan: <code>{missing[0]}-B</code>",
                                    reply_markup=keyboard([("🔄 Boshqa kalit", "adm:keyre")]))
    fix = "✏️ Xatosi bo'lsa, to'g'risini yuboring, masalan: <code>5-B</code>"
    if not odd and not any(re.search(r"\d", line) for line in skipped):
        return await ask_date(message.bot, message.from_user.id, state, f"{text}{fix}\n\n")
    await message.answer(f"{text}{fix}",
                         reply_markup=keyboard([("✅ Kalit to'g'ri", "adm:keyok"), ("🔄 Boshqa kalit", "adm:keyre")]))


@admin.message(NewTest.check, F.text)
async def fix_key(message: Message, state: FSMContext):
    key = (await state.get_data())["key"]
    if parse_window(message.text) and re.search(r"[:.]\d\d", message.text):
        return await message.answer("Avval yuqoridagi «✅ Kalit to'g'ri» tugmasini bosing, keyin sana va vaqt so'raladi.")
    try:
        fixed = read_fix(message.text)
    except AnswerError as e:
        return await message.answer(f"❗️ {escape(str(e), quote=False)[:600]}")
    merged = dict(sorted((key | fixed).items()))
    if len(missing_in(merged)) > len(missing_in(key)):
        return await message.answer(f"❗️ Kalitda {max(key)} ta savol bor, siz {max(fixed)}-savolni yozdingiz.")
    await show_key(message, state, merged)


@admin.callback_query(F.data.in_({"adm:keyok", "adm:keyre"}), NewTest.check)
async def check_key(call: CallbackQuery, state: FSMContext, bot: Bot):
    if call.data == "adm:keyre":
        await ack(call)
        await state.set_state(NewTest.key)
        return await bot.send_message(call.from_user.id, f"Kalitni yuboring (fayl yoki matn), masalan:\n{KEY_FORMAT}")
    missing = missing_in((await state.get_data())["key"])
    if missing:
        return await ack(call, f"Javobi yo'q savollar: {ranges(missing)[:150]}", show_alert=True)
    await ack(call)
    await ask_date(bot, call.from_user.id, state)


def day_buttons(now):
    """Yaqin 7 kun. Tugmada to'liq sana turadi: ertasiga bosilsa ham kun siljib ketmaydi."""
    days = [local_date(now) + timedelta(days=i) for i in range(7)]
    names = ["Bugun", "Ertaga"] + [WEEKDAYS[d.weekday()].capitalize() for d in days[2:]]
    buttons = [(f"{name} {d:%d.%m}", f"adm:day:{d:%d.%m.%Y}") for name, d in zip(names, days)]
    return keyboard(*[buttons[i:i + 2] for i in range(0, len(buttons), 2)])


async def ask_date(bot: Bot, chat, state: FSMContext, text=""):
    """Test kunini so'raydi. Avval kiritilganlar (nom, PDF, kalit) saqlanib turadi."""
    is_new = await state.get_state() in NewTest
    await state.set_state(NewTest.date if is_new else EditTest.date)
    await bot.send_message(
        chat, f"{text}{'4/6. ' if is_new else ''}Test qaysi kuni bo'lsin?\n"
              "Kunni tanlang yoki sanani yozing, masalan: <code>25.01</code>",
        reply_markup=day_buttons(time.time()))


async def set_date(bot: Bot, chat, state: FSMContext, when):
    today = local_date(time.time())
    problem = ("Sana tushunarsiz yoki bunday kun yo'q." if when is None
               else f"{full_date(when)}: bu kun o'tib ketgan." if when < today
               else f"{full_date(when)}: bir yildan uzoq kunga qo'yib bo'lmaydi." if (when - today).days > MAX_DAYS_AHEAD
               else None)
    if problem:
        return await ask_date(bot, chat, state, f"❗️ {problem}\n\n")
    is_new = await state.get_state() in NewTest
    await state.update_data(date=when)
    await state.set_state(NewTest.window if is_new else EditTest.window)
    await bot.send_message(chat, f"📅 <b>{full_date(when)}</b>\n\n{'5/6. ' if is_new else ''}{ASK_WINDOW}")


# Soat so'ralgan paytda ham ishlaydi: boshqa kun tugmasini bosib, fikrni o'zgartirish mumkin
@admin.callback_query(F.data.regexp(r"^adm:day:[0-9.]{10}$"),
                      StateFilter(NewTest.date, NewTest.window, EditTest.date, EditTest.window))
async def pick_date(call: CallbackQuery, state: FSMContext, bot: Bot):
    await ack(call)
    await set_date(bot, call.from_user.id, state, parse_date(call.data.split(":")[2], local_date(time.time())))


@admin.message(StateFilter(NewTest.date, EditTest.date))
async def type_date(message: Message, state: FSMContext, bot: Bot):
    when = parse_date(message.text, local_date(time.time()))
    if when is None and await is_key_fix(message, state):
        return await fix_key(message, state)
    await set_date(bot, message.from_user.id, state, when)


async def too_late(bot: Bot, chat, state: FSMContext, closes):
    """Admin javob berguncha oraliq tugab qolgan bo'lsa, test boshqa kunga jim surilmaydi: kun qayta so'raladi."""
    if closes > time.time():
        return False
    await ask_date(bot, chat, state, "❗️ Siz tanlagan vaqt o'tib ketdi.\n\n")
    return True


ASK_WINDOW = ("Test soat nechadan nechagacha ochiq bo'lsin? (Toshkent vaqti)\n"
              "Masalan: <code>19:00-21:00</code>")


async def is_key_fix(message: Message, state: FSMContext):
    """Yangi testda sana yoki vaqt so'ralganda yozilgan '5-B' kalit tuzatishi; '19 dan', '25-yanvar' esa xato yozilgan vaqt."""
    text = message.text
    if await state.get_state() not in NewTest or not text or re.search(
            r"soat|gacha|\bdan\b|\d[:./]\d\d|yanvar|fevral|mart|aprel|\bmay\b|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr|-\s*0\d",
            text, re.I):
        return False
    key = (await state.get_data())["key"]
    m = re.match(r"\s*(\d{1,3})\s*[-–—.):=]\s*\S", text)
    return bool(re.match(r"\s*\d{1,3}\W*[^\W\d]", text) or m and not is_choice(key.get(int(m[1]), "A")))


@admin.message(StateFilter(NewTest.window, EditTest.window))
async def set_window(message: Message, state: FSMContext):
    window = parse_window(message.text)
    if not window and await is_key_fix(message, state):
        return await fix_key(message, state)
    if not window:
        return await message.answer("❗️ Vaqt tushunarsiz. Boshlanish va tugash soatini shunday yozing: "
                                    "<code>19:00-21:00</code>\nBekor qilish: /cancel")
    when, now = (await state.get_data())["date"], time.time()
    opens, closes = day_window(when, *window)
    if closes <= now:
        return await message.answer(
            f"❗️ {window_text(opens, closes, now).capitalize()}: bu vaqt o'tib ketgan.\n"
            "Boshqa soat yozing yoki boshqa kunni tanlang:", reply_markup=day_buttons(now))
    await state.update_data(opens=opens, closes=closes)
    is_new = await state.get_state() in NewTest
    await state.set_state(NewTest.minutes if is_new else EditTest.minutes)
    limit = window_minutes(*window)
    await message.answer(
        f"{'6/6. ' if is_new else ''}Har bir o'quvchiga necha <b>daqiqa</b> beriladi? 1 dan {limit} gacha son yozing.\n"
        f"Butun oraliq uchun: <code>{limit}</code>"
    )


async def read_minutes(message: Message, data):
    limit = int(data["closes"] - data["opens"]) // 60
    text = (message.text or "").strip()
    if re.fullmatch(r"[0-9]{1,4}", text) and 1 <= int(text) <= limit:
        return int(text)
    await message.answer(f"1 dan {limit} gacha butun son kiriting:")


@admin.message(NewTest.minutes)
async def new_minutes(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    minutes = await read_minutes(message, data)
    if minutes is None or await too_late(bot, message.from_user.id, state, data["closes"]):
        return
    await state.update_data(minutes=minutes)
    await state.set_state(NewTest.confirm)
    opens, closes = data["opens"], data["closes"]
    await message.answer(
        f"<b>{escape(data['title'])}</b>\nSavollar: {questions(data['key'])}\n"
        f"📅 <b>{full_date(local_date(opens))}, {hour(opens)} – {hour(closes)}</b>"
        f"{' (darhol ochiladi)' if opens <= time.time() else ''}\n"
        f"Har bir o'quvchiga: {minutes} daqiqa\n\n"
        "Kalit to'g'riligini tekshiring. E'lon qilinsinmi?",
        reply_markup=keyboard([("✅ E'lon qilish", "adm:save"), ("❌ Bekor", "adm:drop")]),
    )


@admin.callback_query(F.data == "adm:save", NewTest.confirm)
async def save_test(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    data = await state.get_data()
    opens, closes = data["opens"], data["closes"]
    if await too_late(bot, call.from_user.id, state, closes):
        return await ack(call)
    await state.clear()
    db.add_test(data["title"], data["file_id"], data["key"], data["minutes"], opens, closes)
    await ack(call)
    await bot.send_message(call.from_user.id, f"✅ Test e'lon qilindi. Ochiq: {window_text(opens, closes, time.time())}\n"
                                              "O'zi ochiladi va yopiladi. Panel: /admin")


@admin.callback_query(F.data == "adm:drop")
async def drop_test(call: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await ack(call)
    await bot.send_message(call.from_user.id, "Bekor qilindi. Panel: /admin")


@admin.message(StateFilter(NewTest.key, NewTest.check))
async def need_key(message: Message):
    await message.answer("❗️ Rasmdan o'qib bo'lmaydi. Kalitni PDF yoki Word (.docx) fayl qilib yuboring yoki shu yerga yozing:\n"
                         f"{KEY_FORMAT}\nBekor qilish: /cancel")


@admin.message(NewTest.pdf)
async def need_file(message: Message):
    await message.answer("Iltimos, PDF fayl yuboring. Bekor qilish: /cancel")


@admin.message(NewTest.title)
async def need_title(message: Message):
    await message.answer("Test nomini matn qilib yozing. Bekor qilish: /cancel")


@admin.message(NewTest.confirm)
async def need_confirm(message: Message):
    await message.answer("Yuqoridagi «✅ E'lon qilish» yoki «❌ Bekor» tugmasini bosing. Bekor qilish: /cancel")


@admin_menu.message(F.text == BTN_RESULTS)
@admin_menu.callback_query(F.data == "adm:tests")
async def admin_tests(event: Message | CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    await leave_step(event, state)
    tests = db.tests()[:90]
    if not tests:
        return await bot.send_message(event.from_user.id, "Hali test yo'q.")
    now = time.time()
    await bot.send_message(event.from_user.id, "Qaysi testning natijalari kerak?", reply_markup=keyboard(*[
        [(f"{PHASE_ICON[phase(t, now)]} {t['title']}"
          + (f" · {day(t['opens'], now)} {hour(t['opens'])}" if phase(t, now) == "waiting" else ""), f"adm:t:{t['id']}")]
        for t in tests
    ]))


@admin_menu.message(F.text == BTN_DELETE)
async def delete_menu(message: Message, state: FSMContext, db: DB, bot: Bot):
    await leave_step(message, state)
    await send_delete_list(bot, message.from_user.id, db)


async def send_delete_list(bot: Bot, chat, db: DB):
    tests = db.tests()
    if not tests:
        return await bot.send_message(chat, "O'chiradigan test yo'q.")
    await bot.send_message(
        chat, f"Qaysi testni o'chirasiz? Jami: {len(tests)} ta",
        reply_markup=keyboard(*[[(f"🗑 {t['title']}", f"adm:del:{t['id']}")] for t in tests[:90]]),
    )


@admin_menu.message(F.text == BTN_USERS)
@admin_menu.callback_query(F.data == "adm:users")
async def admin_users(event: Message | CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    await leave_step(event, state)
    users, waiting = db.users(), db.all_pending()
    if waiting:
        await bot.send_message(
            event.from_user.id, f"🕓 Tasdiqlashingizni kutayotganlar: {len(waiting)}",
            reply_markup=keyboard(*[[(f"🕓 {p['name']}", f"adm:p:{p['user_id']}")] for p in waiting[:90]]),
        )
    if not users:
        return await bot.send_message(event.from_user.id, "Hali hech kim ro'yxatdan o'tmagan.")
    await bot.send_document(
        event.from_user.id,
        csv_file("oquvchilar.csv", ["Ism familiya", "Telegram ID", "Holat"],
                 [(u["name"], u["id"], "bloklangan" if u["blocked"] else "faol") for u in users]),
        caption=f"👥 Ro'yxatdan o'tganlar: {len(users)}\n🚫 Bloklangan: {sum(u['blocked'] for u in users)}",
        reply_markup=keyboard([("🚫 Bloklash / blokdan chiqarish", "adm:ul:0")]),
    )


def telegram_name(who):
    return who.full_name + (f" (@{who.username})" if who.username else "")


def same_person(a, b):
    """Harf xatosi yoki ism-familiya o'rni almashgani ham o'xshash hisoblanadi."""
    a, b = (" ".join(sorted(name.casefold().split())) for name in (a, b))
    return SequenceMatcher(None, a, b).ratio() >= 0.85


def request_card(db: DB, request):
    """Yangi o'quvchi so'rovi: matn va tugmalar."""
    text = (f"🆕 <b>Yangi o'quvchi</b>\nIsmi: <b>{escape(request['name'])}</b>\n"
            f"Telegram: {escape(request['telegram'])}\n\nQabul qilinsinmi?")
    similar = [u for u in db.users() if same_person(u["name"], request["name"])]
    if similar:
        text += "\n\n⚠️ Shunga o'xshash ism ro'yxatda bor:\n" + "\n".join(
            f"{'🚫 bloklangan' if u['blocked'] else '🟢 faol'}: {escape(u['name'])}"
            for u in sorted(similar, key=lambda u: -u["blocked"])[:5])
    i = request["user_id"]
    return text, keyboard([("✅ Qabul qilish", f"adm:pok:{i}"), ("❌ Rad etish", f"adm:pno:{i}")])


@admin.callback_query(F.data.regexp(r"^adm:(p|pok|pno):\d{1,15}$"))
async def request_action(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    _, action, raw_id = call.data.split(":")
    chat, request = call.from_user.id, db.pending(int(raw_id))
    if not request:
        return await bot.send_message(chat, "Bu so'rov allaqachon ko'rib chiqilgan.")
    user_id, name = request["user_id"], escape(request["name"])
    if action == "p":
        text, buttons = request_card(db, request)
        await bot.send_message(chat, text, reply_markup=buttons)
    elif action == "pok":
        db.save_user(user_id, request["name"])
        db.drop_pending(user_id)
        await bot.send_message(chat, f"✅ <b>{name}</b> qabul qilindi.")
        await notify(bot, user_id, f"✅ Ustoz sizni qabul qildi, {name}!\n"
                                   f"Boshlash uchun «{BTN_TESTS}» ni bosing.", MENU)
    else:
        db.drop_pending(user_id)
        await bot.send_message(chat, f"❌ <b>{name}</b> rad etildi.")
        await notify(bot, user_id, "❌ Ustoz so'rovingizni rad etdi.\n"
                                   "Ismingizni xato yozgan bo'lsangiz, /start orqali qayta yuboring.")


@admin.callback_query(F.data.regexp(r"^adm:ul:\d{1,6}$"))
async def users_page(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    users = db.users()
    if not users:
        return await bot.send_message(call.from_user.id, "Hali hech kim ro'yxatdan o'tmagan.")
    pages = (len(users) - 1) // USERS_PAGE + 1
    page = min(int(call.data.split(":")[2]), pages - 1)
    same = Counter(u["name"] for u in users)  # ismdoshlar ID oxiri bilan ajratiladi
    rows = [[(f"{'🚫' if u['blocked'] else '🟢'} {u['name']}"
              + (f" · ID …{str(u['id'])[-4:]}" if same[u["name"]] > 1 else ""), f"adm:u:{u['id']}")]
            for u in users[page * USERS_PAGE:(page + 1) * USERS_PAGE]]
    nav = [("⬅️ Oldingi", f"adm:ul:{page - 1}")] if page else []
    if page + 1 < pages:
        nav.append(("Keyingi ➡️", f"adm:ul:{page + 1}"))
    if nav:
        rows.append(nav)
    await bot.send_message(
        call.from_user.id,
        f"O'quvchini tanlang ({page + 1}/{pages}-sahifa).\n🟢 faol, 🚫 bloklangan",
        reply_markup=keyboard(*rows),
    )


@admin.callback_query(F.data.regexp(r"^adm:(u|ublock|uopen):\d{1,15}$"))
async def user_action(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    _, action, raw_id = call.data.split(":")
    chat, user = call.from_user.id, db.user(int(raw_id))
    if not user:
        return await bot.send_message(chat, "O'quvchi topilmadi.")
    user_id, name = user["id"], escape(user["name"])
    back = ("👥 Ro'yxatga qaytish", "adm:ul:0")

    if action == "u":
        try:
            telegram = escape(telegram_name(await bot.get_chat(user_id)))
        except TelegramAPIError as e:
            log.warning("Telegram ismi olinmadi (%s): %s", user_id, e)
            telegram = "noma'lum"
        about = f"Telegram: {telegram}\nID: <code>{user_id}</code>\n\n"
        if db.is_blocked(user_id):
            text = f"🚫 <b>{name}</b> bloklangan\n{about}Blokdan chiqarilsinmi?"
            button = ("🟢 Ha, blokdan chiqarish", f"adm:uopen:{user_id}")
        else:
            text = (f"🟢 <b>{name}</b>\n{about}Bloklansinmi? U botdan foydalana olmaydi. Natijalari saqlanib qoladi, "
                    "keyin blokdan chiqarish mumkin.")
            if db.active(user_id):
                text += "\n⚠️ U hozir test ishlayapti! Testi to'xtatilib, yuborgan javoblari tekshiriladi."
            button = ("🚫 Ha, bloklash", f"adm:ublock:{user_id}")
        await bot.send_message(chat, text, reply_markup=keyboard([button], [back]))
    elif action == "ublock":
        changed = db.block(user_id)
        attempt, now = db.active(user_id), time.time()
        if attempt:
            db.finish(attempt["id"], "expired", min(now, attempt["deadline"]), grade(attempt))
        await bot.send_message(chat, f"🚫 <b>{name}</b> bloklandi.", reply_markup=keyboard([back]))
        if attempt:
            await send_closed(bot, attempt, "⏹ <b>Ustoz testingizni to'xtatdi.</b>")
        if changed:
            await notify(bot, user_id, BLOCKED)
    else:
        changed = db.unblock(user_id)
        await bot.send_message(chat, f"🟢 <b>{name}</b> blokdan chiqarildi.", reply_markup=keyboard([back]))
        if changed:
            await notify(bot, user_id, "🟢 Ustoz sizga botni qayta ochdi. Boshlash: /start")


@admin_menu.message(F.text == BTN_RATING)
async def rating_menu(message: Message, state: FSMContext, db: DB, bot: Bot):
    await leave_step(message, state)
    tests = db.tests()[:90]
    if not tests:
        return await bot.send_message(message.from_user.id, "Hali test yo'q.")
    await bot.send_message(message.from_user.id, "Qaysi testning reytingi kerak?", reply_markup=keyboard(
        *[[(f"🏆 {t['title']}", f"adm:rt:{t['id']}")] for t in tests],
        [("📚 Barcha testlar bo'yicha", "adm:rating")],
    ))


@admin.callback_query(F.data.regexp(r"^adm:rt:\d{1,15}$"))
async def test_rating(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    chat, test = call.from_user.id, db.test(int(call.data.split(":")[2]))
    if not test:
        return await bot.send_message(chat, "Test topilmadi.")
    title = escape(test["title"])
    # results ball bo'yicha, teng bo'lsa kam vaqt sarflagani bo'yicha tartiblangan
    done = [r for r in db.results(test["id"]) if r["status"] != "active"]
    if not done:
        return await bot.send_message(chat, f"«{title}» reytingi hali bo'sh: hech kim yakunlamagan.")
    total = len(load(test["key"]))
    rows = [(place, r["name"], r["score"], total, percent(r["score"], total), duration(r["ended"] - r["started"]))
            for place, r in enumerate(done, 1)]
    text = f"🏆 <b>{title}</b>\n\n" + "\n".join(
        f"{MEDALS.get(place, '')}{place}. {escape(name)} — <b>{score}/{total}</b> ({share}%, {spent})"
        for place, name, score, total, share, spent in rows[:RATING_TOP])
    if len(rows) > RATING_TOP:
        text += f"\n… jami {len(rows)} ta, to'liq ro'yxat faylda"
    await bot.send_message(chat, text)
    await bot.send_document(chat, csv_file(
        f"reyting_{test['id']}.csv", ["O'rin", "Ism familiya", "Ball", "Jami savollar", "Foiz", "Sarflangan vaqt"], rows))


@admin_menu.callback_query(F.data == "adm:rating")
async def admin_rating(event: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    await leave_step(event, state)
    chat, rating = event.from_user.id, db.rating()
    if not rating:
        return await bot.send_message(chat, "Reyting hali bo'sh: hech kim test yakunlamagan.")
    lines = [
        f"{MEDALS.get(place, '')}{place}. {escape(r['name'])} — <b>{r['score']} ball</b> "
        f"({percent(r['score'], r['total'])}%, {r['tests']} ta test)"
        for place, r in enumerate(rating[:RATING_TOP], 1)
    ]
    text = "📚 <b>Barcha testlar bo'yicha reyting</b>\n\n" + "\n".join(lines)
    if len(rating) > RATING_TOP:
        text += f"\n… jami {len(rating)} ta, to'liq ro'yxat faylda"
    await bot.send_message(chat, text)
    await bot.send_document(chat, csv_file(
        "reyting.csv", ["O'rin", "Ism familiya", "Ball", "Jami savollar", "Foiz", "Testlar soni"],
        [(place, r["name"], r["score"], r["total"], percent(r["score"], r["total"]), r["tests"])
         for place, r in enumerate(rating, 1)],
    ))


def csv_file(name, header, rows):
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(header)
    writer.writerows(rows)
    # BOM bo'lmasa Excel harflarni buzib ko'rsatadi
    return BufferedInputFile(out.getvalue().encode("utf-8-sig"), name)


async def show_test(bot: Bot, user_id, db: DB, test):
    now, i, key = time.time(), test["id"], load(test["key"])
    stage = phase(test, now)
    is_open = stage != "closed"
    label = {"waiting": "kutilmoqda", "open": "ochiq", "closed": "yopiq"}[stage]
    window = window_text(test["opens"], test["closes"], now) if test["closes"] else "belgilanmagan"
    working = len(db.active_in(i))
    stop = [[("⏹ Hozir yakunlash", f"adm:stop:{i}")]] if stage == "open" or working else []
    await bot.send_message(
        user_id,
        f"<b>{escape(test['title'])}</b>\nHolat: {PHASE_ICON[stage]} {label}\n"
        f"Vaqti: {window}\nHar bir o'quvchiga: {test['minutes']} daqiqa\nHozir ishlayapti: {working} kishi\nKalit:\n<code>{show_answers(key, key, 1400, '  ')}</code>",
        reply_markup=keyboard(
            [("📊 Natijalarni ko'rish", f"adm:res:{i}"), ("⏱ Vaqtni o'zgartirish", f"adm:min:{i}")],
            [("🔴 Yopish" if is_open else "🟢 Ochish", f"adm:tog:{i}"),
             ("🗑 O'chirish", f"adm:del:{i}")],
            *stop,
        ),
    )


@admin.callback_query(F.data.regexp(r"^adm:(t|res|min|tog|del|delyes|stop|stopyes):\d{1,15}$"))
async def test_action(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    await ack(call)
    _, action, raw_id = call.data.split(":")
    chat, test = call.from_user.id, db.test(int(raw_id))
    if not test:
        return await bot.send_message(chat, "Test topilmadi.")

    if action == "t":
        await show_test(bot, chat, db, test)
    elif action == "tog":
        now = time.time()
        if phase(test, now) != "closed":
            db.set_status(test["id"], "closed")
        elif test["closes"] is None or test["closes"] > now:  # oraliqsiz eski test o'z holicha ochiladi
            db.set_status(test["id"], "open")
        else:  # muddati o'tgan: yangi vaqtsiz ochib bo'lmaydi
            return await ask_new_time(bot, chat, state, test)
        await show_test(bot, chat, db, db.test(test["id"]))
    elif action == "min":
        await ask_new_time(bot, chat, state, test)
    elif action == "stop":
        await bot.send_message(
            chat,
            f"«{escape(test['title'])}» hozir yakunlansinmi?\n\n"
            f"Hozir ishlayapti: {len(db.active_in(test['id']))} kishi. Ularning yuborgan javoblari tekshiriladi, "
            "davom ettira olmaydi. Test yangi o'quvchilar uchun yopiladi.",
            reply_markup=keyboard([("⏹ Ha, yakunlash", f"adm:stopyes:{test['id']}")]),
        )
    elif action == "stopyes":
        await stop_test(bot, db, chat, test)
    elif action == "del":
        results = db.results(test["id"])
        working = sum(r["status"] == "active" for r in results)
        text = (f"«{escape(test['title'])}» o'chirilsinmi?\n\nUni {len(results)} kishi ishlagan. "
                "Test va uning ballari reytingdan ham olib tashlanadi, qaytarib bo'lmaydi.")
        if working:
            text += f"\n⚠️ Hozir {working} kishi shu testni ishlayapti!"
        await bot.send_message(
            chat, text,
            reply_markup=keyboard([("🗑 Ha, o'chirish", f"adm:delyes:{test['id']}")]),
        )
    elif action == "delyes":
        db.set_status(test["id"], "deleted")
        await bot.send_message(chat, f"✅ «{escape(test['title'])}» o'chirildi.")
        await send_delete_list(bot, chat, db)
    else:
        await send_results(bot, chat, db, test)


async def ask_new_time(bot: Bot, chat, state: FSMContext, test):
    await state.set_state(EditTest.date)
    await state.set_data({"test_id": test["id"]})
    await ask_date(bot, chat, state, f"«{escape(test['title'])}» uchun yangi sana va vaqt. Boshlab bo'lganlarga "
                                     "ta'sir qilmaydi. Bekor qilish: /cancel\n\n")


async def send_results(bot: Bot, chat, db: DB, test):
    results = db.results(test["id"])
    if not results:
        return await bot.send_message(chat, "Bu testni hali hech kim boshlamagan.")
    total = len(load(test["key"]))
    status = {"active": "ishlayapti", "finished": "yakunladi", "expired": "vaqti tugadi"}
    lines, rows = [], []
    for place, r in enumerate(results, 1):
        spent = duration(r["ended"] - r["started"]) if r["ended"] else ""
        score = f"{r['score']}/{total}" if r["ended"] else "⏳ ishlayapti"
        lines.append(f"{place}. {escape(r['name'])} — {score} {spent}")
        rows.append((place, r["name"], r["score"], total, spent, status[r["status"]],
                     format_answers(load(r["answers"]))))
    text = f"📊 <b>{escape(test['title'])}</b>\n\n" + "\n".join(lines[:20])
    if len(lines) > 20:
        text += f"\n… jami {len(lines)} ta, to'liq ro'yxat faylda"
    await bot.send_message(chat, text)
    await bot.send_document(chat, csv_file(
        f"natijalar_{test['id']}.csv",
        ["O'rin", "Ism familiya", "To'g'ri", "Jami", "Sarflangan vaqt", "Holat", "Javoblari"], rows,
    ))


@admin.message(EditTest.minutes)
async def edit_minutes(message: Message, state: FSMContext, db: DB, bot: Bot):
    data = await state.get_data()
    minutes = await read_minutes(message, data)
    if minutes is None or await too_late(bot, message.from_user.id, state, data["closes"]):
        return
    await state.clear()
    opens, closes = data["opens"], data["closes"]
    if not db.set_window(data["test_id"], opens, closes, minutes):
        return await message.answer("Test topilmadi. Panel: /admin")
    await message.answer(f"✅ Ochiq: {window_text(opens, closes, time.time())}, har bir o'quvchiga {minutes} daqiqa. "
                         "Panel: /admin")


# Admin uchun oxirgi ishlovchilar: uning xabarlari o'quvchi bo'limiga o'tmaydi
@admin.message()
async def admin_other(message: Message, state: FSMContext):
    await admin_start(message, state)


@admin.callback_query()
async def admin_stale(call: CallbackQuery):
    await ack(call, "Bu tugma ishlamaydi. Panel: /admin", show_alert=True)


# ---------------------------------------------------------------- bloklanganlar
blocked = Router()  # o'quvchi routerlaridan oldin turadi: /start va eski tugmalar ham ishlamaydi


async def is_blocked(event: Message | CallbackQuery, db: DB):
    return db.is_blocked(event.from_user.id)


@blocked.message()
@blocked.edited_message()
async def blocked_message(message: Message):
    await message.answer(BLOCKED, reply_markup=ReplyKeyboardRemove())


@blocked.callback_query()
async def blocked_button(call: CallbackQuery):
    await ack(call, BLOCKED, show_alert=True)


# ---------------------------------------------------------------- yordam
helper = Router()  # student'dan oldin turadi: savol ism yoki test javobi deb olinmaydi
HELP_USED = Counter()  # (kun, user_id) -> savollar soni


async def asking(message: Message, state: FSMContext):
    """«Yordam» bosilgan va savol kutilyapti. Alohida bosqich emas: ro'yxatdan o'tish bosqichi joyida qoladi."""
    return bool((await state.get_data()).get("help"))


def running(db: DB, user_id):
    attempt = db.active(user_id)
    return attempt if attempt and attempt["deadline"] > time.time() else None


def help_status(db: DB, user_id):
    """Gemini uchun holat. Ism, ID, ball va kalit qo'shilmaydi: savollar tashqi xizmatga ketadi."""
    now = time.time()
    lines = [f"Hozir: {full_date(local_date(now))}, soat {hour(now)} (Toshkent)"]
    if not db.user(user_id):
        return "\n".join(lines + ["Ro'yxatdan o'tgan, ustoz tasdig'ini kutyapti." if db.pending(user_id)
                                  else "Hali ro'yxatdan o'tmagan."])
    attempt = running(db, user_id)
    if attempt:
        choice, written = split_types(load(attempt["key"]))
        lines.append(f"Hozir «{attempt['title']}» testini ishlayapti. Qolgan vaqt: {duration(attempt['deadline'] - now)}.\n"
                     f"Bu testda variantli savollar: {ranges(choice) or 'yo‘q'}; yoziladigan savollar: {ranges(written) or 'yo‘q'}.")
    else:
        lines.append("Ro'yxatdan o'tgan. Hozir test ishlamayapti.")
    tests = db.available_tests(user_id, now)[:20]
    lines.append("U hali ishlamagan testlar:" if tests else "U ishlashi mumkin bo'lgan test hozircha yo'q.")
    for t in tests:
        window = f", {window_text(t['opens'], t['closes'], now)}" if t["closes"] else ""
        lines.append(f"- «{t['title']}»: {'hali ochilmagan' if phase(t, now) == 'waiting' else 'ochiq'}{window}, "
                     f"{t['minutes']} daqiqa")
    return "\n".join(lines)


async def admin_link(bot: Bot, question):
    """Admin lichkasi. Username bo'lsa, savol yozish maydonida tayyor turadi."""
    try:
        username = (await bot.get_chat(SUPPORT_ID)).username
    except TelegramAPIError as e:
        log.warning("Admin username'i olinmadi: %s", e)
        username = None
    return f"https://t.me/{username}?text={quote(question[:200])}" if username else f"tg://user?id={SUPPORT_ID}"


async def send_help(bot: Bot, chat, text, question):
    again = [InlineKeyboardButton(text="❓ Yana savol", callback_data="help:ask")]
    contact = [InlineKeyboardButton(text="👤 Adminga yozish", url=await admin_link(bot, question))]
    try:
        await bot.send_message(chat, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[again, contact]))
    except TelegramBadRequest as e:  # admin maxfiylik sozlamasi profil tugmasini taqiqlagan
        log.warning("Admin tugmasi yuborilmadi: %s", e)
        await notify(bot, chat, text, InlineKeyboardMarkup(inline_keyboard=[again]))


@helper.message(F.text == BTN_HELP)
@helper.message(Command("help"))
@helper.callback_query(F.data == "help:ask")
async def help_start(event: Message | CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    if isinstance(event, CallbackQuery):
        await ack(event)
    user_id = event.from_user.id
    await state.update_data(help=True)
    text = ("🆘 <b>Nimani tushunmadingiz?</b>\nSavolingizni yozing, masalan: <i>javobni qanday o'zgartiraman?</i>\n\n"
            "Ism va telefon raqamingizni yozmang.")
    attempt = running(db, user_id)
    if attempt:
        text += (f"\n\n⏳ Test vaqti to'xtamaydi, qoldi: {duration(attempt['deadline'] - time.time())}. "
                 "Yozgan savolingiz javob sifatida saqlanmaydi.")
    await bot.send_message(user_id, text, reply_markup=MENU if db.user(user_id) else HELP_MENU)


@helper.message(asking)
async def help_question(message: Message, state: FSMContext, db: DB, bot: Bot):
    user_id, question = message.from_user.id, (message.text or "").strip()
    if not question:
        return await message.answer("Savolingizni matn qilib yozing.")
    attempt = db.active(user_id)
    is_answer = False
    if attempt:  # «Yordam» ni bosib, savol o'rniga test javobini yozgan
        try:
            is_answer = bool(parse_typed(question))
        except AnswerError:
            pass
    if question == BTN_TESTS or question.startswith("/") or is_answer:
        await state.update_data(help=False)
        raise SkipHandler  # xabar odatdagi joyiga boradi
    if len(question) > HELP_LENGTH:
        return await message.answer(f"Savol juda uzun. {HELP_LENGTH} belgidan qisqaroq qilib yozing.")
    await state.update_data(help=False)

    used = (local_date(time.time()), user_id)
    answer = None
    if HELP_USED[used] < HELP_PER_DAY:
        HELP_USED[used] += 1
        try:
            await bot.send_chat_action(user_id, "typing")
        except TelegramAPIError as e:
            log.warning("«Yozmoqda» belgisi yuborilmadi: %s", e)
        answer = await assistant.ask(question, help_status(db, user_id))
    text = (f"🤖 {escape(answer[:3000], quote=False)}\n\n<i>Yordam bermadimi? Adminga yozing 👇</i>" if answer
            else "🤷 Bunga aniq javob topa olmadim. Adminga yozing 👇")
    if attempt:
        text += "\n\n⚠️ Bu xabaringiz savol deb olindi, test javobi sifatida saqlanmadi."
    await send_help(bot, user_id, text, question)


# ---------------------------------------------------------------- o'quvchi
student = Router()


async def start(message: Message, state: FSMContext, db: DB):
    await state.clear()
    user = db.user(message.from_user.id)
    if user:
        return await message.answer(f"Salom, {escape(user['name'])}!", reply_markup=MENU)
    if db.pending(message.from_user.id):
        return await message.answer(WAITING, reply_markup=HELP_MENU)
    await state.set_state(Register.name)
    await message.answer(
        "🧬 Biologiya test botiga xush kelibsiz!\n\n"
        "Ro'yxatdan o'tish uchun <b>ism va familiyangizni</b> yozing.\nMasalan: Ali Valiyev",
        reply_markup=HELP_MENU,
    )


@student.message(StateFilter(Register.name, Register.confirm))
async def register(message: Message, state: FSMContext):
    try:
        name = clean_name(message.text or "")
    except BadName as e:
        return await message.answer(f"❗️ {escape(str(e), quote=False)}\nQayta yozing. Masalan: Ali Valiyev")
    await state.set_state(Register.confirm)
    await state.update_data(name=name)
    await message.answer(
        f"Ism va familiyangiz: <b>{escape(name)}</b>\n\nHarflarini tekshiring. To'g'rimi?",
        reply_markup=keyboard([("✅ Ha, to'g'ri", "reg:ok"), ("✏️ Qayta yozish", "reg:edit")]),
    )


@student.callback_query(F.data.in_({"reg:ok", "reg:edit"}))
async def confirm_name(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot, admin_ids: set[int]):
    if await state.get_state() != Register.confirm.state:
        return await ack(call, "Bu tugma eskirgan. /start yuboring.", show_alert=True)
    await ack(call)
    if call.data == "reg:edit":
        await state.set_state(Register.name)
        return await bot.send_message(call.from_user.id, "Ism va familiyangizni qayta yozing:")
    name = (await state.get_data())["name"]
    user = call.from_user
    db.add_pending(user.id, name, telegram_name(user))
    await state.clear()
    await notify(bot, user.id, f"Rahmat, {escape(name)}!\n{WAITING}", HELP_MENU)
    text, buttons = request_card(db, db.pending(user.id))
    for admin_id in admin_ids:
        await notify(bot, admin_id, text, buttons)


async def not_registered(message: Message, db: DB):
    # async bo'lishi shart: aiogram oddiy funksiyani boshqa oqimda chaqiradi, SQLite buni taqiqlaydi
    return db.user(message.from_user.id) is None


@student.message(not_registered)
async def unregistered(message: Message, db: DB):
    waiting = db.pending(message.from_user.id)
    await message.answer(WAITING if waiting else "Avval ro'yxatdan o'ting: /start", reply_markup=HELP_MENU)


@student.message(F.text == BTN_TESTS)
async def list_tests(message: Message, db: DB):
    attempt = db.active(message.from_user.id)
    if attempt and attempt["deadline"] > time.time():
        return await message.answer(
            f"Siz «{escape(attempt['title'])}» testini ishlayapsiz.\n"
            f"⏳ Qoldi: {duration(attempt['deadline'] - time.time())}\n\n{how_to(load(attempt['key']))}"
        )
    now = time.time()
    # Avval ochiqlari, keyin kutilayotganlari ochilish tartibida
    tests = sorted(db.available_tests(message.from_user.id, now),
                   key=lambda t: t["opens"] if phase(t, now) == "waiting" else 0)[:90]
    if not tests:
        return await message.answer("Hozircha yangi test yo'q.")
    await message.answer("Testni tanlang:", reply_markup=keyboard(*[
        [(f"🕓 {t['title']} · {day(t['opens'], now)} {hour(t['opens'])} da ochiladi"
          if phase(t, now) == "waiting" else f"{t['title']} · {t['minutes']} daq", f"test:{t['id']}")]
        for t in tests
    ]))


@student.callback_query(F.data.regexp(r"^test:\d{1,15}$"))
async def test_info(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    test = db.test(int(call.data.split(":")[1]))
    now = time.time()
    if not test or phase(test, now) == "closed":
        return await bot.send_message(call.from_user.id, "Bu test yopilgan.")
    if db.attempted(call.from_user.id, test["id"]):
        return await bot.send_message(
            call.from_user.id, "Siz bu testni allaqachon boshlagansiz. Test faqat bir marta ishlanadi."
        )
    about = f"<b>{escape(test['title'])}</b>\nSavollar: {questions(load(test['key']))}\nVaqt: {test['minutes']} daqiqa\n"
    if test["closes"]:
        about += f"Ochiq: {window_text(test['opens'], test['closes'], now)}\n"
    if phase(test, now) == "waiting":
        return await bot.send_message(
            call.from_user.id,
            f"{about}\n🕓 Test hali ochilmagan. {day(test['opens'], now).capitalize()} soat {hour(test['opens'])} da "
            "ochiladi, bot sizga xabar beradi.",
        )
    left = deadline_for(test, now) - now
    if left < test["minutes"] * 60:
        about += (f"\n⚠️ Test soat {hour(test['closes'])} da yopiladi. Hozir boshlasangiz, sizda "
                  f"<b>{duration(left)}</b> bo'ladi.\n")
    await bot.send_message(
        call.from_user.id,
        f"{about}\n{how_to(load(test['key']))}\n\n"
        "⚠️ Boshlashni bossangiz PDF yuboriladi va vaqt ketadi. Test faqat bir marta ishlanadi.",
        reply_markup=keyboard([("▶️ Boshlash", f"go:{test['id']}")]),
    )


@student.callback_query(F.data.regexp(r"^go:\d{1,15}$"))
async def begin(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    user_id = call.from_user.id
    await state.update_data(help=False)  # endi yozilgani savol emas, test javobi
    if not db.user(user_id):
        return await ack(call, "Avval ro'yxatdan o'ting: /start", show_alert=True)
    test = db.test(int(call.data.split(":")[1]))
    now = time.time()
    if not test or phase(test, now) == "closed":
        return await ack(call, "Bu test yopilgan.", show_alert=True)
    if phase(test, now) == "waiting":
        return await ack(call, f"Test hali ochilmagan. Ochilishi: {day(test['opens'], now)} {hour(test['opens'])}.",
                         show_alert=True)
    attempt_id = db.start(user_id, test["id"], now, deadline_for(test, now))
    if attempt_id is None:
        return await ack(
            call, "Siz bu testni ishlagansiz yoki hozir boshqa test ochiq.", show_alert=True
        )
    await ack(call)
    try:
        # protect_content: Telegram faylni uzatish va saqlashni taqiqlaydi
        await bot.send_document(user_id, test["file_id"], caption=escape(test["title"]), protect_content=True)
    except Exception:
        log.exception("Test PDF yuborilmadi")
        db.cancel(attempt_id)
        return await notify(bot, user_id, "❗️ PDF yuborilmadi, vaqt boshlanmadi. Qayta urinib ko'ring.")
    # Vaqt PDF yetib borgandan keyin hisoblanadi
    now = time.time()
    deadline = deadline_for(test, now)
    if not db.set_times(attempt_id, min(now, deadline), deadline):
        return  # PDF ketayotganda test yakunlangan, o'quvchi xabar olgan
    full = deadline - now >= test["minutes"] * 60
    await notify(
        bot, user_id,
        f"⏱ Vaqt boshlandi: <b>{f"{test['minutes']} daqiqa" if full else duration(deadline - now)}</b>\n"
        f"Tugash vaqti: <b>{clock(deadline)}</b> (Toshkent)\n\n{how_to(load(test['key']))}",
    )


@student.callback_query(F.data.regexp(r"^end:\d{1,15}$"))
async def finish(call: CallbackQuery, db: DB, bot: Bot):
    attempt = db.active(call.from_user.id)
    if not attempt or attempt["id"] != int(call.data.split(":")[1]):
        return await ack(call, "Bu test allaqachon yakunlangan.", show_alert=True)
    # Baholash kutishlarsiz bajariladi: orada kelgan javob hisobdan tushib qolmasin
    now = time.time()
    if now >= attempt["deadline"]:
        await expire(bot, db, attempt)
        return await ack(call)
    done = db.finish(attempt["id"], "finished", now, grade(attempt))
    await ack(call)
    if done:
        await notify(bot, call.from_user.id, "🏁 Test yakunlandi.\n\n" + summary(attempt), MENU)


@student.message(F.text)
async def receive_answers(message: Message, db: DB, bot: Bot):
    attempt = db.active(message.from_user.id)
    if not attempt:
        last = db.last(message.from_user.id)
        if last and last["status"] == "expired":
            return await message.answer(
                "⏰ Test yakunlangan, javoblar qabul qilinmaydi.", reply_markup=MENU
            )
        return await message.answer(f"Avval «{BTN_TESTS}» bo'limidan testni boshlang.", reply_markup=MENU)
    if time.time() >= attempt["deadline"]:
        return await expire(bot, db, attempt)

    key = load(attempt["key"])
    total = len(key)
    try:
        given, problems = read_student(message.text, key)
    except AnswerError as e:
        return await message.answer(f"❗️ {escape(str(e), quote=False)} Javoblar saqlanmadi.\n\n{how_to(key, short=True)}")

    before = load(attempt["answers"])
    merged = before | given
    db.save_answers(attempt["id"], merged)
    empty = [str(n) for n in range(1, total + 1) if n not in merged]
    text = f"💾 Saqlandi ({len(merged)}/{total}):\n<code>{show_answers(merged, key, sep='  ')}</code>\n"
    if problems:
        text = (f"⚠️ <b>Tushunilmadi:</b>\n{shorten(problems, chr(10), 400)}\n{how_to(key, short=True)}\n\n") + text
    changed = [f"{n}: {before[n]} → {a}" for n, a in given.items() if before.get(n, a) != a]
    if changed:
        text += "\n🔄 O'zgartirildi: " + shorten(changed, ", ", 500)
    if empty:
        text += "\n➖ Javobsiz: " + ", ".join(empty)
    text += "\n\n📊 Nechta to'g'ri va noto'g'ri ekanini bilish uchun «🏁 Testni yakunlash» ni bosing."
    text += f"\n⏳ Qoldi: {duration(attempt['deadline'] - time.time())}"
    await message.answer(text, reply_markup=keyboard([("🏁 Testni yakunlash", f"end:{attempt['id']}")]))


@student.message()
async def other(message: Message, db: DB):
    attempt = db.active(message.from_user.id)
    await message.answer(how_to(load(attempt["key"])) if attempt else HOW_TO)


@student.edited_message()
async def edited(message: Message, db: DB):
    if db.active(message.from_user.id):
        await message.answer("✏️ Tahrirlangan xabar hisobga olinmaydi. Javobni yangi xabar qilib yuboring, masalan: 5b")


@student.callback_query()
async def stale_button(call: CallbackQuery):
    await ack(call, "Bu tugma eskirgan. /start yuboring.", show_alert=True)


async def on_error(event: ErrorEvent, bot: Bot):
    log.error("Kutilmagan xato", exc_info=event.exception)
    source = event.update.message or event.update.callback_query
    if source and source.from_user:
        await notify(bot, source.from_user.id, "❗️ Xatolik yuz berdi. Birozdan keyin qayta urinib ko'ring.")
    return True


# ---------------------------------------------------------------- ishga tushirish
def build_dispatcher(db: DB, admin_ids: set[int]) -> Dispatcher:
    dp = Dispatcher(db=db, admin_ids=admin_ids)
    for router in (admin_menu, admin):
        router.message.filter(F.from_user.id.in_(admin_ids))
        router.callback_query.filter(F.from_user.id.in_(admin_ids))
    # O'quvchining /start buyrug'i har qanday holatda ishlashi uchun alohida routerda
    entry = Router()
    for observer in (blocked.message, blocked.edited_message, blocked.callback_query):
        observer.filter(is_blocked)
    for router in (admin_menu, admin, blocked, entry, helper, student):
        router.message.filter(F.chat.type == "private")
        router.edited_message.filter(F.chat.type == "private")
    entry.message.register(start, CommandStart())
    dp.errors.register(on_error)
    dp.include_routers(admin_menu, admin, blocked, entry, helper, student)
    return dp


def db_path():
    """Railway'da baza Volume ichida turadi: konteyner diski har yangilashda tozalanadi."""
    volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    if volume:
        return str(Path(volume) / "bot.db")
    if os.getenv("RAILWAY_PROJECT_ID"):
        raise SystemExit("Railway'da Volume ulanmagan. Servisga Volume qo'shing (mount path: /data), "
                         "aks holda natijalar har yangilashda o'chib ketadi.")
    return str(BASE / "bot.db")


async def main():
    # stdout: Railway stderr'dagi hamma qatorni xato deb ko'rsatadi
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv(BASE / ".env")
    token = os.getenv("BOT_TOKEN", "").strip()
    raw_ids = os.getenv("ADMIN_IDS", "").replace(" ", "")
    if not token or not re.fullmatch(r"\d+(,\d+)*", raw_ids):
        raise SystemExit("BOT_TOKEN va ADMIN_IDS ni to'ldiring (.env faylida yoki Railway Variables bo'limida).")

    db = DB(db_path())
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = build_dispatcher(db, {int(i) for i in raw_ids.split(",")})
    if not os.getenv("GEMINI_API_KEY", "").strip():
        log.warning("GEMINI_API_KEY yo'q: «Yordam» savollarni to'g'ridan-to'g'ri adminga yo'naltiradi.")
    try:  # eski foydalanuvchilarda yangi pastki tugma hali yo'q, /help ularga darhol ko'rinadi
        await bot.set_my_commands([BotCommand(command="start", description="Boshlash"),
                                   BotCommand(command="help", description="Yordam")])
    except TelegramAPIError as e:
        log.warning("Buyruqlar ro'yxati o'rnatilmadi: %s", e)
    timer = asyncio.create_task(watch_deadlines(bot, db, dp["admin_ids"]))
    background(send_news(bot, db, dp["admin_ids"]))
    try:
        await dp.start_polling(bot)
    finally:
        timer.cancel()


if __name__ == "__main__":
    asyncio.run(main())
