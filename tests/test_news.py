"""Yangilanish haqidagi xabar: hammaga, faqat bir marta."""
import asyncio
import logging
import unittest
from unittest import mock

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import Chat, Message

from test_bot import ADMIN, ALI, VALI, app, datetime
from answers import read_student
from db import DB

PENDING, BLOCKED, LATE = 4, 5, 6


class Session(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent, self.refuse, self.crash_on = [], set(), None

    async def make_request(self, bot, method, timeout=None):
        if method.chat_id == self.crash_on:
            raise asyncio.CancelledError  # server shu paytda o'chdi
        if method.chat_id in self.refuse:
            raise TelegramForbiddenError(method=method, message="bot was blocked by the user")
        self.sent.append(method)
        return Message(message_id=1, date=datetime.now(), chat=Chat(id=1, type="private"))

    async def stream_content(self, *a, **k):
        yield b""

    async def close(self):
        pass


class News(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = Session()
        self.bot = Bot("1:x", session=self.session, default=DefaultBotProperties(parse_mode="HTML"))
        self.db = DB(":memory:")
        for uid in (ADMIN, ALI, VALI, BLOCKED):
            self.db.save_user(uid, "Ism Familiya")
        self.db.block(BLOCKED)
        self.db.add_pending(PENDING, "Yangi Bola", "@yangi")
        patcher = mock.patch.object(app, "NEWS_DELAY", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    async def run_news(self):
        self.session.sent.clear()
        await app.send_news(self.bot, self.db, {ADMIN})
        return [(m.chat_id, m.text) for m in self.session.sent]

    async def test_everyone_gets_it_once(self):
        sent = await self.run_news()
        self.assertEqual([u for u, text in sent if text == app.NEWS], [ALI, VALI, PENDING])
        self.assertEqual([u for u, text in sent if text != app.NEWS], [ADMIN])
        self.assertIn("Yetkazildi: 3", sent[-1][1])
        menus = {m.chat_id: m.reply_markup for m in self.session.sent}
        self.assertEqual((menus[ALI], menus[PENDING]), (app.MENU, app.HELP_MENU))

        self.db.save_user(LATE, "Keyin Kelgan")
        self.assertEqual(await self.run_news(), [])  # qayta ishga tushdi: takror ham, yangi kelganga ham yo'q
        with mock.patch.object(app, "NEWS_ID", "keyingi"):
            self.assertIn(LATE, [u for u, _ in await self.run_news()])

    async def test_restart_continues(self):
        self.session.crash_on = VALI
        with self.assertRaises(asyncio.CancelledError):
            await self.run_news()
        self.assertEqual([m.chat_id for m in self.session.sent], [ALI])
        self.session.crash_on = None
        self.assertEqual([u for u, _ in await self.run_news()], [VALI, PENDING, ADMIN])

    async def test_unreachable_user_does_not_stop_others(self):
        self.session.refuse = {ALI}
        sent = await self.run_news()
        self.assertEqual([u for u, _ in sent], [VALI, PENDING, ADMIN])
        self.assertIn("Yetkazilmadi: 1", sent[-1][1])

    async def test_not_sent_if_bot_stops_early(self):
        with mock.patch.object(app, "NEWS_DELAY", 60):
            task = asyncio.create_task(self.run_news())
            await asyncio.sleep(0.01)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.session.sent, [])
        self.assertEqual(len(await self.run_news()), 4)

    def test_text_is_true(self):
        """Xabarda va'da qilingan yozuvlarni bot haqiqatan tushunadi."""
        key = {1: "A", 2: "B", 3: "C"}
        self.assertEqual(read_student("1a 2b 3c", key), (key, []))
        for text in ("1) A", "1-savol: A"):
            self.assertEqual(read_student(text, key), ({1: "A"}, []), text)
        self.assertLess(len(app.NEWS), 4096)


if __name__ == "__main__":
    unittest.main()
