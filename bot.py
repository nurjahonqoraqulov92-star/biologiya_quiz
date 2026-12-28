import asyncio
import csv
import io
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError, TelegramNetworkError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile, CallbackQuery, ErrorEvent, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, Message, ReplyKeyboardMarkup,
)
from dotenv import load_dotenv

from answers import AnswerError, format_answers, parse_answers, parse_key, parse_typed, pdf_text
from db import DB, load
from names import BadName, clean_name

BASE = Path(__file__).parent
TASHKENT = timezone(timedelta(hours=5))
MAX_MINUTES = 1440
MAX_KEY_SIZE = 20 * 1024 * 1024  # Telegram botlari uchun yuklab olish chegarasi

BTN_TESTS = "📝 Testlar"
RATING_TOP = 20
MEDALS = {1: "🥇 ", 2: "🥈 ", 3: "🥉 "}
MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_TESTS)]],
    resize_keyboard=True,
)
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
HOW_TO = (
    "✍️ <b>Javobni qanday yozish kerak</b>\n"
    "Savol raqami, yoniga javob harfi:\n<code>1a 2b 3c 4d</code>\n\n"
    "✅ Katta-kichik harf farqi yo'q: <code>1A 2B</code> ham, <code>1-a, 2-b</code> ham bo'ladi.\n"
    "✅ Bo'lib yuborish mumkin: avval <code>1a 2b</code>, keyin <code>3c 4d</code>\n"
    "✅ Javobni o'zgartirish: yangisini yuboring, masalan <code>5b</code>\n"
    "✅ Hammasini birdan, raqamsiz: <code>abcd...</code> (harflar soni savollar soniga teng bo'lsin)\n\n"
    "❌ <code>a1 b2</code>: avval raqam, keyin harf yoziladi\n"
    "❌ Kirillcha harf, so'z yoki rasm yubormang. Faqat lotincha A, B, C, D, E\n\n"
    "Har xabardan keyin bot saqlangan javoblarni ko'rsatadi, ularni tekshirib oling."
)
HOW_TO_SHORT = "To'g'ri yozish: <code>1a 2b 3c</code> (avval raqam, keyin lotincha harf)."

log = logging.getLogger("bot")


class Register(StatesGroup):
    name = State()
    confirm = State()


class NewTest(StatesGroup):
    title = State()
    pdf = State()
    key = State()
    minutes = State()
    confirm = State()


class EditTest(StatesGroup):
    minutes = State()


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row] for row in rows
    ])


def clock(ts):
    return datetime.fromtimestamp(ts, TASHKENT).strftime("%H:%M:%S")


def duration(seconds):
    minutes, sec = divmod(max(0, int(seconds)), 60)
    return f"{minutes} daq {sec} son"


def percent(score, total):
    return round(100 * score / total)


def grade(attempt):
    """To'g'ri javoblar soni."""
    key, given = load(attempt["key"]), load(attempt["answers"])
    return sum(given.get(n) == answer for n, answer in key.items())


def summary(attempt):
    """O'quvchining o'z natijasi. Faqat test yopilgach yuboriladi, aks holda javobni tanlab topish mumkin."""
    total, given, score = len(load(attempt["key"])), len(load(attempt["answers"])), grade(attempt)
    return (
        f"📊 <b>{escape(attempt['title'])}</b>\n"
        f"✅ To'g'ri: <b>{score}</b>\n❌ Noto'g'ri: <b>{given - score}</b>\n"
        f"➖ Javobsiz: <b>{total - given}</b>\n\nJami savollar: {total}"
    )


async def ack(call: CallbackQuery, text=None, show_alert=False):
    """Eskirgan tugma yoki tarmoq xatosi asosiy ishni to'xtatib qo'ymasligi kerak."""
    try:
        await call.answer(text, show_alert=show_alert)
    except TelegramAPIError as e:
        log.warning("Tugmaga javob berilmadi: %s", e)


async def notify(bot: Bot, user_id, text):
    for _ in range(3):
        try:
            await bot.send_message(user_id, text)
            return
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except TelegramNetworkError as e:
            log.warning("Tarmoq xatosi (%s): %s", user_id, e)
            await asyncio.sleep(2)
        except TelegramAPIError as e:
            log.warning("Xabar yuborilmadi (%s): %s", user_id, e)
            return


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


async def watch_deadlines(bot: Bot, db: DB):
    # Muddat bazada turadi, shuning uchun bot qayta ishga tushsa ham taymer yo'qolmaydi
    while True:
        try:
            for attempt in db.overdue(time.time()):
                await expire(bot, db, attempt)
                await asyncio.sleep(0.05)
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
    await bot.send_message(event.from_user.id, "1/4. Test nomini yozing:")


@admin.message(NewTest.title, F.text)
async def new_title(message: Message, state: FSMContext):
    title = message.text.strip()
    if title.startswith("/") or title == BTN_TESTS or len(title) > 60:
        return await message.answer("Test nomini yozing: 60 belgidan oshmasin va / bilan boshlanmasin.")
    await state.update_data(title=title)
    await state.set_state(NewTest.pdf)
    await message.answer("2/4. Savollar yozilgan <b>PDF</b> faylni yuboring:")


def is_pdf(message: Message):
    doc = message.document
    return bool(doc) and (
        doc.mime_type == "application/pdf" or (doc.file_name or "").lower().endswith(".pdf")
    )


async def looks_like_key(bot: Bot, document):
    if (document.file_size or 0) > MAX_KEY_SIZE:
        return False
    try:
        data = await bot.download(document)
        parse_key(await asyncio.to_thread(pdf_text, data.read()))
        return True
    except Exception:  # o'qilmasa yoki javoblar topilmasa, bu oddiy savollar fayli
        return False


@admin.message(NewTest.pdf, is_pdf)
async def new_pdf(message: Message, state: FSMContext, bot: Bot):
    if await looks_like_key(bot, message.document):
        return await message.answer(
            "⚠️ Bu <b>javoblar kaliti</b> ekan! Uni yuborsangiz, o'quvchilar javoblarni ko'radi.\n"
            "Hozir <b>savollar</b> PDF faylini yuboring:"
        )
    await state.update_data(file_id=message.document.file_id)
    await state.set_state(NewTest.key)
    await message.answer(
        "3/4. <b>Javoblar kaliti</b> PDF faylini yuboring.\n"
        "Fayl ichida, masalan: <code>1-A 2-B 3-C</code>\n"
        "Kalitni matn qilib yozsangiz ham bo'ladi."
    )


@admin.message(NewTest.key, is_pdf)
async def new_key_pdf(message: Message, state: FSMContext, bot: Bot):
    if (message.document.file_size or 0) > MAX_KEY_SIZE:
        return await message.answer("Fayl 20 MB dan katta. Kichikroq fayl yuboring.")
    data = await bot.download(message.document)
    try:
        text = await asyncio.to_thread(pdf_text, data.read())
    except Exception:
        log.exception("Kalit PDF o'qilmadi")
        return await message.answer("❗️ PDF o'qilmadi. Boshqa fayl yoki kalitni matn qilib yuboring.")
    if not text.strip():
        return await message.answer(
            "❗️ PDF ichida matn yo'q (rasm yoki skaner). Kalitni matn qilib yuboring: "
            "<code>1a 2b 3c</code>"
        )
    await accept_key(message, state, text)


@admin.message(NewTest.key, F.text)
async def new_key_text(message: Message, state: FSMContext):
    await accept_key(message, state, message.text, parse_typed)


async def accept_key(message: Message, state: FSMContext, text: str, parse=parse_answers):
    try:
        key = parse_key(text, parse)
    except AnswerError as e:
        return await message.answer(
            f"❗️ {escape(str(e), quote=False)}\nFaylni tuzatib qayta yuboring yoki kalitni matn qilib yozing: "
            "<code>1a 2b 3c</code>"
        )
    await state.update_data(key=key)
    await state.set_state(NewTest.minutes)
    await message.answer(
        f"🔑 {len(key)} ta javob o'qildi:\n<code>{format_answers(key)}</code>\n\n"
        "4/4. Test uchun vaqtni <b>daqiqada</b> kiriting (masalan, 60):"
    )


async def read_minutes(message: Message):
    text = (message.text or "").strip()
    if re.fullmatch(r"[0-9]{1,4}", text) and 1 <= int(text) <= MAX_MINUTES:
        return int(text)
    await message.answer(f"1 dan {MAX_MINUTES} gacha butun son kiriting:")


@admin.message(NewTest.minutes)
async def new_minutes(message: Message, state: FSMContext):
    minutes = await read_minutes(message)
    if minutes is None:
        return
    data = await state.update_data(minutes=minutes)
    await state.set_state(NewTest.confirm)
    await message.answer(
        f"<b>{escape(data['title'])}</b>\nSavollar: {len(data['key'])}\nVaqt: {minutes} daqiqa\n\n"
        "Kalit to'g'riligini tekshiring. E'lon qilinsinmi?",
        reply_markup=keyboard([("✅ E'lon qilish", "adm:save"), ("❌ Bekor", "adm:drop")]),
    )


@admin.callback_query(F.data == "adm:save", NewTest.confirm)
async def save_test(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    data = await state.get_data()
    await state.clear()
    db.add_test(data["title"], data["file_id"], data["key"], data["minutes"])
    await ack(call)
    await bot.send_message(call.from_user.id, "✅ Test e'lon qilindi. Panel: /admin")


@admin.callback_query(F.data == "adm:drop")
async def drop_test(call: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await ack(call)
    await bot.send_message(call.from_user.id, "Bekor qilindi. Panel: /admin")


@admin.message(StateFilter(NewTest.pdf, NewTest.key))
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
    await bot.send_message(event.from_user.id, "Qaysi testning natijalari kerak?", reply_markup=keyboard(*[
        [(f"{'🟢' if t['status'] == 'open' else '🔴'} {t['title']}", f"adm:t:{t['id']}")]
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
    users = db.users()
    if not users:
        return await bot.send_message(event.from_user.id, "Hali hech kim ro'yxatdan o'tmagan.")
    await bot.send_document(
        event.from_user.id,
        csv_file("oquvchilar.csv", ["Ism familiya", "Telegram ID"],
                 [(u["name"], u["id"]) for u in users]),
        caption=f"👥 Ro'yxatdan o'tganlar: {len(users)}",
    )


@admin_menu.message(F.text == BTN_RATING)
@admin_menu.callback_query(F.data == "adm:rating")
async def admin_rating(event: Message | CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    await leave_step(event, state)
    chat, rating = event.from_user.id, db.rating()
    if not rating:
        return await bot.send_message(chat, "Reyting hali bo'sh: hech kim test yakunlamagan.")
    lines = [
        f"{MEDALS.get(place, '')}{place}. {escape(r['name'])} — <b>{r['score']} ball</b> "
        f"({percent(r['score'], r['total'])}%, {r['tests']} ta test)"
        for place, r in enumerate(rating[:RATING_TOP], 1)
    ]
    text = "🏆 <b>Umumiy reyting</b>\n\n" + "\n".join(lines)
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
    is_open = test["status"] == "open"
    i = test["id"]
    working = len(db.active_in(i))
    stop = [[("⏹ Hozir yakunlash", f"adm:stop:{i}")]] if is_open or working else []
    await bot.send_message(
        user_id,
        f"<b>{escape(test['title'])}</b>\nHolat: {'🟢 ochiq' if is_open else '🔴 yopiq'}\n"
        f"Vaqt: {test['minutes']} daqiqa\nHozir ishlayapti: {working} kishi\nKalit:\n<code>{format_answers(load(test['key']))}</code>",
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
        db.set_status(test["id"], "closed" if test["status"] == "open" else "open")
        await show_test(bot, chat, db, db.test(test["id"]))
    elif action == "min":
        await state.set_state(EditTest.minutes)
        await state.set_data({"test_id": test["id"]})
        await bot.send_message(
            chat, "Yangi vaqtni daqiqada kiriting (testni boshlab bo'lganlarga ta'sir qilmaydi):"
        )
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
async def edit_minutes(message: Message, state: FSMContext, db: DB):
    minutes = await read_minutes(message)
    if minutes is None:
        return
    db.set_minutes((await state.get_data())["test_id"], minutes)
    await state.clear()
    await message.answer(f"✅ Vaqt: {minutes} daqiqa. Panel: /admin")


# Admin uchun oxirgi ishlovchilar: uning xabarlari o'quvchi bo'limiga o'tmaydi
@admin.message()
async def admin_other(message: Message, state: FSMContext):
    await admin_start(message, state)


@admin.callback_query()
async def admin_stale(call: CallbackQuery):
    await ack(call, "Bu tugma ishlamaydi. Panel: /admin", show_alert=True)


# ---------------------------------------------------------------- o'quvchi
student = Router()


async def start(message: Message, state: FSMContext, db: DB):
    await state.clear()
    user = db.user(message.from_user.id)
    if user:
        return await message.answer(f"Salom, {escape(user['name'])}!", reply_markup=MENU)
    await state.set_state(Register.name)
    await message.answer(
        "🧬 Biologiya test botiga xush kelibsiz!\n\n"
        "Ro'yxatdan o'tish uchun <b>ism va familiyangizni</b> yozing.\nMasalan: Ali Valiyev"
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
async def confirm_name(call: CallbackQuery, state: FSMContext, db: DB, bot: Bot):
    if await state.get_state() != Register.confirm.state:
        return await ack(call, "Bu tugma eskirgan. /start yuboring.", show_alert=True)
    await ack(call)
    if call.data == "reg:edit":
        await state.set_state(Register.name)
        return await bot.send_message(call.from_user.id, "Ism va familiyangizni qayta yozing:")
    name = (await state.get_data())["name"]
    db.save_user(call.from_user.id, name)
    await state.clear()
    await bot.send_message(
        call.from_user.id, f"✅ Ro'yxatdan o'tdingiz, {escape(name)}!", reply_markup=MENU
    )


async def not_registered(message: Message, db: DB):
    # async bo'lishi shart: aiogram oddiy funksiyani boshqa oqimda chaqiradi, SQLite buni taqiqlaydi
    return db.user(message.from_user.id) is None


@student.message(not_registered)
async def unregistered(message: Message):
    await message.answer("Avval ro'yxatdan o'ting: /start")


@student.message(F.text == BTN_TESTS)
async def list_tests(message: Message, db: DB):
    attempt = db.active(message.from_user.id)
    if attempt and attempt["deadline"] > time.time():
        return await message.answer(
            f"Siz «{escape(attempt['title'])}» testini ishlayapsiz.\n"
            f"⏳ Qoldi: {duration(attempt['deadline'] - time.time())}\n\n{HOW_TO}"
        )
    tests = db.available_tests(message.from_user.id)[:90]
    if not tests:
        return await message.answer("Hozircha yangi test yo'q.")
    await message.answer("Testni tanlang:", reply_markup=keyboard(*[
        [(f"{t['title']} · {t['minutes']} daq", f"test:{t['id']}")] for t in tests
    ]))


@student.callback_query(F.data.regexp(r"^test:\d{1,15}$"))
async def test_info(call: CallbackQuery, db: DB, bot: Bot):
    await ack(call)
    test = db.test(int(call.data.split(":")[1]))
    if not test or test["status"] != "open":
        return await bot.send_message(call.from_user.id, "Bu test yopilgan.")
    if db.attempted(call.from_user.id, test["id"]):
        return await bot.send_message(
            call.from_user.id, "Siz bu testni allaqachon boshlagansiz. Test faqat bir marta ishlanadi."
        )
    await bot.send_message(
        call.from_user.id,
        f"<b>{escape(test['title'])}</b>\nSavollar: {len(load(test['key']))}\n"
        f"Vaqt: {test['minutes']} daqiqa\n\n"
        f"{HOW_TO}\n\n"
        "⚠️ Boshlashni bossangiz PDF yuboriladi va vaqt ketadi. Test faqat bir marta ishlanadi.",
        reply_markup=keyboard([("▶️ Boshlash", f"go:{test['id']}")]),
    )


@student.callback_query(F.data.regexp(r"^go:\d{1,15}$"))
async def begin(call: CallbackQuery, db: DB, bot: Bot):
    user_id = call.from_user.id
    if not db.user(user_id):
        return await ack(call, "Avval ro'yxatdan o'ting: /start", show_alert=True)
    test = db.test(int(call.data.split(":")[1]))
    if not test or test["status"] != "open":
        return await ack(call, "Bu test yopilgan.", show_alert=True)
    seconds, now = test["minutes"] * 60, time.time()
    attempt_id = db.start(user_id, test["id"], now, now + seconds)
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
    if not db.set_times(attempt_id, now, now + seconds):
        return  # PDF ketayotganda admin testni yakunlagan, o'quvchi xabar olgan
    await notify(
        bot, user_id,
        f"⏱ Vaqt boshlandi: <b>{test['minutes']} daqiqa</b>\n"
        f"Tugash vaqti: <b>{clock(now + seconds)}</b> (Toshkent)\n\n{HOW_TO}",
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
        await notify(bot, call.from_user.id, "🏁 Test yakunlandi.\n\n" + summary(attempt))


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

    total = len(load(attempt["key"]))
    try:
        given = parse_typed(message.text)
        # Raqamsiz harflar 1-savoldan sanaladi: to'liq bo'lmasa, avvalgi javoblarni buzib qo'yishi mumkin
        if not re.search(r"\d", message.text) and len(given) != total:
            raise AnswerError(
                f"Testda {total} ta savol bor, siz raqamsiz {len(given)} ta harf yozdingiz. "
                "Savol raqamini ham yozing."
            )
        if max(given) > total:
            raise AnswerError(f"Testda {total} ta savol bor, siz {max(given)}-savolga javob yozdingiz.")
    except AnswerError as e:
        return await message.answer(f"❗️ {escape(str(e), quote=False)} Javoblar saqlanmadi.\n\n{HOW_TO_SHORT}")

    before = load(attempt["answers"])
    merged = before | given
    db.save_answers(attempt["id"], merged)
    empty = [str(n) for n in range(1, total + 1) if n not in merged]
    text = f"💾 Saqlandi ({len(merged)}/{total}):\n<code>{format_answers(merged)}</code>\n"
    changed = [f"{n}: {before[n]} → {a}" for n, a in given.items() if before.get(n, a) != a]
    if changed:
        text += "\n🔄 O'zgartirildi: " + ", ".join(changed)
    if empty:
        text += "\n➖ Javobsiz: " + ", ".join(empty)
    text += "\n\n📊 Nechta to'g'ri va noto'g'ri ekanini bilish uchun «🏁 Testni yakunlash» ni bosing."
    text += f"\n⏳ Qoldi: {duration(attempt['deadline'] - time.time())}"
    await message.answer(text, reply_markup=keyboard([("🏁 Testni yakunlash", f"end:{attempt['id']}")]))


@student.message()
async def other(message: Message):
    await message.answer(HOW_TO)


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
    dp = Dispatcher(db=db)
    for router in (admin_menu, admin):
        router.message.filter(F.from_user.id.in_(admin_ids))
        router.callback_query.filter(F.from_user.id.in_(admin_ids))
    # O'quvchining /start buyrug'i har qanday holatda ishlashi uchun alohida routerda
    entry = Router()
    for router in (admin_menu, admin, entry, student):
        router.message.filter(F.chat.type == "private")
        router.edited_message.filter(F.chat.type == "private")
    entry.message.register(start, CommandStart())
    dp.errors.register(on_error)
    dp.include_routers(admin_menu, admin, entry, student)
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
    timer = asyncio.create_task(watch_deadlines(bot, db))
    try:
        await dp.start_polling(bot)
    finally:
        timer.cancel()


if __name__ == "__main__":
    asyncio.run(main())
