"""Ishga tushirish: python -m unittest discover tests   (Telegram'ga ulanmaydi)"""
import asyncio
import io
import random
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, GetChat, GetFile, SendDocument, SendMessage
from aiogram.types import CallbackQuery, Chat, Document, File, Message, Update, User

import bot as app
from answers import (
    AnswerError, Incomplete, alternatives, is_correct, looks_like_key, parse_answers, parse_key, parse_typed, pdf_text,
    ranges, read_fix, read_key, read_student,
)
from db import DB
from names import BadName, clean_name

ADMIN, ALI, VALI = 1, 2, 3


def at(hours, minutes=0, days=0):
    """2027-01-05 dagi Toshkent vaqti."""
    return (datetime(2027, 1, 5, tzinfo=app.TASHKENT) + timedelta(days=days, hours=hours, minutes=minutes)).timestamp()


def clock_at(ts):
    return mock.patch.object(app.time, "time", return_value=ts)


def make_pdf(*lines):
    stream = "BT /F1 12 Tf 50 750 Td " + " ".join(f"({l}) Tj 0 -20 Td" for l in lines) + " ET"
    objs = [
        "<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R"
        "/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{o}endobj\n"
    xref = len(out)
    out += "xref\n0 6\n0000000000 65535 f \n" + "".join(f"{o:010} 00000 n \n" for o in offsets)
    return (out + f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF").encode()


class Parsing(unittest.TestCase):
    def test_formats(self):
        want = {1: "A", 2: "B", 3: "C"}
        for text in ["1-A 2-B 3-C", "1a2b3c", "abc", "a b c", "1) a, 2) b, 3) c", "1.A\n2.B\n3.C",
                     "1 2 3\nA B C", "Savol 1 2 3\nJavob A B C", "1\n2\n3\nA\nB\nC", "1-А 2-В 3-С",
                     "Biologiya 2026 5-sinf\nJavoblar kaliti\n1. A 2. B\n3. C"]:
            self.assertEqual(parse_answers(text), want, text)

    def test_rejects_ambiguous(self):
        for text in ["salom", "1a 1b", "1 2 3 A B", "", "1. Hujayra nima A) x B) y"]:
            with self.assertRaises(AnswerError, msg=text):
                parse_answers(text)
        with self.assertRaises(AnswerError):
            parse_key("1a 3b")

    def test_typed(self):
        want = {1: "A", 2: "B", 3: "C"}
        for text in ["1a 2b 3c", "1a2b3c", "abc", "A, B, C", "1-a,2-b;3-c", "1) a 2) b 3) c", "1 a 2 b 3 c",
                     "1 2 3\nA B C", "Javoblar: 1a 2b 3c", "1️⃣a 2️⃣b 3️⃣c", "1=a 2:b 3–c", "3c 1a 2b 1a"]:
            self.assertEqual(parse_typed(text), want, text)
        # hech narsa jim tashlab ketilmaydi
        for text in ["a1 b2", "1a 2x", "1a 2", "1а 2б", "1a 1b", "1ab", "0a", "301a", "9" * 5000 + "a", "1 2 a",
                     "rahmat", "1a rahmat", "", "/abc", "a" * 301, "²a", "1a <b>"]:
            with self.assertRaises(AnswerError, msg=text[:20]):
                parse_typed(text)
        with self.assertRaises(AnswerError):
            parse_key("A1 B2 C3")

    def test_pdf(self):
        self.assertEqual(parse_key(pdf_text(make_pdf("Kalit", "1-A 2-B", "3-C"))),
                         {1: "A", 2: "B", 3: "C"})


class Mixed(unittest.TestCase):
    KEY = {1: "A", 2: "B", 3: "mitoxondriya / mitoxondriyalar", 4: "46"}

    def test_key(self):
        for text in ("1-A 2-B\n3-mitoxondriya/mitoxondriyalar\n4-46", "1a 2b\n3) mitoxondriya / mitoxondriyalar\n4) 46",
                     "1-A 2-B 3-mitoxondriya/mitoxondriyalar 4-46", "1a2b\n3. mitoxondriya/ mitoxondriyalar;4: 46",
                     "4-46\n1-а\n2-в\n3 mitoxondriya/mitoxondriyalar"):
            self.assertEqual(read_key(text, True), (self.KEY, []), text)
        for text in ("Biologiya 5-sinf\nJavoblar kaliti\n1-A 2-B\n3-mitoxondriya/mitoxondriyalar\n4-46",
                     "5-sinf\n1. A\n2. B\n3. mitoxondriya / mitoxondriyalar\n4. 46",
                     "Javoblar: 1-A 3-mitoxondriya/mitoxondriyalar\n2-B 4-46"):
            self.assertEqual(read_key(text, False), (self.KEY, []), text)
        self.assertEqual(read_key("1-A 2-B\nYopiq test\n3-yadro", False), ({1: "A", 2: "B", 3: "yadro"}, ["Yopiq test"]))
        # faqat variantli kalitga begona qator ta'sir qilmaydi
        self.assertEqual(read_key("5-sinf\n1-A 2-B 3-C", False)[0], {1: "A", 2: "B", 3: "C"})
        self.assertEqual(read_key("1-A 2-B 3-C\n2-dekabr", False), ({1: "A", 2: "B", 3: "C"}, ["2-dekabr"]))
        self.assertEqual(read_key("1-a/b 2-3/4 3-3 / 4", True)[0], {1: "A / B", 2: "3/4", 3: "3 / 4"})
        self.assertEqual(read_key("1-daqiqada 60-80 marta\n2-yadro", True)[0], {1: "daqiqada 60-80 marta", 2: "yadro"})
        for text, typed in (("1-A\n3-yadro", True), ("1-A\n3-yadro", False), ("1-A 2-B\n1-yadro\n4-x", False), ("salom", True),
                            ("1a 2x", True), ("1-A\n2-/", True), ("1-A\n2-" + "x" * 101, True),
                            ("1. Hujayra nima\nA) x B) y\n2. Yadro nima\nA) x B) y", False)):
            with self.assertRaises(AnswerError, msg=text):
                read_key(text, typed)

    LETTER_KEYS = [
        "1-A 2-B 3-C 4-D", "1a2b3c4d", "abcd", "a b c d", "A,B,C,D", "1.A\n2.B\n3.C\n4.D", "1) A\n2) B\n3) C\n4) D",
        "1=A;2=B;3=C;4=D", "1 - a, 2 - b, 3 - c, 4 - d", "1:A 2:B 3:C 4:D", "1 A\n2 B\n3 C\n4 D", "1 2 3 4\nA B C D",
        "1\nA\n2\nB\n3\nC\n4\nD", "A\nB\nC\nD", "1-А 2-В 3-С 4-Д", "Javoblar: 1-a 2-b 3-c 4-d",
        "Javoblar kaliti\n1-A\n2-B\n3-C\n4-D", "Test javoblari\n1-A\n2-B\n3-C\n4-D",
        "Biologiya test kaliti:\n1a 2b 3c 4d", "1-savol A\n2-savol B\n3-savol C\n4-savol D",
        "1-savol: A\n2-savol: B\n3-savol: C\n4-savol: D", "1. Javob: A\n2. Javob: B\n3. Javob: C\n4. Javob: D",
        "№1 A\n№2 B\n№3 C\n№4 D", "1)A) \n2)B)\n3)C)\n4)D)", "1-A) 2-B) 3-C) 4-D)", "(1) A (2) B (3) C (4) D",
        "1_A 2_B 3_C 4_D", "1/A 2/B 3/C 4/D", "1→A 2→B 3→C 4→D", "1|A\n2|B\n3|C\n4|D", "1\tA\n2\tB\n3\tC\n4\tD",
        "1-4 ABCD", "1-4: abcd", "✅ 1-A\n✅ 2-B\n✅ 3-C\n✅ 4-D", "1️⃣A 2️⃣B 3️⃣C 4️⃣D", "1-A.\n2-B.\n3-C.\n4-D.",
        "1-«A» 2-«B» 3-«C» 4-«D»", "1- A variant\n2- B variant\n3- C variant\n4- D variant", "1-A, 2-B, 3-C va 4-D",
        "• 1-A\n• 2-B\n• 3-C\n• 4-D", "A1 B2 C3 D4", "1--A 2--B 3--C 4--D",
    ]
    MIXED_KEYS = [
        "1-A 2-B\n3-yadro\n4-46", "1a 2b 3-yadro 4-46", "ab\n3-yadro\n4-46", "1-2: AB\n3-yadro\n4-46",
        "1 A\n2 B\n3 yadro\n4 46", "1. A\n2. B\n3. yadro\n4. 46", "1)a 2)b 3)yadro 4)46",
        "Javoblar:\n1-A 2-B\n3-yadro\n4-46", "Yopiq test\n1-A 2-B\nOchiq test\n3-yadro\n4-46",
        "1-savol A\n2-savol B\n3-savol yadro\n4-savol 46", "3-yadro\n4-46\n1-A\n2-B", "1-A; 2-B; 3-yadro; 4-46",
        "1-A, 2-B, 3-yadro, 4-46", "1=A\n2=B\n3=yadro\n4=46", "1\nA\n2\nB\n3\nyadro\n4\n46",
        "1. Javob: A\n2. Javob: B\n3. Javob: yadro\n4. Javob: 46", "1|A\n2|B\n3|yadro\n4|46",
        "1\tA\n2\tB\n3\tyadro\n4\t46", "№1 A\n№2 B\n№3 yadro\n№4 46", "1-A\n2-B\n\n3-yadro.\n4-46.",
        "1 - A\n2 - B\n3 - yadro\n4 - 46", "✅1-A\n✅2-B\n✅3-yadro\n✅4-46", "1→A\n2→B\n3→yadro\n4→46",
        "1-A 2-B 3-\"yadro\" 4-\"46\"", "Kalit\n1-A\n2-B\n3-yadro\n4-46\nOmad!",
    ]

    def test_teacher_can_write_key_in_any_form(self):
        for want, sheets in (({1: "A", 2: "B", 3: "C", 4: "D"}, self.LETTER_KEYS),
                             ({1: "A", 2: "B", 3: "yadro", 4: "46"}, self.MIXED_KEYS)):
            for sheet in sheets:
                for typed in (True, False):
                    key, _ = read_key(sheet, typed)
                    self.assertEqual({n: v.strip('."') for n, v in key.items()}, want, (typed, sheet))
        self.assertEqual(read_key("A\nB\nyadro\n46", True)[0], {1: "A", 2: "B", 3: "yadro", 4: "46"})
        self.assertEqual(read_student("1-46, 3-3.5, 4) 9:3:3:1", {1: "46", 2: "A", 3: "3.5", 4: "9:3:3:1"}),
                         ({1: "46", 3: "3.5", 4: "9:3:3:1"}, []))
        for line in ("1 ........ A\n2 ........ 46", "1 ……… A\n2 ……… 46", "1 ------ A\n2 ------ 46", "1._____A\n2._____46"):
            self.assertEqual(read_key(line, True)[0], {1: "A", 2: "46"}, line)
        self.assertEqual(read_key("1-A\n2 - -3\n3 - 3-5", True)[0], {1: "A", 2: "-3", 3: "3-5"})
        self.assertEqual(read_key("1: yadro, 2: A, 3: 46, 4: qon tomir", True)[0], {1: "yadro", 2: "A", 3: "46", 4: "qon tomir"})
        self.assertEqual(read_key("1:yadro 2:46 3=A", True)[0], {1: "yadro", 2: "46", 3: "A"})
        self.assertEqual(read_key("1-A\n2-nisbat 3:1\n3-nisbat 9:3:3:1\n4: nisbat 9:3:3:1", True)[0],
                         {1: "A", 2: "nisbat 3:1", 3: "nisbat 9:3:3:1", 4: "nisbat 9:3:3:1"})
        # variant matni bilan yozilgan kalit
        self.assertEqual(read_key("1. A) Yadro\n2. B) Hujayra", True)[0], {1: "A", 2: "B"})
        self.assertEqual(read_key("1-A\n2-a) yadro b) ribosoma\n3-B vitamini\n4-A+", True)[0],
                         {1: "A", 2: "a) yadro b) ribosoma", 3: "B vitamini", 4: "A+"})
        self.assertEqual(read_key("1-5 ABCDE 6-7 AB\n8-yadro", False)[0],
                         {**dict(enumerate("ABCDEAB", 1)), 8: "yadro"})
        # jim tushib qolmaydi
        self.assertEqual(read_key("1-A\n2-B\nYopiq qism\n3-yadro\nOmad", True)[1], ["Yopiq qism", "Omad"])
        for sheet in ("1-5: ABCD", "1-A 2-B\n1-yadro"):
            with self.assertRaises(AnswerError, msg=sheet):
                read_key(sheet, True)
        for typed in (True, False):
            with self.assertRaises(Incomplete) as e:
                read_key("1-A\n2-B\n4-yadro\n5-46", typed)
            self.assertEqual((e.exception.key, e.exception.missing), ({1: "A", 2: "B", 4: "yadro", 5: "46"}, [3]))

    def test_tables_with_side_by_side_columns(self):
        rnd = random.Random(5)
        words = ["mitoxondriya", "46", "yadro / nukleus", "ichki membrana", "2n=46", "3.5", "DNK", "10-12", "qon 3 xil"]
        for _ in range(500):
            columns, rows = rnd.randint(2, 4), rnd.randint(4, 15)
            total = columns * rows - rnd.randint(0, rows - 3)  # oxirgi ustun to'lmagan bo'lishi mumkin
            first_written = rnd.randint(1, total)
            want = {n: rnd.choice("ABCDE") if n < first_written else rnd.choice(words) for n in range(1, total + 1)}
            sep = rnd.choice([" ", "-", ". ", ") "])
            table = "\n".join(" ".join(f"{n}{sep}{want[n]}" for n in range(row, total + 1, rows)) for row in range(1, rows + 1))
            self.assertEqual(read_key("Javoblar kaliti\n" + table, False), (want, []), table)

    def test_fix(self):
        self.assertEqual(read_fix("5-b"), {5: "B"})
        self.assertEqual(read_fix("36-yadro/nukleus\n37) 46"), {36: "yadro / nukleus", 37: "46"})
        for text in ("salom", "", "5", "5-b\nsalom", "5-a 5-b"):
            with self.assertRaises(AnswerError, msg=text):
                read_fix(text)

    def test_question_file_is_not_a_key(self):
        self.assertTrue(looks_like_key("1-A 2-B\n3-yadro\n4-46"))
        self.assertTrue(looks_like_key("1-A 2-B 3-C"))
        for text in ("1. Hujayra nima\nA) x B) y\n2. Yadro nima\nA) x B) y",
                     "1. Energiya ishlab chiqaruvchi organoid nomini yozing\n2. Odamda nechta xromosoma bor?"):
            self.assertFalse(looks_like_key(text), text)

    def test_student(self):
        clean = (("1a 2b\n3-Mitoxondriya\n4-46", {1: "A", 2: "B", 3: "Mitoxondriya", 4: "46"}),
                 ("1a 3-ichki membrana 4-46", {1: "A", 3: "ichki membrana", 4: "46"}), ("3 yadro", {3: "yadro"}),
                 ("4-46 ta", {4: "46 ta"}), ("ab", {1: "A", 2: "B"}), ("3-b", {3: "B"}), ("4 46", {4: "46"}),
                 ("4) -5", {4: "-5"}), ("4--5", {4: "-5"}), ("4) 3.5", {4: "3.5"}), ("3-B vitamini", {3: "B vitamini"}),
                 ("1-savol: a\n3-savol: yadro", {1: "A", 3: "yadro"}), ("1-2: ab\n3. Javob: yadro", {1: "A", 2: "B", 3: "yadro"}),
                 ("1-a) 2-(b)", {1: "A", 2: "B"}), ("a\nb\nyadro\n46", {1: "A", 2: "B", 3: "yadro", 4: "46"}),
                 ("ab\nyadro\n46 ta", {1: "A", 2: "B", 3: "yadro", 4: "46 ta"}), ("3yadro", {3: "yadro"}),
                 ("Assalomu alaykum ustoz!\n1a 2b\n3-yadro\nRahmat!", {1: "A", 2: "B", 3: "yadro"}),
                 ("javoblarim: 1a 2b 3-yadro, 4-46 rahmat ustoz", {1: "A", 2: "B", 3: "yadro", 4: "46"}),
                 ("1-a hujayra\n2-b DNK", {1: "A", 2: "B"}), ("a1 b2", {1: "A", 2: "B"}))
        for text, want in clean:
            self.assertEqual(read_student(text, self.KEY), (want, []), text)
        # tushunarlisi saqlanadi, qolgani aytiladi
        for text, want, problem in (("1a\nyadro", {1: "A"}, "«yadro»"), ("1a 2x\n4-46", {4: "46"}, "1-savol variantli"),
                                    ("1a\n2-x", {1: "A"}, "2-savol variantli"), ("1a\n9-b", {1: "A"}, "9-savol yo'q"),
                                    ("1a\n2-b yoki c", {1: "A"}, "2-savol variantli"), ("1a\n3-x\n3-y", {1: "A"}, "ikki xil"),
                                    ("1a\n3-" + "x" * 101, {1: "A"}, "uzun")):
            given, problems = read_student(text, self.KEY)
            self.assertEqual((given, len(problems)), (want, 1), text)
            self.assertIn(problem, problems[0])
        for text in ("mitoxondriya", "abcd", "a", "1-yadro", "5-yadro", "3-x\n3-y", "3-", "3-" + "x" * 101, "", "0-x", "46",
                     "salom", "rahmat", "1-4: abc"):
            with self.assertRaises(AnswerError, msg=text):
                read_student(text, self.KEY)

    def test_student_can_write_in_any_form(self):
        for key, sheets in (({1: "A", 2: "B", 3: "C", 4: "D"}, self.LETTER_KEYS),
                            ({1: "A", 2: "B", 3: "yadro", 4: "46"}, self.MIXED_KEYS)):
            for sheet in sheets:
                given, _ = read_student(sheet, key)
                self.assertEqual([n for n in key if not is_correct(key[n], given.get(n))], [], sheet)

    def check_strange_input(self, part):
        """Bitta o'quvchining g'alati xabari botni hamma uchun qotirib qo'ymasligi kerak."""
        key = {n: "A" if n <= 35 else "yadro" for n in range(1, 46)}
        pieces = ["a", "1", " ", "-", ")", "(", ".", ",", "|", "/", "'", "\n", "1-5 ", "a ", "1a", "36-", "1 javob ", "savol ", "va ", "№", "_*",
                  "1-5:abcde ", ". ", "- ", "x", "ta ", "rahmat ", "1\na\n", "\t"]
        for first in pieces[part::4]:
            for second in pieces:
                text = (first + second * 4000)[:4095] + "!"
                begin = time.perf_counter()
                for read in (lambda: read_student(text, key), lambda: read_key(text, True), lambda: read_key(text, False),
                             lambda: is_correct("yadro", text[:100])):
                    try:
                        read()
                    except AnswerError:
                        pass
                self.assertLess(time.perf_counter() - begin, 1.5, (first, second))

    def test_strange_input_is_fast_1(self):  # 4 qism: parallel yurgizish uchun
        self.check_strange_input(0)

    def test_strange_input_is_fast_2(self):
        self.check_strange_input(1)

    def test_strange_input_is_fast_3(self):
        self.check_strange_input(2)

    def test_strange_input_is_fast_4(self):
        self.check_strange_input(3)

    def test_word_key(self):
        def docx(body):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                                f"<w:body>{body}</w:body></w:document>")
            return out.getvalue()
        p = lambda text: f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
        row = lambda *cells: "<w:tr>" + "".join(f"<w:tc>{p(x)}</w:tc>" for x in cells) + "</w:tr>"
        want = {1: "A", 2: "B", 3: "yadro", 4: "46"}
        for body in (p("Javoblar kaliti") + p("1-A 2-B") + p("3-yadro") + p("4-46"),
                     p("Kalit") + p("A") + p("B") + p("yadro") + p("46"),  # Word'ning avtomatik raqamli ro'yxati
                     "<w:tbl>" + row("T/r", "Javob") + row("1", "A") + row("2", "B") + row("3", "yadro") + row("4", "46") + "</w:tbl>"):
            self.assertEqual(read_key(*app.file_text("kalit.docx", docx(body)))[0], want, body)
        self.assertEqual(read_key(*app.file_text("kalit.txt", "1-A\n2-B\n3-yadro\n4-46".encode("utf-8-sig")))[0], want)

    def test_compare(self):
        for key, given in (("mitoxondriya", " MITOXONDRIYA. "), ("o'simlik", "Oʻsimlik"), ("2n=46", "2n = 46"),
                           ("3.5", "3,5"), ("A / B", "B"), ("yadro / nukleus", "Nukleus"), ("ichki membrana", "ichki  membrana"),
                           ("3/4", "3 / 4"), ("yadro", "yаdrо"),
                           ("o'simlik", "osimlik"), ("o´simlik", "o'simlik"), ("to'g'ri", "tog’ri"), ("qon-tomir", "Qon tomir"),
                           ("50%", "50 %"), ("46", "46 ta"), ("46 ta", "46"), ("CO2", "co₂"), ("10^2", "10²"), ("DNK", "ДНК"),
                           ("mitoxondriya", "Митохондрия"), ("o'simlik", "ўсимлик"), ("yadro", "«yadro»"), ("-5", "−5"),
                           ("yadro", "javob: yadro"), ("yadro", "Javob yadro"), ("bd", "b, d"), ("A,C", "ac"),
                           ("1-b,2-a", "1b 2a"), ("javob reaksiyasi", "Javob reaksiyasi"), ("+", "+")):
            self.assertTrue(is_correct(key, given), (key, given))
        for key, given in (("yadro / nukleus", "yadro / nukleus"), ("46", "4"), ("46", None), ("3/4", "3"), ("A", "B"),
                           ("10²", "102"), ("yadro", "yadrocha"), ("5", "-5"), ("-5", "5"),
                           ("10-12", "1012"), ("10-12", "10 12"), ("2n+1", "2n-1"), ("2n-1", "2n1"), ("3.5", "35"),
                           ("yadro", "yadrro"), ("yadro", "."), ("yadro", "javob"), ("46", "46 kun"), ("bd", "db"),
                           ("1-b,2-a", "1a 2b"), ("yadro, nukleus", "yadro")):
            self.assertFalse(is_correct(key, given), (key, given))
        self.assertEqual(alternatives("a/ /b,"), ["a", "b"])
        self.assertEqual(alternatives("yadro yoki nukleus"), ["yadro", "nukleus"])

    def test_layouts(self):
        self.assertEqual(read_key("1-A\n2-qizil\n qon tanachasi\n3-B", False),
                         ({1: "A", 2: "qizil qon tanachasi", 3: "B"}, []))
        self.assertEqual(read_key("1 A\n2 yadro\n3 46", False), ({1: "A", 2: "yadro", 3: "46"}, []))
        self.assertEqual(read_key("1 2 3\nA B C", False)[0], {1: "A", 2: "B", 3: "C"})
        self.assertEqual(read_key("1-A\n2--5", True)[0], {1: "A", 2: "-5"})
        key = {1: "A", 2: "F", 3: "yadro", 4: "48", 5: "40-50"}
        self.assertEqual(read_student("1a 2f 3-x 4-48", key)[0], {1: "A", 2: "f", 3: "x", 4: "48"})
        self.assertEqual(read_student("2-x 4-48", key)[0], {2: "x", 4: "48"})
        with self.assertRaises(AnswerError):
            read_student("4 5\nx y", key)

    def test_grading_matches_independent_count(self):
        """Aralash testlar: har bir savolning to'g'ri yoki xatoligi oldindan ma'lum."""
        rnd = random.Random(11)
        words = ["mitoxondriya", "o'simlik", "qon-tomir", "ichki membrana", "46", "-5", "3.5", "2n=46", "10-12", "50%", "DNK"]
        same = [str, str.upper, str.lower, lambda w: w.replace("'", ""), lambda w: w.replace("'", "’"), lambda w: w + ".",
                lambda w: w.replace("=", " = ")]
        forms = ["{n}-{r}", "{n}) {r}", "{n}. {r}", "{n}: {r}", "{n} = {r}", "{n}-savol: {r}", "{n}. Javob: {r}", "№{n}. {r}",
                 "✅ {n}-{r}", "{n} → {r}", "{n}|{r}", "({n}) {r}", "• {n}) {r};", "| {n} | {r} |", "{n}\n{r}"]
        for _ in range(3000):
            total = rnd.randint(2, 12)
            kinds = [rnd.random() < 0.5 for _ in range(total)]
            right = [rnd.choice("ABCDE") if k else rnd.choice(words) for k in kinds]
            form = rnd.choice(forms)
            sheet = rnd.choice(["", "Javoblar kaliti\n", "5-sinf biologiya\n"]) + "\n".join(
                form.format(n=n, r=r) for n, r in enumerate(right, 1))
            typed = rnd.random() < 0.5
            key, skipped = read_key(sheet, typed)
            self.assertEqual((list(key.values()), skipped), (right, []), sheet)
            lines, want = [], {}
            for n, (r, k) in enumerate(zip(right, kinds), 1):
                roll = rnd.random()
                if roll < 0.2:
                    want[n] = False  # javobsiz
                    continue
                want[n] = roll < 0.6
                if want[n]:
                    answer = rnd.choice(same)(r) if not k else rnd.choice([str.lower, str.upper])(r)
                else:
                    answer = rnd.choice([w for w in ("ABCDE" if k else words) if w != r])
                lines.append(f"{n}{rnd.choice(['-', ') ', '. ', ' - '])}{answer}")
            rnd.shuffle(lines)
            if lines:
                given, _ = read_student("\n".join(lines), key)
                self.assertEqual({n: is_correct(key[n], given.get(n)) for n in key}, want, (sheet, lines))
        self.assertEqual(ranges([1, 2, 3, 5, 7, 8]), "1–3, 5, 7–8")


class Names(unittest.TestCase):
    def test_accepts(self):
        for text, want in {
            "ali  VALIYEV": "Ali Valiyev", "Gʻani Oʻktamov": "G'ani O'ktamov", "Li Em": "Li Em",
            "Aziz Eshchanov": "Aziz Eshchanov", "Muhammadjon Norqo'chqorov": "Muhammadjon Norqo'chqorov",
            "Ali Valiyev Karim O'G'LI": "Ali Valiyev Karim o'g'li", "Анна-Мария Ким": "Анна-Мария Ким",
            "Шаҳзод Ўктамов": "Шаҳзод Ўктамов", "Abdurrahmon Toshxo'jayev": "Abdurrahmon Toshxo'jayev",
            "Islom Islomov": "Islom Islomov", "Sa'dulla Ma'rufov": "Sa'dulla Ma'rufov",
        }.items():
            self.assertEqual(clean_name(text), want)

    def test_rejects(self):
        for text in ["", "Ali", "Ali qizi", "Ali 123", "Ali Valiyev!", "Ali 😀", "asdf qwer", "Ali Vvvaliyev",
                     "Ali Bcdfg", "Ali V", "Ali Ali", "Ali Vаliyev", "ism familiya", "Salom bot",
                     "Ali Asdfghj", "a b c d e", "/start ali", "Ali <b>", "Ali Valiyev Karim Olim Salim"]:
            with self.assertRaises(BadName, msg=text):
                clean_name(text)


class Railway(unittest.TestCase):
    def test_db_path(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(Path(app.db_path()), app.BASE / "bot.db")
        with mock.patch.dict("os.environ", {"RAILWAY_PROJECT_ID": "x"}, clear=True):
            with self.assertRaises(SystemExit):  # Volume'siz ma'lumot yo'qoladi
                app.db_path()
        env = {"RAILWAY_PROJECT_ID": "x", "RAILWAY_VOLUME_MOUNT_PATH": "/data"}
        with mock.patch.dict("os.environ", env, clear=True):
            self.assertEqual(Path(app.db_path()), Path("/data/bot.db"))


class Windows(unittest.TestCase):
    def test_parse(self):
        for text in ("19:00-21:00", " 19.00 21.00 ", "19:00 – 21:00", "19:00—21:00", "19:00 dan 21:00 gacha", "19-21",
                     "19 dan 21 gacha", "soat 19:00 dan 21:00 gacha",
                     "19:00\n21:00"):
            self.assertEqual(app.parse_window(text), (1140, 1260), text)
        self.assertEqual(app.parse_window("7:05-24:00"), (425, 0))
        for text in (None, "", "19:00", "25-26", "25:00-26:00", "19:60-21:00", "19:00-19:00", "00:00-24:00", "24:00-01:00",
                     "19:0021:00", "abc", "19:00-21:00-22:00", "-19:00-21:00"):
            self.assertIsNone(app.parse_window(text), text)

    def test_day_window(self):
        self.assertEqual(app.day_window(date(2027, 1, 5), 1140, 1260), (at(19), at(21)))
        self.assertEqual(app.day_window(date(2027, 2, 1), 1140, 1260), (at(19, days=27), at(21, days=27)))
        # yarim tundan o'tadigan oraliq ertasi kuni yopiladi
        self.assertEqual(app.window_minutes(1380, 60), 120)
        self.assertEqual(app.day_window(date(2027, 1, 5), 1380, 60), (at(23), at(25)))
        self.assertEqual(app.day_window(date(2027, 1, 5), 1140, 0), (at(19), at(24)))

    def test_parse_date(self):
        today = date(2027, 1, 10)
        for text, want in (("25.01", date(2027, 1, 25)), (" 25/1 ", date(2027, 1, 25)), ("25.01.", date(2027, 1, 25)),
                           ("25.01.2027", date(2027, 1, 25)), ("25.01.27", date(2027, 1, 25)), ("10.01", today),
                           ("Bugun", today), ("ertaga", date(2027, 1, 11)), ("31.12", date(2027, 12, 31)),
                           ("09.01", date(2027, 1, 9)),  # o'tgan kun kelasi yilga surilmaydi
                           ("09.01.2028", date(2028, 1, 9))):
            self.assertEqual(app.parse_date(text, today), want, text)
        for text in (None, "", "abc", "25", "31.02", "29.02.2027", "00.01", "25.13", "25.01.0000", "25.01 19:00", "1.2.3.4",
                     "-5.01", "19:00-21:00", "99.99.9999"):
            self.assertIsNone(app.parse_date(text, today), text)
        # yil almashishi
        self.assertEqual(app.parse_date("10.01", date(2027, 12, 20)), date(2028, 1, 10))
        self.assertEqual(app.parse_date("19.12", date(2027, 12, 20)), date(2027, 12, 19))
        self.assertEqual(app.parse_date("29.02", date(2027, 12, 20)), date(2028, 2, 29))

    def test_day_names(self):
        self.assertEqual([app.day(at(19, days=d), at(12)) for d in (0, 1, 2, -1, 360)],
                         ["bugun", "ertaga", "07.01", "04.01", "31.12"])
        self.assertEqual(app.day(at(19, days=-10), at(12)), "26.12.2026")
        self.assertEqual(app.full_date(date(2027, 1, 25)), "25.01.2027, dushanba")

    def test_old_database_is_upgraded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "old.db")
            con = sqlite3.connect(path)
            con.executescript("""
                CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE tests(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, file_id TEXT NOT NULL,
                    key TEXT NOT NULL, minutes INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open');
                CREATE TABLE attempts(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                    test_id INTEGER NOT NULL, started REAL NOT NULL, deadline REAL NOT NULL,
                    answers TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'active', ended REAL,
                    score INTEGER, UNIQUE(user_id, test_id));
                INSERT INTO users VALUES(2,'Ali Valiyev');
                INSERT INTO tests(title,file_id,key,minutes) VALUES('Eski','F','{"1":"A"}',30);
                INSERT INTO attempts(user_id,test_id,started,deadline) VALUES(2,1,0,99);""")
            con.close()
            for _ in range(2):  # ikkinchi ochilishda ham xato bermaydi
                db = DB(path)
                self.assertEqual((db.test(1)["title"], db.test(1)["closes"], db.active(2)["warned"]), ("Eski", None, 0))
                self.assertEqual(app.phase(db.test(1), at(12)), "open")
                self.assertEqual(db.to_announce(at(12)) + db.to_close(at(12)), [])
                db.con.close()


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent, self.file, self.fail_docs, self.stale = [], b"", False, False

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, GetFile):
            return File(file_id="k", file_unique_id="k", file_path="k.pdf")
        if isinstance(method, GetChat):
            if self.stale:
                raise TelegramBadRequest(method=method, message="chat not found")
            return Chat(id=method.chat_id, type="private", first_name="<Tg>", username=f"user{method.chat_id}")
        if isinstance(method, SendDocument) and self.fail_docs:
            raise RuntimeError("tarmoq")
        if isinstance(method, AnswerCallbackQuery):
            if self.stale:
                raise TelegramBadRequest(method=method, message="query is too old")
            return True
        return Message(message_id=1, date=datetime.now(), chat=Chat(id=1, type="private"))

    async def stream_content(self, *a, **k):
        yield self.file

    async def close(self):
        pass


SESSION = FakeSession()
BOT = Bot("1:x", session=SESSION, default=DefaultBotProperties(parse_mode="HTML"))
DISPATCHER = app.build_dispatcher(DB(":memory:"), {ADMIN})


class Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = DISPATCHER["db"] = DB(":memory:")
        DISPATCHER.fsm.storage.storage.clear()
        SESSION.sent.clear()
        SESSION.fail_docs = SESSION.stale = False

    async def feed(self, **kw):
        SESSION.sent.clear()
        await DISPATCHER.feed_update(BOT, Update(update_id=1, **kw))
        return " ".join(getattr(m, "text", None) or "" for m in SESSION.sent)

    async def say(self, uid, text=None, pdf=None):
        doc = None
        if pdf:
            SESSION.file = pdf
            doc = Document(file_id="F", file_unique_id="F", file_name="t.pdf", mime_type="application/pdf")
        return await self.feed(message=Message(
            message_id=1, date=datetime.now(), chat=Chat(id=uid, type="private"),
            from_user=User(id=uid, is_bot=False, first_name="x"), text=text, document=doc))

    async def tap(self, uid, data):
        return await self.feed(callback_query=CallbackQuery(
            id="1", chat_instance="1", data=data, from_user=User(id=uid, is_bot=False, first_name="x")))

    async def pick_day(self, now, days=0):
        return await self.tap(ADMIN, f"adm:day:{app.local_date(now) + timedelta(days=days):%d.%m.%Y}")

    async def to_date_step(self):
        """Yangi testning sana so'raladigan qadamigacha."""
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, "Hujayra <1>")
        await self.say(ADMIN, pdf=make_pdf("savollar"))
        return await self.say(ADMIN, "1-A 2-B 3-C")

    async def create_test(self):
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, "Hujayra <1>")
        await self.say(ADMIN, pdf=make_pdf("savollar"))
        text = await self.say(ADMIN, pdf=make_pdf("1-A 2-B 3-C"))
        self.assertIn("3 ta javob", text)
        self.assertIn("4/6", text)  # tushunarli kalitdan keyin darhol sana so'raladi
        self.assertIn("Sana tushunarsiz", await self.say(ADMIN, "abc"))
        now = time.time()  # hozir ochiladigan oraliq
        self.assertIn("5/6", await self.pick_day(now))
        self.assertIn("Vaqt tushunarsiz", await self.say(ADMIN, "60"))
        self.assertIn("6/6", await self.say(ADMIN, f"{app.hour(now)}-{app.hour(now + 7200)}"))
        self.assertIn("120 gacha", await self.say(ADMIN, "121"))
        self.assertIn("darhol ochiladi", await self.say(ADMIN, "30"))
        await self.tap(ADMIN, "adm:save")
        self.assertEqual(self.db.test(1)["minutes"], 30)

    async def join(self, uid, name):
        await self.say(uid, "/start")
        await self.say(uid, name)
        await self.tap(uid, "reg:ok")
        await self.tap(ADMIN, f"adm:pok:{uid}")

    async def test_full_flow(self):
        await self.create_test()
        self.assertIn("/start", await self.say(ALI, app.BTN_TESTS))
        await self.say(ALI, "/start")
        self.assertIn("to'liq", await self.say(ALI, "Ali"))
        self.assertIn("to'g'rimi", (await self.say(ALI, "ali ganiyev")).lower())
        self.assertIsNone(self.db.user(ALI))  # tasdiqlanmaguncha saqlanmaydi
        await self.tap(ALI, "reg:edit")
        await self.say(ALI, "ali g'aniyev")
        await self.tap(ALI, "reg:ok")
        self.assertIsNone(self.db.user(ALI))  # admin tasdiqlamaguncha qabul qilinmaydi
        await self.tap(ADMIN, f"adm:pok:{ALI}")
        self.assertEqual(self.db.user(ALI)["name"], "Ali G'aniyev")
        await self.tap(ALI, "test:1")
        self.assertIn("Vaqt boshlandi", await self.tap(ALI, "go:1"))
        # savollar PDF'ini uzatib va saqlab bo'lmaydi
        self.assertEqual([m.protect_content for m in SESSION.sent if isinstance(m, SendDocument)], [True])
        a = self.db.active(ALI)
        self.assertAlmostEqual(a["deadline"] - time.time(), 1800, delta=5)
        self.assertIn("saqlanmadi", await self.say(ALI, "4a"))
        self.assertIn("(2/3)", await self.say(ALI, "1a 2c"))
        self.assertIn("(3/3)", await self.say(ALI, "3c"))
        # yakunlashdan oldin natija aytilmaydi
        self.assertNotIn("✅ To'g'ri:", await self.say(ALI, "2c"))
        text = await self.tap(ALI, "end:1")
        self.assertIn("yakunlandi", text)
        self.assertIn("To'g'ri: <b>2</b>\n❌ Noto'g'ri: <b>1</b>\n➖ Javobsiz: <b>0</b>", text)
        self.assertIn("(savol raqami va siz bergan javob):\n2-C", text)
        self.assertNotIn("2-B", text)  # to'g'ri javob aytilmaydi
        self.assertNotIn("Javobsiz savollar", text)
        self.assertEqual(self.db.last(ALI)["score"], 2)
        await self.tap(ALI, "go:1")  # qayta ishlash mumkin emas
        self.assertIsNone(self.db.active(ALI))
        text = await self.tap(ADMIN, "adm:res:1")
        self.assertIn("Ali G", text)
        self.assertIn("2/3", text)
        for text in (await self.tap(ALI, "adm:res:1"), await self.say(ALI, "📊 Natijalarim")):
            self.assertNotIn("2/3", text)

    async def test_time_is_up(self):
        await self.create_test()
        for uid, name in ((ALI, "Ali Valiyev"), (VALI, "Vali Aliyev")):
            await self.join(uid, name)
            await self.tap(uid, "go:1")
        await self.say(ALI, "abc")
        self.db.con.execute("UPDATE attempts SET deadline=?", (time.time() - 1,))
        # kechikkan javob qabul qilinmaydi
        self.assertIn("Vaqt tugadi", await self.say(VALI, "abc"))
        self.assertEqual(self.db.last(VALI)["score"], 0)
        self.assertIn("qabul qilinmaydi", await self.say(VALI, "abc"))
        # fon taymeri o'zi xabar beradi, faqat bir marta
        SESSION.sent.clear()
        for row in self.db.overdue(time.time()) * 2:
            await app.expire(BOT, self.db, row)
        texts = [m.text for m in SESSION.sent if isinstance(m, SendMessage)]
        self.assertEqual(len(texts), 1)
        self.assertIn("To'g'ri: <b>3</b>", texts[0])
        self.assertEqual(self.db.last(ALI)["score"], 3)

    async def test_rating(self):
        await self.join(ALI, "Ali Valiyev")
        await self.join(VALI, "Vali Aliyev")
        self.assertIn("bo'sh", await self.tap(ADMIN, "adm:rating"))
        # (o'quvchi, test, ball, sarflangan vaqt)
        tests = [self.db.add_test(t, "F", dict.fromkeys(range(1, n + 1), "A"), 30)
                 for t, n in (("x", 10), ("y", 10), ("z", 30))]
        for uid, test, score, spent in ((ALI, 0, 5, 10), (VALI, 0, 3, 10), (VALI, 1, 4, 10), (ALI, 2, 2, 50)):
            self.db.finish(self.db.start(uid, tests[test], 0, 99), "finished", spent, score)
        # 7:7, Vali kamroq vaqt sarflagan
        text = await self.tap(ADMIN, "adm:rating")
        self.assertIn("🥇 1. Vali Aliyev — <b>7 ball</b> (35%, 2 ta test)\n"
                      "🥈 2. Ali Valiyev — <b>7 ball</b> (18%, 2 ta test)", text)
        doc = next(m.document for m in SESSION.sent if isinstance(m, SendDocument))
        self.assertIn("1;Vali Aliyev;7;20;35;2", doc.data.decode("utf-8-sig"))
        # o'quvchi reytingni ko'ra olmaydi
        for text in (await self.tap(ALI, "adm:rating"), await self.say(ALI, "🏆 Reyting")):
            self.assertNotIn("ball", text)
            self.assertNotIn("Vali", text)
        self.db.set_status(tests[1], "deleted")
        self.assertIn("1. Ali Valiyev", await self.tap(ADMIN, "adm:rating"))
        for uid in range(10, 35):
            self.db.save_user(uid, "Oquvchi Bir")
            self.db.finish(self.db.start(uid, tests[0], 0, 99), "finished", 5, 9)
        text = await self.tap(ADMIN, "adm:rating")
        self.assertIn("jami 27 ta", text)
        self.assertIn("\n🥉 3. ", text)
        self.assertIn("\n4. ", text)  # 4-o'rindan boshlab medalsiz
        self.assertTrue(any(isinstance(m, SendDocument) for m in SESSION.sent))
        self.assertNotIn("\n21. ", text)

    async def test_rating_per_test(self):
        self.assertIn("test yo'q", await self.say(ADMIN, app.BTN_RATING))
        key = dict.fromkeys(range(1, 11), "A")
        one, two, empty = (self.db.add_test(t, "F", key, 30) for t in ("Bir <1>", "Ikki", "Bo'sh"))
        for uid, name in ((ALI, "Ali Valiyev"), (VALI, "Vali Aliyev"), (4, "Olim Karimov")):
            self.db.save_user(uid, name)
        for uid, test, score, spent in ((ALI, one, 5, 70), (VALI, one, 5, 60), (ALI, two, 9, 10)):
            self.db.finish(self.db.start(uid, test, 0, 99), "finished", spent, score)
        self.db.start(4, one, 0, 99)  # hali ishlayapti: reytingga kirmaydi
        await self.say(ADMIN, app.BTN_RATING)
        self.assertEqual([r[0].callback_data for r in SESSION.sent[-1].reply_markup.inline_keyboard],
                         [f"adm:rt:{empty}", f"adm:rt:{two}", f"adm:rt:{one}", "adm:rating"])
        self.assertEqual((await self.tap(ADMIN, f"adm:rt:{one}")).strip(),
                         "🏆 <b>Bir &lt;1&gt;</b>\n\n🥇 1. Vali Aliyev — <b>5/10</b> (50%, 1 daq 0 son)\n"
                         "🥈 2. Ali Valiyev — <b>5/10</b> (50%, 1 daq 10 son)")
        self.assertIn("1;Vali Aliyev;5;10;50;1 daq 0 son", SESSION.sent[-1].document.data.decode("utf-8-sig"))
        text = await self.tap(ADMIN, f"adm:rt:{two}")
        self.assertIn("🥇 1. Ali Valiyev — <b>9/10</b>", text)
        self.assertNotIn("Vali Aliyev", text)
        self.assertIn("hali bo'sh", await self.tap(ADMIN, f"adm:rt:{empty}"))
        self.assertNotIn("Vali Aliyev", await self.tap(ALI, f"adm:rt:{one}"))  # o'quvchi ko'ra olmaydi
        self.db.set_status(one, "deleted")
        self.assertIn("topilmadi", await self.tap(ADMIN, f"adm:rt:{one}"))

    async def test_failed_pdf_does_not_start_timer(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        SESSION.fail_docs = True
        await self.tap(ALI, "go:1")
        self.assertIsNone(self.db.last(ALI))

    async def test_admin_does_not_take_tests(self):
        await self.create_test()
        for text in ("/start", app.BTN_TESTS, "1a 2b", "Ali Valiyev"):
            self.assertIn("Admin panel", await self.say(ADMIN, text))
            self.assertEqual([m.reply_markup for m in SESSION.sent], [app.ADMIN_MENU])
        for data in ("test:1", "go:1", "reg:ok"):
            await self.tap(ADMIN, data)
        self.assertIsNone(self.db.last(ADMIN))
        self.assertIsNone(self.db.user(ADMIN))
        # /start yarim qolgan amalni ham bekor qiladi
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, "/start")
        self.assertIn("Admin panel", await self.say(ADMIN, "Nom"))

    async def test_admin_bottom_menu(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, "go:1")
        await self.say(ALI, "abc")
        await self.tap(ALI, "end:1")
        checks = {app.BTN_NEW: "1/6", app.BTN_RESULTS: "Qaysi test", app.BTN_RATING: "reytingi kerak"}
        for state in (None, app.NewTest.title, app.NewTest.key, app.NewTest.date, app.NewTest.window, app.NewTest.minutes,
                      app.EditTest.date, app.EditTest.window, app.EditTest.minutes):
            for button, want in checks.items():
                ctx = DISPATCHER.fsm.get_context(BOT, ADMIN, ADMIN)
                await ctx.set_state(state)
                self.assertIn(want, await self.say(ADMIN, button), (state, button))
                self.assertEqual(await ctx.get_state(), app.NewTest.title.state if button == app.BTN_NEW else None)
            await self.say(ADMIN, app.BTN_USERS)
            self.assertIsInstance(SESSION.sent[-1], SendDocument)
        for button in (*checks, app.BTN_USERS):  # o'quvchi yozsa ishlamaydi
            text = await self.say(ALI, button)
            self.assertNotIn("Ali Valiyev", text)
            self.assertFalse(any(isinstance(m, SendDocument) for m in SESSION.sent))

    async def test_done_test_is_not_offered_again(self):
        await self.create_test()
        self.db.add_test("Ikkinchi", "F", {1: "A"}, 30)
        await self.join(ALI, "Ali Valiyev")
        await self.join(VALI, "Vali Aliyev")
        offered = lambda: [r[0].callback_data for r in SESSION.sent[0].reply_markup.inline_keyboard]
        await self.tap(ALI, "go:1")
        await self.say(ALI, "abc")
        await self.tap(ALI, "end:1")
        await self.say(ALI, app.BTN_TESTS)
        self.assertEqual(offered(), ["test:2"])
        await self.say(VALI, app.BTN_TESTS)
        self.assertEqual(offered(), ["test:2", "test:1"])
        # eski xabardagi tugma ham testni qayta ochmaydi
        self.assertIn("bir marta", await self.tap(ALI, "test:1"))
        self.assertIsNone(SESSION.sent[-1].reply_markup)

    async def test_admin_deletes(self):
        await self.create_test()
        self.db.add_test("Ikkinchi", "F", {1: "A"}, 30)
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, "go:1")
        self.assertNotIn("o'chirasiz", await self.say(ALI, app.BTN_DELETE))
        self.assertIn("Jami: 2", await self.say(ADMIN, app.BTN_DELETE))
        self.assertIn("Hozir 1 kishi", await self.tap(ADMIN, "adm:del:1"))
        self.assertIsNotNone(self.db.test(1))  # tasdiqsiz o'chmaydi
        text = await self.tap(ADMIN, "adm:delyes:1")
        self.assertIn("&lt;1&gt;» o'chirildi", text)
        self.assertIn("Jami: 1", text)
        self.assertIsNone(self.db.test(1))
        self.assertIn("test yo'q", await self.tap(ADMIN, "adm:delyes:2"))

    async def test_admin_approves_users(self):
        await self.create_test()

        async def request(uid, name):
            await self.say(uid, "/start")
            await self.say(uid, name)
            await self.tap(uid, "reg:ok")
            return {m.chat_id: m for m in SESSION.sent if isinstance(m, SendMessage)}

        got = await request(ALI, "Ali Valiyev")
        self.assertIn("Ali Valiyev", got[ADMIN].text)
        self.assertNotIn("⚠️", got[ADMIN].text)
        self.assertEqual([b.callback_data for b in got[ADMIN].reply_markup.inline_keyboard[0]],
                         [f"adm:pok:{ALI}", f"adm:pno:{ALI}"])
        # kutayotgan o'quvchi hech narsa qila olmaydi, o'zini tasdiqlay ham olmaydi
        for text in ("/start", app.BTN_TESTS, "1a"):
            self.assertEqual(await self.say(ALI, text), app.WAITING)
        for data in ("go:1", f"adm:pok:{ALI}", "reg:ok"):
            await self.tap(ALI, data)
        self.assertIsNone(self.db.user(ALI))
        self.assertIsNone(self.db.last(ALI))
        # hali hech kim qabul qilinmagan bo'lsa ham ro'yxatda ko'rinadi
        self.assertIn("kutayotganlar: 1", await self.say(ADMIN, app.BTN_USERS))
        self.assertIn("Qabul qilinsinmi", await self.tap(ADMIN, f"adm:p:{ALI}"))
        # rad etilgan qayta so'rov yubora oladi
        self.assertIn("rad etdi", await self.tap(ADMIN, f"adm:pno:{ALI}"))
        self.assertIn("allaqachon", await self.tap(ADMIN, f"adm:pok:{ALI}"))
        self.assertIsNone(self.db.user(ALI))
        await request(ALI, "Ali Valiyev")
        self.assertIn("qabul qildi", await self.tap(ADMIN, f"adm:pok:{ALI}"))
        self.assertIn("Testni tanlang", await self.say(ALI, app.BTN_TESTS))
        self.assertEqual(self.db.all_pending(), [])
        # bloklangan odam boshqa akkauntdan kirsa, admin ogohlantiriladi
        await self.tap(ADMIN, f"adm:ublock:{ALI}")
        self.assertIn("🚫 bloklangan: Ali Valiyev", (await request(VALI, "Valiyev Ali"))[ADMIN].text)
        self.assertNotIn("⚠️", (await request(4, "Olim Karimov"))[ADMIN].text)

    async def test_block_user(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        await self.join(VALI, "Vali Aliyev")
        await self.tap(ALI, "go:1")
        await self.say(ALI, "1a 2b")
        await self.tap(VALI, f"adm:ublock:{ALI}")  # o'quvchi bloklay olmaydi
        self.assertFalse(self.db.is_blocked(ALI))
        self.assertIn("test ishlayapti", await self.tap(ADMIN, f"adm:u:{ALI}"))
        self.assertFalse(self.db.is_blocked(ALI))  # tasdiqsiz bloklanmaydi
        await self.tap(ADMIN, f"adm:ublock:{ALI}")
        got = [m.text for m in SESSION.sent if isinstance(m, SendMessage) and m.chat_id == ALI]
        self.assertEqual(len(got), 2)
        self.assertIn("To'g'ri: <b>2</b>", got[0])
        self.assertEqual(got[1], app.BLOCKED)
        self.assertEqual((self.db.active(ALI), self.db.last(ALI)["score"]), (None, 2))
        # hech narsa ishlamaydi, qayta ro'yxatdan o'tib ham bo'lmaydi
        self.db.add_test("Ikkinchi", "F", {1: "A"}, 30)
        for text in ("/start", app.BTN_TESTS, "1a", "Boshqa Ismov"):
            self.assertEqual(await self.say(ALI, text), app.BLOCKED)
        for data in ("test:2", "go:2", "reg:ok", "end:1"):
            self.assertEqual(await self.tap(ALI, data), app.BLOCKED)
        self.assertIsNone(self.db.active(ALI))
        self.assertIn("Testni tanlang", await self.say(VALI, app.BTN_TESTS))  # boshqalarga ta'sir qilmaydi
        self.assertIn("Ali Valiyev", await self.tap(ADMIN, "adm:res:1"))  # natijasi qoladi
        await self.say(ADMIN, app.BTN_USERS)
        self.assertIn("Ali Valiyev;2;bloklangan", SESSION.sent[-1].document.data.decode("utf-8-sig"))
        self.assertIn("Blokdan chiqarilsinmi", await self.tap(ADMIN, f"adm:u:{ALI}"))
        await self.tap(ADMIN, f"adm:uopen:{ALI}")
        self.assertIn("Salom, Ali", await self.say(ALI, "/start"))
        await self.tap(ALI, "go:2")
        self.assertIsNotNone(self.db.active(ALI))

    async def run_tick(self):
        SESSION.sent.clear()
        await app.tick(BOT, self.db, {ADMIN})
        while app.TASKS:
            await asyncio.gather(*app.TASKS)
        return [(m.chat_id, getattr(m, "text", None)) for m in SESSION.sent]

    async def test_scheduled_test(self):
        for uid, name in ((ALI, "Ali Valiyev"), (VALI, "Vali Aliyev"), (4, "Olim Karimov")):
            await self.join(uid, name)
        self.db.block(4)
        self.db.add_pending(5, "Kutgan Odam", "x")
        test = self.db.add_test("Jadval <1>", "F", {1: "A", 2: "B"}, 60, at(19), at(21))
        with clock_at(at(18, 59)):
            self.assertEqual(await self.run_tick(), [])
            await self.say(ALI, app.BTN_TESTS)
            self.assertIn("bugun 19:00 da ochiladi", SESSION.sent[0].reply_markup.inline_keyboard[0][0].text)
            self.assertIn("hali ochilmagan", await self.tap(ALI, f"test:{test}"))
            self.assertIsNone(SESSION.sent[-1].reply_markup)
            self.assertIn("hali ochilmagan", await self.tap(ALI, f"go:{test}"))
            self.assertFalse(any(isinstance(m, SendDocument) for m in SESSION.sent))
            self.assertIn("kutilmoqda", await self.tap(ADMIN, f"adm:t:{test}"))
        with clock_at(at(19)):
            sent = await self.run_tick()
            self.assertEqual([uid for uid, _ in sent], [ALI, VALI])  # bloklangan va kutayotganga bormaydi
            self.assertIn("Test boshlandi: Jadval &lt;1&gt;", sent[0][1])
            self.assertEqual(await self.run_tick(), [])
            self.assertIn("60 daqiqa", await self.tap(ALI, f"go:{test}"))
            self.assertEqual(self.db.active(ALI)["deadline"], at(20))
            await self.say(ALI, "ab")
        with clock_at(at(19, 49)):
            self.assertEqual(await self.run_tick(), [])
        with clock_at(at(19, 50)):
            sent = await self.run_tick()
            self.assertEqual([uid for uid, _ in sent], [ALI])
            self.assertIn("10 daqiqa", sent[0][1])
            self.assertEqual(await self.run_tick(), [])
        with clock_at(at(20)):
            self.assertIn("Vaqt tugadi", (await self.run_tick())[0][1])
            self.assertEqual(self.db.test(test)["status"], "open")
        with clock_at(at(20, 30)):  # kech kelganga 21:00 gacha
            self.assertIn("30 daq 0 son", await self.tap(VALI, f"test:{test}"))
            self.assertIn("Vaqt boshlandi: <b>30 daq 0 son</b>", await self.tap(VALI, f"go:{test}"))
            self.assertEqual(self.db.active(VALI)["deadline"], at(21))
        with clock_at(at(21)):
            sent = await self.run_tick()
            self.assertEqual([uid for uid, _ in sent], [VALI, ADMIN, ADMIN, ADMIN])
            self.assertIn("yopildi", sent[1][1])
            self.assertIn("1. Ali Valiyev — 2/2", sent[2][1])
            self.assertIsInstance(SESSION.sent[-1], SendDocument)
            self.assertEqual(self.db.test(test)["status"], "closed")
            self.assertEqual(await self.run_tick(), [])
            self.db.unblock(4)
            self.assertIn("yopilgan", await self.tap(4, f"go:{test}"))
            self.assertIn("yangi test yo'q", await self.say(4, app.BTN_TESTS))
            # muddati o'tgan testni ochish yangi sana va vaqt so'raydi
            self.assertIn("yangi sana va vaqt", await self.tap(ADMIN, f"adm:tog:{test}"))
            self.assertIn("06.01.2027, chorshanba", await self.pick_day(at(21), 1))
            await self.say(ADMIN, "19:00-21:00")
            self.assertIn("ertaga 19:00", await self.say(ADMIN, "120"))
        with clock_at(at(19, days=1)):
            self.assertEqual([uid for uid, _ in await self.run_tick()], [4])  # ishlaganlarga aytilmaydi

    async def test_scheduled_weeks_ahead(self):
        await self.join(ALI, "Ali Valiyev")
        with clock_at(at(12)):  # seshanba, 05.01.2027
            self.assertIn("4/6", await self.to_date_step())
            buttons = [b for row in SESSION.sent[-1].reply_markup.inline_keyboard for b in row]
            self.assertEqual([b.text for b in buttons], [
                "Bugun 05.01", "Ertaga 06.01", "Payshanba 07.01", "Juma 08.01", "Shanba 09.01", "Yakshanba 10.01",
                "Dushanba 11.01"])
            self.assertEqual(buttons[-1].callback_data, "adm:day:11.01.2027")
            self.assertIn("11.01.2027, dushanba", await self.tap(ADMIN, buttons[-1].callback_data))
            # soat so'ralganda ham boshqa kun tanlash mumkin; uzoq sana qo'lda yoziladi
            self.assertIn("06.01.2027", await self.pick_day(at(12), 1))
            await self.to_date_step()
            self.assertIn("19.01.2027, seshanba", await self.say(ADMIN, "19.01"))
            await self.say(ADMIN, "19:00-21:00")
            text = await self.say(ADMIN, "60")
            self.assertIn("19.01.2027, seshanba, 19:00 – 21:00", text)
            self.assertNotIn("darhol", text)
            self.assertIn("19.01 19:00 – 21:00", await self.tap(ADMIN, "adm:save"))
            test = self.db.test(1)
            self.assertEqual((test["opens"], test["closes"], test["minutes"]), (at(19, days=14), at(21, days=14), 60))
            await self.say(ADMIN, app.BTN_RESULTS)
            self.assertEqual(SESSION.sent[0].reply_markup.inline_keyboard[0][0].text, "🕓 Hujayra <1> · 19.01 19:00")
            self.assertIn("19.01 19:00 – 21:00", await self.tap(ADMIN, "adm:t:1"))
        for now in (at(12), at(19, days=1), at(19, days=13), at(18, 59, days=14)):  # o'z kunigacha jim turadi
            with clock_at(now):
                self.assertEqual(await self.run_tick(), [])
                await self.say(ALI, app.BTN_TESTS)
                self.assertIn("19:00 da ochiladi", SESSION.sent[0].reply_markup.inline_keyboard[0][0].text)
                self.assertIn("hali ochilmagan", await self.tap(ALI, "test:1"))
                self.assertIn("hali ochilmagan", await self.tap(ALI, "go:1"))
                self.assertFalse(any(isinstance(m, SendDocument) for m in SESSION.sent))
                self.assertIsNone(self.db.active(ALI))
        with clock_at(at(19, days=14)):
            self.assertEqual([uid for uid, _ in await self.run_tick()], [ALI])
            self.assertEqual(await self.run_tick(), [])
            self.assertIn("60 daqiqa", await self.tap(ALI, "go:1"))
            await self.say(ALI, "abc")
            await self.tap(ALI, "end:1")
        with clock_at(at(21, days=14)):
            self.assertIn("yopildi", (await self.run_tick())[0][1])
            self.assertEqual(self.db.test(1)["status"], "closed")
            self.assertEqual(await self.run_tick(), [])

    async def test_wrong_dates(self):
        state = DISPATCHER.fsm.get_context(BOT, ADMIN, ADMIN)
        with clock_at(at(22)):
            await self.to_date_step()
            for text, want in (("04.01", "o'tib ketgan"), ("31.02", "bunday kun yo'q"), ("06.01.2028", "bir yildan uzoq"),
                               ("19:00-21:00", "Sana tushunarsiz"), (None, "Sana tushunarsiz")):
                self.assertIn(want, await self.say(ADMIN, text), text)
                self.assertTrue(SESSION.sent[-1].reply_markup.inline_keyboard)
                self.assertEqual(await state.get_state(), app.NewTest.date.state)
            # bugungi o'tib ketgan soat jim ertaga surilmaydi
            await self.pick_day(at(22))
            self.assertIn("Bugun 19:00 – 21:00: bu vaqt o'tib ketgan", await self.say(ADMIN, "19:00-21:00"))
            self.assertEqual(await state.get_state(), app.NewTest.window.state)
            self.assertIn("6/6", await self.say(ADMIN, "21:00-23:00"))  # hali tugamagan oraliq bo'ladi
            self.assertIn("darhol ochiladi", await self.say(ADMIN, "30"))
            await self.tap(ADMIN, "adm:day:06.01.2027")  # sana qadami o'tgan, tugma hech narsani buzmaydi
            self.assertEqual(await state.get_state(), app.NewTest.confirm.state)
        with clock_at(at(23)):  # tasdiqlash kechikdi
            self.assertIn("o'tib ketdi", await self.tap(ADMIN, "adm:save"))
            self.assertEqual(self.db.tests(), [])
        with clock_at(at(0, 5, days=1)):  # kechagi xabardagi tugmalar
            self.assertIn("o'tib ketgan", await self.pick_day(at(22)))
            self.assertIn("06.01.2027", await self.pick_day(at(22), 1))
            await self.say(ADMIN, "19:00-21:00")
            await self.say(ADMIN, "60")
            await self.tap(ADMIN, "adm:save")  # nom, PDF va kalit qayta so'ralmadi
            test = self.db.test(1)
            self.assertEqual((test["title"], test["file_id"], test["opens"]), ("Hujayra <1>", "F", at(19, days=1)))
            # vaqtni o'zgartirishda ham kechikish eski vaqtni buzmaydi
            await self.tap(ADMIN, "adm:min:1")
            await self.say(ADMIN, "bugun")
            await self.say(ADMIN, "01:00-02:00")
        with clock_at(at(2, days=1)):
            self.assertIn("o'tib ketdi", await self.say(ADMIN, "30"))
            self.assertEqual(self.db.test(1)["opens"], at(19, days=1))
            self.assertEqual(await state.get_state(), app.EditTest.date.state)
            await self.say(ADMIN, "20.01")
            await self.say(ADMIN, "08:00-09:00")
            self.assertIn("20.01 08:00 – 09:00", await self.say(ADMIN, "30"))
            self.assertEqual(self.db.test(1)["opens"], at(8, days=15))

    async def test_students_see_nearest_tests_first(self):
        await self.join(ALI, "Ali Valiyev")
        for title, opens in (("Ochiq", at(11)), ("Ikki hafta", at(19, days=14)), ("Ertangi", at(19, days=1)),
                             ("Keyingi yil", at(19, days=365))):
            self.db.add_test(title, "F", {1: "A"}, 30, opens, opens + 7200)
        with clock_at(at(12)):
            await self.say(ALI, app.BTN_TESTS)
            self.assertEqual([row[0].text for row in SESSION.sent[0].reply_markup.inline_keyboard], [
                "Ochiq · 30 daq", "🕓 Ertangi · ertaga 19:00 da ochiladi", "🕓 Ikki hafta · 19.01 19:00 da ochiladi",
                "🕓 Keyingi yil · 05.01.2028 19:00 da ochiladi"])

    async def test_mixed_test(self):
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, "Aralash")
        self.assertIn("kaliti", await self.say(ADMIN, pdf=make_pdf("1-A 2-B", "3-yadro", "4-46")))  # kalit savol o'rniga
        self.assertIn("37-yadro / nukleus", await self.say(ADMIN, pdf=make_pdf("savollar")))
        text = await self.say(ADMIN, pdf=make_pdf("Javoblar", "1-A 2-B", "Yopiq test", "3-yadro/<nukleus>", "4-46"))
        self.assertIn("4 ta javob o'qildi (🔤 2 variantli, 📝 2 yoziladigan)", text)
        self.assertIn("1-A  2-B\n3-yadro / &lt;nukleus&gt;\n4-46", text)
        self.assertIn("hisobga olinmadi:</b>\nYopiq test", text)
        self.assertIn("4/6", text)
        now = time.time()
        await self.pick_day(now)
        await self.say(ADMIN, f"{app.hour(now)}-{app.hour(now + 7200)}")
        await self.say(ADMIN, "30")
        await self.tap(ADMIN, "adm:save")
        await self.join(ALI, "Ali Valiyev")
        self.assertIn("✍️ <b>Javobni shunday yozing:</b>\n🔤 1–2: <code>1a 2b</code>\n"
                      "📝 3–4, har biri yangi qatorda:\n<code>3-hujayra\n4-12</code>", await self.tap(ALI, "test:1"))
        await self.tap(ALI, "go:1")
        self.assertIn("variantli, faqat A", await self.say(ALI, "1-yadro"))
        self.assertIn("(3/4)", await self.say(ALI, "1a 2c\n3-<Nukleus>"))
        self.assertIn("3-&lt;Nukleus&gt;", SESSION.sent[-1].text)
        self.assertIn("O'zgartirildi: 3: &lt;Nukleus&gt; → YADRO", await self.say(ALI, "3-YADRO\n4-48 ta"))
        text = await self.tap(ALI, "end:1")
        self.assertIn("To'g'ri: <b>2</b>\n❌ Noto'g'ri: <b>2</b>", text)
        self.assertIn("bergan javob):\n2-C\n4-48 ta", text)
        self.assertNotIn("46", text)  # to'g'ri javob aytilmaydi
        self.assertIn("2/4", await self.tap(ADMIN, "adm:res:1"))
        self.assertIn("4-46", await self.tap(ADMIN, "adm:t:1"))

    async def test_key_check_and_fix(self):
        state = DISPATCHER.fsm.get_context(BOT, ADMIN, ADMIN)
        buttons = lambda: [b.callback_data for r in SESSION.sent[-1].reply_markup.inline_keyboard for b in r]
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, "Ertangi")
        await self.say(ADMIN, pdf=make_pdf("savollar"))
        self.assertIn("Kalitni qayta yuboring", await self.say(ADMIN, "salom"))
        self.assertIn("Rasmdan o'qib", await self.say(ADMIN))  # rasm
        # 3-savol unutilgan: faqat o'shani yuborsa bo'ladi
        self.assertIn("Javobi yo'q savollar: 3", await self.say(ADMIN, "1. Javob: A\n2. Javob: B\n4. Javob: 46"))
        self.assertEqual(buttons(), ["adm:keyre"])
        await self.tap(ADMIN, "adm:keyok")
        self.assertEqual(await state.get_state(), app.NewTest.check.state)  # to'liq bo'lmasa o'tkazmaydi
        text = await self.say(ADMIN, "3-yadro")
        self.assertIn("1-A  2-B\n3-yadro\n4-46", text)
        self.assertIn("4/6", text)
        # sana so'ralganda ham tuzatish va davomini qo'shish mumkin
        self.assertIn("1-A  2-D\n3-yadro / nukleus\n4-46\n5-DNK", await self.say(ADMIN, "2-d\n3-yadro/nukleus\n5-DNK"))
        self.assertIn("4-48", await self.say(ADMIN, "4-48"))
        self.assertIn("5 ta savol bor", await self.say(ADMIN, "9-A"))
        key = {1: "A", 2: "D", 3: "yadro / nukleus", 4: "48", 5: "DNK"}
        for text in ("25-yanvar", "4-01", "2-46", "zo'r"):  # xato sana va vaqt kalitni buzmaydi
            self.assertIn("Sana tushunarsiz", await self.say(ADMIN, text), text)
        self.assertIn("5/6", await self.pick_day(time.time(), 1))
        for text in ("19 dan", "25-26", "2-46", "zo'r", "soat 19"):
            self.assertIn("Vaqt tushunarsiz", await self.say(ADMIN, text), text)
        self.assertEqual((await state.get_data())["key"], key)
        self.assertIn("4/6", await self.say(ADMIN, "5-RNK"))
        self.assertEqual((await state.get_data())["key"], {**key, 5: "RNK"})
        # yangi fayl kalitni butunlay almashtiradi
        self.assertIn("3 ta javob", await self.say(ADMIN, pdf=make_pdf("1-A 2-B 3-C")))
        self.assertEqual((await state.get_data())["key"], {1: "A", 2: "B", 3: "C"})
        # shubhali joyi bo'lsa, tasdiqsiz o'tkazmaydi
        await state.set_state(app.NewTest.key)
        self.assertIn("❓ <b>Shular yoziladigan javobmi?</b>\n2-D Omad", await self.say(ADMIN, "1-a\n2-D Omad"))
        self.assertEqual(buttons(), ["adm:keyok", "adm:keyre"])
        self.assertIn("tugmasini bosing", await self.say(ADMIN, "19:00-21:00"))
        self.assertIn("Kalitni yuboring", await self.tap(ADMIN, "adm:keyre"))
        await self.say(ADMIN, "1-a\n2-D Omad")
        self.assertIn("4/6", await self.tap(ADMIN, "adm:keyok"))
        self.assertEqual((await state.get_data())["key"], {1: "A", 2: "D Omad"})
        await self.pick_day(time.time(), 1)
        self.assertIn("6/6", await self.say(ADMIN, "19 dan 21 gacha"))

    async def test_partly_understood_answers_are_saved(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, "go:1")
        text = await self.say(ALI, "Assalomu alaykum\n1a\n2-<x>\n3c rahmat")
        self.assertIn("Tushunilmadi:</b>\n2-savol variantli", text)
        self.assertIn("Saqlandi (2/3)", text)
        self.assertEqual(app.load(self.db.active(ALI)["answers"]), {1: "A", 3: "C"})
        self.assertNotIn("Tushunilmadi", await self.say(ALI, "2-b"))
        self.assertIn("To'g'ri: <b>3</b>", await self.tap(ALI, "end:1"))

    async def test_long_written_answers_fit_into_message(self):
        key = {n: "x" * 90 for n in range(1, 301)}
        test = self.db.add_test("T", "F", key, 30)
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, f"go:{test}")
        for start in range(1, 301, 30):
            text = await self.say(ALI, "\n".join(f"{n}-{'&' * 90}" for n in range(start, start + 30)))
            self.assertIn("Saqlandi", text)
            self.assertLess(len(text.replace("&amp;", "&")), 4096)
        text = await self.tap(ALI, "end:1")
        self.assertIn("… yana", text)
        self.assertLess(len(text.replace("&amp;", "&")), 4096)
        self.assertLess(len(await self.tap(ADMIN, f"adm:t:{test}")), 4096)

    async def test_old_test_keeps_working_without_window(self):
        await self.join(ALI, "Ali Valiyev")
        test = self.db.add_test("Eski", "F", {1: "A"}, 40)
        before = tuple(self.db.test(test))
        await self.tap(ADMIN, f"adm:tog:{test}")
        self.assertEqual(self.db.test(test)["status"], "closed")
        self.assertIn("🟢 ochiq", await self.tap(ADMIN, f"adm:tog:{test}"))
        self.assertEqual(tuple(self.db.test(test)), before)
        self.assertEqual(await self.run_tick(), [])
        self.assertIn("40 daqiqa", await self.tap(ALI, f"go:{test}"))

    async def test_stopped_scheduled_test_reports_once(self):
        await self.join(ALI, "Ali Valiyev")
        test = self.db.add_test("T", "F", {1: "A"}, 8, at(19), at(21))
        with clock_at(at(19)):
            await self.run_tick()
            await self.tap(ALI, f"go:{test}")
            self.assertEqual(await self.run_tick(), [])  # 8 daqiqalik testda eslatma yo'q
            await self.tap(ADMIN, f"adm:stopyes:{test}")
        with clock_at(at(21)):
            self.assertEqual(await self.run_tick(), [])
        # o'chirilgan test vaqt o'zgartirish bilan tirilmaydi
        self.db.set_status(test, "deleted")
        self.assertFalse(self.db.set_window(test, 0, 9, 5))

    async def test_same_names(self):
        await self.create_test()
        a, b, c = 111112222, 111113333, 111114444
        for uid, name in ((a, "Ali Valiyev"), (b, "Ali Valiyev"), (c, "Olim Karimov")):
            await self.join(uid, name)
        await self.tap(ADMIN, "adm:ul:0")
        labels = [r[0].text for r in SESSION.sent[-1].reply_markup.inline_keyboard]
        self.assertEqual(labels, ["🟢 Ali Valiyev · ID …2222", "🟢 Ali Valiyev · ID …3333", "🟢 Olim Karimov"])
        self.assertIn(f"&lt;Tg&gt; (@user{b})", await self.tap(ADMIN, f"adm:u:{b}"))
        SESSION.stale = True  # Telegram ismi olinmasa ham bloklash ishlaydi
        self.assertIn("noma'lum", await self.tap(ADMIN, f"adm:u:{b}"))
        SESSION.stale = False
        # biri bloklansa, ismdoshiga ta'sir qilmaydi
        await self.tap(ADMIN, f"adm:ublock:{b}")
        self.assertEqual(await self.say(b, app.BTN_TESTS), app.BLOCKED)
        self.assertIn("Testni tanlang", await self.say(a, app.BTN_TESTS))
        await self.tap(a, "go:1")
        self.assertIsNotNone(self.db.active(a))

    async def test_block_list_pages(self):
        for uid in range(10, 75):
            self.db.save_user(uid, "Oquvchi Bir")
        seen = []
        for page, nav in ((0, 1), (1, 2), (2, 1)):
            await self.tap(ADMIN, f"adm:ul:{page}")
            data = [b.callback_data for r in SESSION.sent[-1].reply_markup.inline_keyboard for b in r]
            self.assertEqual(sum(d.startswith("adm:ul:") for d in data), nav)
            seen += [d for d in data if d.startswith("adm:u:")]
        self.assertEqual(len(set(seen)), 65)
        self.assertEqual(len(seen), 65)
        self.assertIn("3/3", await self.tap(ADMIN, "adm:ul:99"))

    async def test_admin_stops_early(self):
        await self.create_test()
        other = self.db.add_test("Boshqa", "F", {1: "A"}, 30)
        for uid, name in ((ALI, "Ali Valiyev"), (VALI, "Vali Aliyev"), (4, "Olim Karimov")):
            await self.join(uid, name)
            await self.tap(uid, f"go:{other if uid == 4 else 1}")
        await self.say(ALI, "1a 2b")
        await self.tap(ALI, "adm:stopyes:1")  # o'quvchi yakunlay olmaydi
        self.assertEqual(len(self.db.active_in(1)), 2)
        self.assertIn("ishlayapti: 2 kishi", await self.tap(ADMIN, "adm:t:1"))
        self.assertIn("2 kishi", await self.tap(ADMIN, "adm:stop:1"))
        self.assertEqual(len(self.db.active_in(1)), 2)  # tasdiqsiz yopilmaydi
        await self.tap(ADMIN, "adm:stopyes:1")
        got = {m.chat_id: m.text for m in SESSION.sent if isinstance(m, SendMessage) and m.chat_id != ADMIN}
        self.assertEqual(set(got), {ALI, VALI})
        self.assertIn("To'g'ri: <b>2</b>\n❌ Noto'g'ri: <b>0</b>\n➖ Javobsiz: <b>1</b>", got[ALI])
        self.assertIn("<b>Javobsiz savollar:</b>\n3", got[ALI])
        self.assertIn("javob yubormadingiz", got[VALI])
        self.assertEqual((self.db.last(ALI)["score"], self.db.last(VALI)["score"]), (2, 0))
        self.assertLess(self.db.last(ALI)["ended"] - self.db.last(ALI)["started"], 60)
        self.assertEqual(self.db.test(1)["status"], "closed")
        self.assertIsNotNone(self.db.active(4))  # boshqa testga tegilmaydi
        self.assertFalse(self.db.set_times(self.db.last(ALI)["id"], 0, 9))
        self.assertIn("qabul qilinmaydi", await self.say(ALI, "3c"))
        self.assertIn("1. Ali Valiyev — <b>2 ball</b>", await self.tap(ADMIN, "adm:rating"))
        await self.tap(ADMIN, "adm:stopyes:1")  # ikki marta bosilsa xabar takrorlanmaydi
        self.assertFalse([m for m in SESSION.sent if getattr(m, "chat_id", ADMIN) != ADMIN])

    async def test_letters_without_numbers(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, "go:1")
        await self.say(ALI, "abc")
        for text in ("cc", "a", "da", "abcd"):
            self.assertIn("saqlanmadi", await self.say(ALI, text))
        self.assertEqual(app.load(self.db.active(ALI)["answers"]), {1: "A", 2: "B", 3: "C"})
        self.assertIn("2: B → D", await self.say(ALI, "2d"))

    async def test_grading_matches_independent_count(self):
        """Tasodifiy kalit va javoblar botdan o'tkaziladi, ball mustaqil hisob bilan solishtiriladi."""
        rnd = random.Random(7)
        forms = ["{n}{a}", "{n}-{a}", "{n}) {a}", "{n}. {a}", "{n} {a}", "{n}:{a}"]
        for uid in range(100, 300):
            total = rnd.choice([1, 2, 10, 30, 90, 300])
            key = [rnd.choice("ABCDE") for _ in range(total)]
            test = self.db.add_test("T", "F", dict(enumerate(key, 1)), 30)
            self.db.save_user(uid, "Ali Valiyev")
            await self.tap(uid, f"go:{test}")
            final = [None] * total
            for _ in range(rnd.randint(1, 3)):  # bo'lib yuborish va o'zgartirish
                if rnd.random() < 0.2:
                    final = [rnd.choice("ABCDE") for _ in key]
                    text = "".join(final)
                else:
                    asked = rnd.sample(range(total), rnd.randint(1, total))
                    form, sep = rnd.choice(forms), rnd.choice([" ", ", ", "\n"])
                    for i in asked:
                        final[i] = key[i] if rnd.random() < 0.5 else rnd.choice("ABCDE")
                    text = sep.join(form.format(n=i + 1, a=final[i]) for i in asked)
                text = rnd.choice([str.lower, str.upper])(text)
                self.assertIn("Saqlandi", await self.say(uid, text), text)
            text = await self.tap(uid, f"end:{self.db.active(uid)['id']}")
            want = 0
            for i in range(total):
                if final[i] == key[i]:
                    want += 1
            self.assertEqual(self.db.last(uid)["score"], want)
            empty = final.count(None)
            self.assertIn(f"To'g'ri: <b>{want}</b>\n❌ Noto'g'ri: <b>{total - want - empty}</b>\n"
                          f"➖ Javobsiz: <b>{empty}</b>", text)
            wrong = [f"{i + 1}-{final[i]}" for i in range(total) if final[i] and final[i] != key[i]]
            self.assertEqual("Xato javoblar" in text, bool(wrong))
            self.assertIn(", ".join(wrong), text)
            self.assertIn(", ".join(str(i + 1) for i in range(total) if final[i] is None), text)
            self.assertLess(len(text), 4096)  # Telegram xabar chegarasi

    async def test_stale_buttons(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        SESSION.stale = True
        self.assertIn("Vaqt boshlandi", await self.tap(ALI, "go:1"))
        self.assertTrue(any(isinstance(m, SendDocument) for m in SESSION.sent))
        await self.say(ALI, "abc")
        self.assertIn("yakunlandi", await self.tap(ALI, "end:1"))
        SESSION.stale = False
        await self.tap(ALI, "nomalum")
        self.assertIn("eskirgan", SESSION.sent[0].text)

    async def test_key_is_not_sent_to_students(self):
        await self.tap(ADMIN, "adm:new")
        await self.say(ADMIN, app.BTN_TESTS)  # menyu tugmasi test nomi bo'lib qolmaydi
        await self.say(ADMIN, "Hujayra")
        self.assertIn("kaliti", await self.say(ADMIN, pdf=make_pdf("Kalit", "1-A 2-B 3-C")))
        self.assertIn("3/6", await self.say(ADMIN, pdf=make_pdf("1. Hujayra nima", "A) x B) y")))

    async def test_odd_input_never_crashes(self):
        texts = [None, "", "/x", "<b>&", "😀", "abc", "1a 2b", "9" * 4000, "/cancel", app.BTN_TESTS]
        data = ["", "test:99", "go:99", "end:99", "adm:t:99", "adm:save", "adm:drop", "adm:keyok", "adm:keyre", "adm:users", "adm:rating",
                "adm:day:99.99.9999", "adm:day:..........", f"adm:day:{app.local_date(time.time()):%d.%m.%Y}",
                "adm:tests", "reg:ok", "reg:edit", "test:" + "9" * 50, "go:" + "9" * 50, "adm:t:" + "9" * 50]
        await self.create_test()
        steps = {ADMIN: [None, app.NewTest.title, app.NewTest.pdf, app.NewTest.key, app.NewTest.check, app.NewTest.date,
                         app.NewTest.window, app.NewTest.minutes, app.NewTest.confirm, app.EditTest.date,
                         app.EditTest.window, app.EditTest.minutes],
                 ALI: [None, app.Register.name, app.Register.confirm]}
        with self.assertNoLogs("bot", "ERROR"):
            for uid, states in steps.items():
                for state in states:
                    for kind, items in ((self.say, texts), (self.tap, data)):
                        for item in items:
                            ctx = DISPATCHER.fsm.get_context(BOT, uid, uid)
                            await ctx.clear()
                            await ctx.set_state(state)
                            if state in (app.NewTest.check, app.NewTest.date, app.NewTest.window, app.NewTest.minutes, app.NewTest.confirm,
                                         app.EditTest.window, app.EditTest.minutes):
                                await ctx.set_data({"title": "x", "file_id": "F", "key": {1: "A"}, "minutes": 5,
                                                    "date": app.local_date(time.time()), "opens": time.time(),
                                                    "closes": time.time() + 3600, "test_id": 1})
                            if state == app.Register.confirm:
                                await ctx.set_data({"name": "Ali Valiyev"})
                            await kind(uid, item)
                            self.assertTrue(SESSION.sent, (uid, state, item))

    async def test_student_cannot_use_admin(self):
        await self.create_test()
        await self.join(ALI, "Ali Valiyev")
        self.assertNotIn("Admin panel", await self.say(ALI, "/admin"))
        await self.tap(ALI, "adm:delyes:1")
        self.assertIsNotNone(self.db.test(1))

    async def test_admin_manage(self):
        await self.create_test()
        await self.tap(ADMIN, "adm:min:1")
        with clock_at(at(15)):
            await self.say(ADMIN, "bugun")
            await self.say(ADMIN, "19:00-21:00")
            self.assertIn("bugun 19:00 – 21:00", await self.say(ADMIN, "45"))
            test = self.db.test(1)
            self.assertEqual((test["minutes"], test["opens"], test["closes"]), (45, at(19), at(21)))
            await self.tap(ADMIN, "adm:tog:1")
            self.assertEqual(self.db.test(1)["status"], "closed")
        await self.join(ALI, "Ali Valiyev")
        await self.tap(ALI, "go:1")
        self.assertIsNone(self.db.active(ALI))


if __name__ == "__main__":
    unittest.main()
