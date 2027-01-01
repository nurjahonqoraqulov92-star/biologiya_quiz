"""«Yordam» bo'limi: Gemini soxta, Telegram'ga va internetga ulanmaydi."""
import os
import time
import unittest
from unittest import mock
from urllib.parse import unquote

from aiohttp import web
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

import test_bot as base
from test_bot import ADMIN, ALI, BOT, DISPATCHER, SESSION, VALI, app

assistant = app.assistant


class Help(unittest.IsolatedAsyncioTestCase):
    feed, say, tap, join = base.Flow.feed, base.Flow.say, base.Flow.tap, base.Flow.join

    def setUp(self):
        base.Flow.setUp(self)
        app.HELP_USED.clear()
        self.asked, self.reply = [], "📝 Testlar tugmasini bosing"

        async def ask(question, status):
            self.asked.append((question, status))
            return self.reply

        patcher = mock.patch.object(assistant, "ask", ask)
        patcher.start()
        self.addCleanup(patcher.stop)

    def buttons(self):
        """Oxirgi xabar tugmalari: {matn: callback_data yoki url}"""
        markup = [m for m in SESSION.sent if isinstance(m, SendMessage)][-1].reply_markup
        return {b.text: b.callback_data or b.url for row in markup.inline_keyboard for b in row}

    def keys(self):
        return [[b.text for b in row] for m in SESSION.sent if isinstance(m, SendMessage)
                and isinstance(m.reply_markup, app.ReplyKeyboardMarkup) for row in m.reply_markup.keyboard]

    def add_test(self, key=None, title="Hujayra"):
        return self.db.add_test(title, "F", key or {1: "A", 2: "B", 3: "C"}, 30)

    async def test_answer_and_buttons(self):
        await self.join(ALI, "Ali Valiyev")
        self.assertIn("tushunmadingiz", await self.say(ALI, app.BTN_HELP))
        self.assertEqual(self.asked, [])  # savol yozilmaguncha so'rov ketmaydi
        self.reply = "1 < 2 & <b>x"
        text = await self.say(ALI, "Testni qanday boshlayman? a&b")
        self.assertIn("🤖 1 &lt; 2 &amp; &lt;b&gt;x", text)
        self.assertNotIn("javobi sifatida saqlanmadi", text)
        self.assertEqual(self.asked[0][0], "Testni qanday boshlayman? a&b")
        buttons = self.buttons()
        link = buttons["👤 Adminga yozish"]
        self.assertTrue(link.startswith(f"https://t.me/user{app.SUPPORT_ID}?text="))
        self.assertEqual(unquote(link.split("?text=")[1]), "Testni qanday boshlayman? a&b")
        self.assertNotIn("&", link)  # savoldagi belgi havolani buzmaydi
        # bitta bosish bitta savol, keyingisi tugma orqali
        self.assertIn("testni boshlang", await self.say(ALI, "yana"))
        await self.tap(ALI, buttons["❓ Yana savol"])
        await self.say(ALI, "ikkinchi")
        self.assertEqual([q for q, _ in self.asked], ["Testni qanday boshlayman? a&b", "ikkinchi"])
        await self.say(ALI, "/help")
        await self.say(ALI, "uchinchi")
        self.assertEqual(len(self.asked), 3)

    async def test_unresolved_goes_to_admin(self):
        await self.join(ALI, "Ali Valiyev")
        self.reply = None
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("aniq javob topa olmadim", await self.say(ALI, "ismimni o'zgartiring"))
        self.assertIn("👤 Adminga yozish", self.buttons())
        # username yo'q yoki olinmadi
        SESSION.stale = True
        await self.say(ALI, app.BTN_HELP)
        await self.say(ALI, "savol")
        self.assertEqual(self.buttons()["👤 Adminga yozish"], f"tg://user?id={app.SUPPORT_ID}")

    async def test_forbidden_admin_button(self):
        """Admin maxfiylik sozlamasi tugmani taqiqlasa ham javobning o'zi yetib boradi."""
        await self.join(ALI, "Ali Valiyev")
        await self.say(ALI, app.BTN_HELP)
        send = SESSION.make_request

        async def refuse(bot, method, timeout=None):
            if isinstance(method, SendMessage) and "https://t.me/" in str(method.reply_markup):
                raise TelegramBadRequest(method=method, message="BUTTON_USER_PRIVACY_RESTRICTED")
            return await send(bot, method, timeout)

        with mock.patch.object(SESSION, "make_request", refuse), self.assertLogs("bot", "WARNING"):
            self.assertIn("🤖", await self.say(ALI, "savol"))
        self.assertEqual(list(self.buttons()), ["❓ Yana savol"])

    async def test_everyone_except_blocked(self):
        # yangi odam: ro'yxatdan o'tish o'rtasida so'raydi, bosqich yo'qolmaydi
        await self.say(ALI, "/start")
        self.assertEqual(self.keys(), [[app.BTN_HELP]])
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("🤖", await self.say(ALI, "Ism qanday yoziladi"))
        self.assertIn("Hali ro'yxatdan o'tmagan", self.asked[-1][1])
        self.assertIn("To'g'rimi", await self.say(ALI, "ali valiyev"))
        await self.say(ALI, app.BTN_HELP)
        await self.tap(ALI, "reg:ok")  # savol yozmasdan tugmani bosdi
        self.assertEqual(self.db.pending(ALI)["name"], "Ali Valiyev")
        # kutayotgan
        self.assertEqual(await self.say(ALI, "salom"), app.WAITING)
        self.assertEqual(self.keys(), [[app.BTN_HELP]])
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("🤖", await self.say(ALI, "Qachon qabul qilishadi"))
        self.assertIn("tasdig'ini kutyapti", self.asked[-1][1])
        # qabul qilingan: ikkala tugma
        await self.tap(ADMIN, f"adm:pok:{ALI}")
        self.assertEqual(self.keys(), [[app.BTN_TESTS, app.BTN_HELP]])
        # bloklangan
        await self.say(ALI, app.BTN_HELP)
        self.db.block(ALI)
        count = len(self.asked)
        for text in (app.BTN_HELP, "savol", "/help"):
            self.assertEqual(await self.say(ALI, text), app.BLOCKED)
        self.assertEqual(await self.tap(ALI, "help:ask"), app.BLOCKED)
        self.assertEqual(len(self.asked), count)

    async def test_during_test(self):
        self.add_test()
        await self.join(ALI, "Ali Valiyev")
        await self.say(ALI, app.BTN_HELP)
        await self.tap(ALI, "go:1")  # test boshlandi: endi yozilgani javob
        self.assertIn("(1/3)", await self.say(ALI, "1a"))
        self.assertIn("vaqti to'xtamaydi", await self.say(ALI, app.BTN_HELP))
        self.assertIn("(2/3)", await self.say(ALI, "2b"))  # savol o'rniga javob yozdi: saqlanadi
        self.assertEqual(self.asked, [])
        await self.say(ALI, app.BTN_HELP)
        before = self.db.active(ALI)["answers"]
        self.assertIn("javobi sifatida saqlanmadi", await self.say(ALI, "3-savolga qanday javob yozaman"))
        self.assertEqual(self.db.active(ALI)["answers"], before)
        self.assertEqual(len(self.asked), 1)
        self.assertIn("(3/3)", await self.say(ALI, "3c"))
        # vaqt tugagan bo'lsa ham javob yozgani odatdagidek ishlaydi
        await self.say(ALI, app.BTN_HELP)
        self.db.con.execute("UPDATE attempts SET deadline=?", (time.time() - 1,))
        self.assertIn("Vaqt tugadi", await self.say(ALI, "1b"))

    async def test_menu_button_leaves_help(self):
        self.add_test()
        await self.join(ALI, "Ali Valiyev")
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("Testni tanlang", await self.say(ALI, app.BTN_TESTS))
        self.assertIn("testni boshlang", await self.say(ALI, "salom"))
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("Salom, Ali", await self.say(ALI, "/start"))
        self.assertIn("testni boshlang", await self.say(ALI, "salom"))
        self.assertEqual(self.asked, [])

    async def test_bad_questions(self):
        await self.join(ALI, "Ali Valiyev")
        await self.say(ALI, app.BTN_HELP)
        self.assertIn("matn qilib", await self.say(ALI, pdf=base.make_pdf("x")))
        self.assertIn("juda uzun", await self.say(ALI, "я" * (app.HELP_LENGTH + 1)))
        self.assertEqual(self.asked, [])
        self.assertIn("🤖", await self.say(ALI, "я" * app.HELP_LENGTH))  # qayta bosish shart emas
        self.reply = "ж<" * 5000
        await self.say(ALI, app.BTN_HELP)
        self.assertLess(len((await self.say(ALI, "savol")).replace("&lt;", "<")), 4096)

    async def test_daily_limit(self):
        await self.join(ALI, "Ali Valiyev")
        await self.join(VALI, "Vali Aliyev")
        for i in range(app.HELP_PER_DAY + 2):
            await self.say(ALI, app.BTN_HELP)
            text = await self.say(ALI, "savol")
            self.assertEqual("🤖" in text, i < app.HELP_PER_DAY)
            self.assertIn("👤 Adminga yozish", self.buttons())
        self.assertEqual(len(self.asked), app.HELP_PER_DAY)
        await self.say(VALI, app.BTN_HELP)
        self.assertIn("🤖", await self.say(VALI, "savol"))  # boshqalarga ta'sir qilmaydi

    async def test_status_has_no_private_data(self):
        self.add_test({1: "A", 2: "mitoxondriya"}, "Birinchi")
        self.db.add_test("Keyingi", "F", {1: "yadro"}, 45, time.time() + 3600, time.time() + 7200)
        ali = 555000111
        await self.join(ali, "Ali Valiyev")
        await self.tap(ali, "go:1")
        await self.say(ali, "2-ribosoma")
        await self.say(ali, app.BTN_HELP)
        await self.say(ali, "qancha vaqt qoldi?")
        status = self.asked[0][1]
        for wanted in ("«Birinchi» testini ishlayapti", "29 daq", "«Keyingi»: hali ochilmagan", "45 daqiqa",
                       "variantli savollar: 1; yoziladigan savollar: 2"):
            self.assertIn(wanted, status)
        for private in ("Ali", "Valiyev", str(ali), "mitoxondriya", "yadro", "ribosoma"):
            self.assertNotIn(private, status)

    async def test_admin_is_not_affected(self):
        for text in (app.BTN_HELP, "/help"):
            self.assertIn("Admin panel", await self.say(ADMIN, text))

    def test_guide_matches_bot(self):
        """Qo'llanmadagi tugma nomlari botdagi bilan bir xil."""
        source = (base.Path(app.__file__)).read_text(encoding="utf-8")
        labels = (app.BTN_TESTS, app.BTN_HELP, "▶️ Boshlash", "🏁 Testni yakunlash", "👤 Adminga yozish", "✅ Ha, to'g'ri",
                  "✏️ Qayta yozish", "💾 Saqlandi", "Hozircha yangi test yo'q", "Bu tugma eskirgan", "PDF yuborilmadi, vaqt boshlanmadi")
        for label in labels:
            self.assertIn(label, assistant.GUIDE)
            self.assertIn(label, source)
        self.assertEqual(app.WARN_BEFORE, 600)  # qo'llanmada «10 daqiqa»

    def test_docker_has_every_module(self):
        root = base.Path(app.__file__).parent
        docker = (root / "Dockerfile").read_text(encoding="utf-8")
        for module in root.glob("*.py"):
            self.assertIn(module.name, docker)


class Gemini(unittest.IsolatedAsyncioTestCase):
    """assistant.ask kompyuterdagi soxta serverga ulanadi."""

    async def asyncSetUp(self):
        self.status, self.body, self.delay, self.requests, self.failing = 200, self.answer("Javob"), 0, [], {}

        async def handle(request):
            self.requests.append((request.path_qs, request.headers.get("x-goog-api-key"), await request.json()))
            if self.delay:
                await base.asyncio.sleep(self.delay)
            for name, status in self.failing.items():
                if name in request.path:
                    return web.json_response({"error": "band"}, status=status)
            if isinstance(self.body, str):
                return web.Response(text=self.body, status=self.status, content_type="application/json")
            return web.json_response(self.body, status=self.status)

        server = web.Application()
        server.router.add_post("/{tail:.*}", handle)
        self.runner = web.AppRunner(server)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        for patcher in (mock.patch.object(assistant, "API", f"http://127.0.0.1:{port}/models/{{}}:generateContent"),
                        mock.patch.dict(os.environ, {"GEMINI_API_KEY": " sir-kalit ", "GEMINI_MODEL": ""})):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        await self.runner.cleanup()

    @staticmethod
    def answer(text, reason="STOP"):
        return {"candidates": [{"finishReason": reason, "content": {"parts": [{"text": "o'ylayman", "thought": True},
                                                                              {"text": text}]}}]}

    async def test_request(self):
        self.assertEqual(await assistant.ask("Qanday?", "Ochiq test yo'q"), "Javob")
        path, key, body = self.requests[0]
        self.assertEqual((path, key), ("/models/gemini-3.5-flash-lite:generateContent", "sir-kalit"))  # kalit URL'da emas
        self.assertIn(assistant.GUIDE, body["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(body["contents"][0]["parts"][0]["text"], f"Hozirgi holat:\nOchiq test yo'q\n\nSAVOL:\nQanday?\n\n{assistant.language('Qanday?')}")
        with mock.patch.dict(os.environ, {"GEMINI_MODEL": "gemini-x"}):
            await assistant.ask("a", "b")
        self.assertIn("gemini-x:", self.requests[1][0])

    def test_language(self):
        for text in ("Как изменить ответ?", "когда начнется тест", "сколько времени осталось", "не могу открыть файл", "тест не открывается"):
            self.assertIn("русском", assistant.language(text), text)
        for text in ("Жавобни қандай ўзгартираман?", "тестни кандай тугатаман", "жавобни каерга ёзаман", "мен ёзсам бўладими"):
            self.assertIn("lotin", assistant.language(text), text)
        for text in ("qanday yozaman?", "answer format?", "36"):
            self.assertIn("savol yozilgan tilda", assistant.language(text), text)

    async def test_cleans_markdown(self):
        self.body = self.answer(" **Yozing:** `1a 2b` \n")
        self.assertEqual(await assistant.ask("a", "b"), "Yozing: 1a 2b")

    async def test_no_answer(self):
        for text in ("BILMAYMAN", "Bilmayman.", "", "  "):
            self.body = self.answer(text)
            self.assertIsNone(await assistant.ask("a", "b"), text)

    async def test_failures(self):
        cases = [(429, {"error": {"message": "quota"}}), (500, "xato"), (400, {}), (200, "json emas"), (200, {}), (200, []),
                 (200, {"promptFeedback": {"blockReason": "SAFETY"}}), (200, {"candidates": []}),
                 (200, self.answer("chala", "MAX_TOKENS")), (200, {"candidates": [{"finishReason": "STOP"}]})]
        for self.status, self.body in cases:
            with self.assertLogs("bot", "WARNING") as logs:
                self.assertIsNone(await assistant.ask("a", "b"), self.body)
            self.assertNotIn("sir-kalit", " ".join(logs.output))

    async def test_busy_model_falls_back(self):
        for busy in (429, 503):
            self.requests.clear()
            self.failing = {"3.5-flash-lite": busy}
            with self.assertLogs("bot", "WARNING"):
                self.assertEqual(await assistant.ask("a", "b"), "Javob")
            self.assertEqual([r[0].split("/")[-1].split(":")[0] for r in self.requests], list(assistant.MODELS))
        # birinchi model bilmasa ham zaxiradan so'raladi, u ham bilmasa adminga
        self.requests.clear()
        self.failing, self.body = {}, self.answer("BILMAYMAN")
        self.assertIsNone(await assistant.ask("a", "b"))
        self.assertEqual(len(self.requests), 2)

    async def test_timeout_and_no_network(self):
        self.delay = 1
        with mock.patch.object(assistant, "TIMEOUT", 0.1), self.assertLogs("bot", "WARNING"):
            self.assertIsNone(await assistant.ask("a", "b"))
        with mock.patch.object(assistant, "API", "http://127.0.0.1:1/{}"), self.assertLogs("bot", "WARNING"):
            self.assertIsNone(await assistant.ask("a", "b"))

    async def test_without_key(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertIsNone(await assistant.ask("a", "b"))
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
