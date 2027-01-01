"""Javob kalitini va o'quvchi javoblarini matndan ajratib olish."""
import io
import re
import unicodedata
import zipfile
from xml.etree import ElementTree

from pypdf import PdfReader

MAX_QUESTIONS = 300
# Kirillcha yozilgan, ko'rinishi lotinchaga o'xshash harflar
CYRILLIC = str.maketrans("АВСДЕавсде", "ABCDEabcde")
TOKEN = re.compile(r"\d+|[^\W\d_]+(?:['’‘ʻʼ`][^\W\d_]+)*")
LABEL = re.compile(r"^(javob|kalit|savol|answer|key|ответ|жавоб|калит|савол)", re.I)


PAIR = re.compile(r"(?<!\d)(\d{1,5})(?!\d)\s*[-–—.):=]*\s*([A-E])(?![^\W\d_])", re.I)


class AnswerError(ValueError):
    """Matnni aniq o'qib bo'lmadi; xabar foydalanuvchiga ko'rsatiladi."""


class Incomplete(AnswerError):
    """Kalit o'qildi, lekin ayrim savollar yetishmaydi: admin faqat o'shalarni yuborsa bo'ladi."""

    def __init__(self, key: dict[int, str], missing: list[int]):
        super().__init__("Bu savollarning javobi topilmadi: " + ", ".join(map(str, missing)))
        self.key, self.missing = key, missing


def pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def docx_text(data: bytes) -> str:
    """Word fayl matni: har bir xatboshi va jadval qatori alohida qatorda."""
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > 20_000_000:
            raise ValueError("Word fayl juda katta")
        body = ElementTree.fromstring(z.read(info)).find(f"{w}body")

    def paragraph(node):
        return "".join(t.text or "" if t.tag == f"{w}t" else "\n" if t.tag == f"{w}br" else " " if t.tag == f"{w}tab" else ""
                       for t in node.iter())

    lines = []
    for block in body:
        if block.tag == f"{w}tbl":
            lines += [" ".join(" ".join(map(paragraph, cell.iter(f"{w}p"))) for cell in row.iter(f"{w}tc"))
                      for row in block.iter(f"{w}tr")]
        else:
            lines += [paragraph(p) for p in block.iter(f"{w}p")]
    return "\n".join(lines)


def parse_answers(text: str) -> dict[int, str]:
    """`1-A 2-B`, `1a2b`, `abcd` va jadval (1 2 3 / A B C) ko'rinishlarini tushunadi."""
    text = text.translate(CYRILLIC)

    compact = re.sub(r"[\s,;.]+", "", text).upper()
    if re.fullmatch(r"[A-E]+", compact):
        if len(compact) > MAX_QUESTIONS:
            raise AnswerError(f"Javoblar {MAX_QUESTIONS} tadan ko'p.")
        return dict(enumerate(compact, 1))

    result: dict[int, str] = {}
    numbers: list[int] = []
    letters: list[str] = []

    leading = False  # harf birinchi sondan oldin kelgan

    def flush() -> None:
        if numbers and letters:
            # Bitta javob oldidagi ortiqcha son (masalan, sahifa raqami) hisobga olinmaydi
            nums = numbers[-1:] if len(letters) == 1 else numbers
            if len(nums) != len(letters):
                raise AnswerError(
                    f"{nums[0]}-savol atrofida savollar va javoblar soni mos kelmadi."
                )
            for number, letter in zip(nums, letters):
                if result.get(number, letter) != letter:
                    raise AnswerError(f"{number}-savolga ikki xil javob berilgan.")
                result[number] = letter
        numbers.clear()
        letters.clear()

    for token in TOKEN.findall(text):
        if token.isdigit() and len(token) <= 4 and 1 <= int(token) <= MAX_QUESTIONS:
            if letters:
                flush()
            numbers.append(int(token))
        elif re.fullmatch(r"[A-Ea-e]", token):
            leading = leading or not (numbers or result)
            letters.append(token.upper())
        elif not LABEL.match(token):
            flush()
    if leading and numbers and not letters:
        raise AnswerError("Avval savol raqami, keyin harf yozilsin: 1-A 2-B.")
    flush()

    if not result:
        raise AnswerError("Javoblar topilmadi.")
    return dict(sorted(result.items()))


def parse_typed(text: str) -> dict[int, str]:
    """Qo'lda yozilgan javoblar: tushunarsiz bo'lak bo'lsa, jim tashlab ketmasdan xato beradi."""
    text = re.sub("[\ufe0f\u20e3]", "", text).translate(CYRILLIC)
    text = re.sub(r"[^\W\d_]+", lambda m: " " if LABEL.match(m[0]) else m[0], text).strip(" \n:")

    if re.fullmatch(r"[A-Ea-e\s,;.]+", text):
        return parse_answers(text)
    if re.fullmatch(r"[\d\s,;.]+[A-Ea-e\s,;.]+", text):  # jadval: 1 2 3 / A B C
        numbers, letters = re.findall(r"\d+", text), re.findall(r"[A-Ea-e]", text)
        if len(numbers) != len(letters):
            raise AnswerError("Savollar va javoblar soni mos kelmadi.")
        pairs = list(zip(numbers, letters))
    else:
        rest = re.sub(r"[\s,;.]+", " ", PAIR.sub(" ", text)).strip()
        if rest:
            raise AnswerError(f"Tushunarsiz joyi bor: «{rest[:40]}». Faqat lotincha A, B, C, D, E harflari "
                              "va avval savol raqami yozilsin.")
        pairs = PAIR.findall(text)

    result: dict[int, str] = {}
    for raw, letter in pairs:
        if len(raw) > 4 or not 1 <= int(raw) <= MAX_QUESTIONS:
            raise AnswerError(f"{raw[:10]}-savol yo'q.")
        if result.setdefault(int(raw), letter.upper()) != letter.upper():
            raise AnswerError(f"{int(raw)}-savolga ikki xil javob berilgan.")
    if not result:
        raise AnswerError("Javoblar topilmadi.")
    return dict(sorted(result.items()))


def parse_key(text: str, parse=parse_answers) -> dict[int, str]:
    """Kalit 1 dan boshlab uzluksiz bo'lishi shart."""
    key = parse(text)
    missing = [n for n in range(1, max(key) + 1) if n not in key]
    if missing:
        raise Incomplete(key, missing)
    return key


# ---------------------------------------------------------------- yoziladigan (variantsiz) savollar
# Kalitda "A" yoki "A / B" variantli savol, qolgani yoziladigan savol. " / " bir nechta to'g'ri javobni ajratadi.
MAX_WRITTEN = 100
LOOKALIKE = str.maketrans("авсеорх", "abceopx")
CYRILLIC_WORDS = str.maketrans({
    **dict(zip("абвгдезийклмнопрстуфхэыўғқҳ", "abvgdeziyklmnoprstufxeiogqh")),
    "ё": "yo", "ж": "j", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ю": "yu", "я": "ya", "ъ": "", "ь": "",
})
SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_LETTER = r"(?=[A-Ea-eАВСДЕавсде](?![^\W_]))"
# Ajratuvchidan keyingi minus raqam oldida turgan bo'lsa, javobning ishorasi: "2) -5"
_MINUS = r"(?:[-–—]+\s*(?=[^\W\d]))?"
START = re.compile(rf"\s*([0-9]{{1,3}})(?!\d)(?:\s*\.?[-–—):=]\s*{_MINUS}|\s*\.(?!\d)\s*{_MINUS}"
                   rf"|\s+(?=[^\W_])|\s*{_LETTER}|(?=[Ff](?![^\W_])))(?=\S)")
INLINE = re.compile(rf"(?<=[\s,;])([0-9]{{1,3}})(?!\d)(?:\s*[-–—)]\s*{_MINUS}|\s*(?P<colon>[:=])\s*{_MINUS}|\s*\.(?!\d)\s*{_MINUS}"
                    rf"|\s*{_LETTER}|(?=[Ff](?![^\W_]))|(?P<space>\s+))(?=\S)")
OPTIONS = re.compile(r"(?:^|\s)[A-Ea-e]\)\s*\S", re.M)  # "A) ..." faqat savollar faylida bo'ladi


def alternatives(value: str) -> list[str]:
    # 3/4 kasr bo'lib qoladi: ikki raqam orasidagi, bo'shliqsiz "/" ajratmaydi
    parts = re.split(r"\s+/\s*|/\s+|(?<!\d)/|/(?!\d)|\s+yoki\s+", value)
    return [p for p in (" ".join(part.split()).strip(" ,;") for part in parts) if p]


def is_choice(value: str) -> bool:
    return all(re.fullmatch("[A-E]", a) for a in value.split(" / "))


def _latin(word: re.Match) -> str:
    """Kirillcha so'z lotinchaga o'giriladi; lotincha so'zga adashib qo'shilgan kirillcha harf almashtiriladi."""
    text = word[0]
    if re.search("[a-z]", text):
        return text.translate(LOOKALIKE)
    return re.sub("^е", "ye", text).translate(CYRILLIC_WORDS)


def fold(text: str) -> str:
    """Solishtirish uchun yagona ko'rinish. Faqat yozilish farqi yo'qoladi, imlo xatosi va boshqa son qoladi."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = re.sub("[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+", lambda m: "^" + m[0].translate(SUPERSCRIPT), text).translate(SUBSCRIPT)
    text = re.sub("['’‘ʻʼ`´′\"“”„«»]", "", text)
    text = re.sub("[‐‑–—−]", "-", text)
    text = re.sub(r"[^\W\d_]+", _latin, text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"\s*([-=+:,/])\s*", r"\1", " ".join(text.split())).strip(" .,;!?")
    text = re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", "", text)  # qon-tomir = qon tomir
    text = re.sub(r"(?<!\d) | (?!\d)", "", text)  # ikki son orasidagi bo'shliq qoladi
    text = re.sub(r"^(-?\d+(?:\.\d+)?)ta$", r"\1", text)  # 46 ta = 46
    if re.fullmatch(r"(?:\d{0,2}[-.):=]?[a-h][,;]?){2,}", text):  # moslashtirish: 1-b, 2-a = 1b2a
        text = re.sub(r"[-.):=,;]", "", text)
    return text


def is_correct(key_value: str, given: str | None) -> bool:
    if given is None:
        return False
    if is_choice(key_value):
        return given in key_value.split(" / ")
    right = {fold(a) for a in key_value.split(" / ")}
    # "36-javob: yadro" deb yozganlar ham bor
    bare = re.sub(r"^\s*(?:javobi?m?|жавоби?м?)\b\s*[-–—:=]?\s*", "", given, flags=re.I)
    return any(text and text in right for text in (fold(given), fold(bare)))


def entries(line: str, limit: int, key: dict[int, str] | None = None) -> list[tuple[int, str]]:
    """'36-mitoxondriya 37-46' -> [(36, 'mitoxondriya'), (37, '46')]. Raqam bilan boshlanmasa bo'sh."""
    first = START.match(line)
    if not first or re.match(rf"{int(first[1]) + 1}\b", line[first.end():]) and first[0].strip().isdigit():
        return []  # "1 2 3" jadval sarlavhasi
    marks = [(int(first[1]), first.start(), first.end())]
    for m in INLINE.finditer(line, first.end()):
        n, prev = int(m[1]), marks[-1][0]
        if not line[marks[-1][2]:m.start()].strip(" ,;"):
            continue  # "9 - 10-12": bu 9-savolning javobi
        # "nisbat 9:3:3:1" javobning ichida, "1:yadro 2:46" esa yangi savol
        if m["colon"] and m[0][-1] in ":=" and line[m.end()].isdigit() and (
                not first[0].rstrip().endswith((":", "=")) or re.match(r"\d+:", line[m.end():])
                or key is not None and ":" in key.get(prev, "")):
            continue
        # "yurak 60-80 marta" javobning ichidagi son, yangi savol emas
        after_letter = re.fullmatch("[A-E]", line[marks[-1][2]:m.start()].strip(" ,;").translate(CYRILLIC).upper())
        if m["space"] and not (after_letter and (key is None or is_choice(key.get(prev, "")))):
            continue  # "6 A 21 yadro": bo'shliq faqat harfli javobdan keyin yangi savolni ajratadi
        # Kalitdagi javobda son bo'lmasa, qatordagi "4-48" yangi savol
        no_digits = key is not None and prev in key and not re.search(r"\d", key[prev])
        # "5-46, 7-3.5": kalitdagi javobda vergul bo'lmasa, verguldan keyingi raqam ham yangi savol
        comma = key is not None and "," not in key.get(prev, "") and line[:m.start()].rstrip().endswith((",", ";"))
        if prev < n <= limit and (n == prev + 1 or line[m.end()].isalpha() or after_letter or no_digits or comma):
            marks.append((n, m.start(), m.end()))
    ends = [start for _, start, _ in marks[1:]] + [len(line)]
    return [(n, line[begin:end].strip(" ,;|\t")) for (n, _, begin), end in zip(marks, ends)]


# ---------------------------------------------------------------- har xil yozilishni bir xil ko'rinishga keltirish
_RANGE = r"(\d{1,3})\s*[-–—]\s*(\d{1,3})\s*[-–—:.)=]?\s*((?:[A-Ea-e][\s,]*){2,})"
_NUMBER = r"(?:^|(?<=[\s,]))(\d{1,3})\s*"
LETTERS = re.compile(r"[A-Ea-e](?:[\s,.]*[A-Ea-e])+")
HEADER = re.compile(r"(\d{1,4})\s*[-–—.]?\s*(?:sinf|variant|qism|bo.?lim|chorak|mavzu|yil|guruh|dars|yanvar|fevral|mart|aprel"
                    r"|may|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr|класс|вариант)\b\W*", re.I)
NOISE = re.compile(r"javob|kalit|savol|test|variant|biolog|жавоб|калит|ответ|ключ", re.I)


def clean_value(value: str) -> str:
    """'(A)', 'A variant', 'A) yadro' -> 'A'. Boshqa javoblar o'zgarmaydi."""
    value = " ".join(value.split()).strip(" ,;|")
    if len(value) > 2 * MAX_WRITTEN:
        return value
    latin = value.translate(CYRILLIC)
    letter = re.fullmatch(r"[^\w+−-]*([A-E])[\s)\]\"»”'.›!]*(?:variant\w*|javob\w*)?[\s.)]*(?:\s+va)?", latin, re.I)
    if not letter and not re.search(r"\s[A-Ea-e]\)", value):  # "a) yadro b) ribosoma" yozma javob bo'lib qoladi
        letter = re.match(r"([A-E])\)\s*\S", latin, re.I)
    return letter[1].upper() if letter else value


def _tidy_line(line: str) -> str:
    line = re.sub(r"(?:№|N°|#)\s*(?=\d)", "", " ".join(line.split()))
    if re.match(r"\W*\(\d{1,3}\)\s*\S", line):
        line = re.sub(r"\((\d{1,3})\)\s*", r"\1) ", line)
    bare = re.sub(r"^[^\w]+(?=\d)", "", line)  # "✅ 1-A", "• 1-A", "| 1 | A |"
    if bare != line and (not re.match(r"[-–—−+]+\d", line) or re.match(r"\d{1,3}\s*[-–—.):=]", bare)):
        line = bare
    # "1-savol: A", "Savol 1: A", "1. Javob: A"
    line = re.sub(r"(?<![\d.,])(\d{1,3})\s*[-–—.)]?\s*savol\w*(?:\s+javob\w*)?\s*[-–—:=.)]*\s*(?=\S)", r"\1-", line, flags=re.I)
    line = re.sub(r"^savol\s*(?=\d{1,3}\s*[-–—.):=]\s*\S)", "", line, flags=re.I)
    line = re.sub(rf"({_NUMBER}[-–—.):=]?\s*)(?:to.?g.?ri\s+)?javob(?:i|lar|lari)?\s*(?:[-–—:=]+\s*|(?=[A-Ea-e](?![^\W_])))",
                  r"\1", line, flags=re.I)
    line = re.sub(_NUMBER + r"(?:->|=>|[→➡⇒⟶►▶|]+)\s*(?=\S)", r"\1-", line)
    line = re.sub(_NUMBER + r"(?:[-–—]{3,}|[.):]?\s*_+|\.{2,})\s*(?=\S)", r"\1-", line)  # "4 ------ 46", "4 ...... 46"
    line = re.sub(r"^(\d{1,3})\s*[_~*>]+\s*(?=\S)", r"\1-", line)
    line = re.sub(_NUMBER + r"[_~*>/]+\s*(?=[A-Ea-eАВСДЕавсде](?![^\W\d_]))", r"\1-", line)
    line = re.sub(r"\s*\|\s*", " ", line).strip()
    if re.fullmatch(r"(?:[A-E]\d{1,3}(?:[\s,.]+|$)){2,}", line.translate(CYRILLIC), re.I):  # "A1 B2 C3"
        line = re.sub(r"([^\W\d_])(\d+)", r"\2-\1", line)
    latin = line.translate(CYRILLIC)
    if re.fullmatch(rf"(?:{_RANGE})+", latin):  # "1-5: ABCDE"
        pairs = []
        for first, last, letters in re.findall(_RANGE, latin):
            letters = re.findall("[A-Ea-e]", letters)
            if int(last) - int(first) + 1 != len(letters):
                raise AnswerError(f"{first}–{last} savollarga {len(letters)} ta harf yozilgan.")
            pairs += [f"{n}-{a}" for n, a in zip(range(int(first), int(last) + 1), letters)]
        line = " ".join(pairs)
    return line


def tidy(text: str) -> str:
    text = re.sub("[\ufe0f\u20e3\u200b\u200e\u200f\u00ad]", "", text).replace("…", "...")
    text = re.sub(r"([^\w\s]|_)\1{3,}", r"\1\1\1", text)  # "1 ........ A"; uzun takror tekshiruvni sekinlashtiradi
    lines = [line for line in map(_tidy_line, re.split(r"[\n;]", text)) if line]

    for i in range(len(lines) - 1):  # jadval: "1 2 3" ostida "A B C"
        numbers = re.fullmatch(r"(?:[^\W\d]+\W*)?(\d{1,3}(?:[\s,]+\d{1,3})+)", lines[i])
        letters = re.fullmatch(r"(?:javob\w*\W+)?([A-E](?:[\s,]*[A-E])+)", lines[i + 1].translate(CYRILLIC), re.I)
        if numbers and letters:
            numbers, letters = re.findall(r"\d+", numbers[1]), re.findall("[A-Ea-e]", letters[1])
            if len(numbers) == len(letters):
                lines[i], lines[i + 1] = "", " ".join(f"{n}-{a}" for n, a in zip(numbers, letters))
    lines = [line for line in lines if line]

    bare = [re.sub("[.)]$", "", line) for line in lines]  # raqam alohida, javobi keyingi qatorda
    if "1" in bare:
        begin = i = bare.index("1")
        pairs = []
        while i + 1 < len(lines) and bare[i] == str(len(pairs) + 1):
            pairs.append(f"{len(pairs) + 1}-{lines[i + 1]}")
            i += 2
        if len(pairs) > 1:
            lines[begin:i] = pairs
    return "\n".join(lines)


def put(result: dict[int, str], number: int, value: str):
    if not 1 <= number <= MAX_QUESTIONS:
        raise AnswerError(f"{number}-savol yo'q.")
    if result.setdefault(number, value) != value:
        raise AnswerError(f"{number}-savolga ikki xil javob berilgan.")


def split_lines(text: str) -> list[str]:
    text = re.sub("[\ufe0f\u20e3]", "", text)
    return [line.strip() for line in re.split(r"[\n;]", text) if line.strip()]


def parse_lines(text: str, limit: int, key: dict[int, str] | None = None) -> dict[int, str]:
    """Aralash javoblar, qatorma-qator. Tushunarsiz qator jim tashlab ketilmaydi."""
    result: dict[int, str] = {}
    for line in split_lines(text):
        found = []
        if re.search(r"\d", line):
            try:
                found = list(parse_typed(line).items())
            except AnswerError:
                found = entries(line, limit, key)
        if not found:
            raise AnswerError(f"Tushunarsiz qator: «{line[:40]}». Avval savol raqami yozilsin.")
        for number, value in found:
            value = clean_value(value)
            if not value:
                raise AnswerError(f"{number}-savolning javobi yozilmagan.")
            put(result, number, value)
    if not result:
        raise AnswerError("Javoblar topilmadi.")
    return result


def key_value(number: int, value: str) -> str:
    parts = alternatives(clean_value(value))
    if not parts:
        raise AnswerError(f"{number}-savolning javobi yozilmagan.")
    if re.match(r"[A-Ea-e]\s+\d", value) or max(map(len, parts)) > MAX_WRITTEN:
        raise AnswerError(f"{number}-savol javobi tushunarsiz: «{value[:40]}».")
    letters = [p.translate(CYRILLIC).upper() for p in parts]
    return " / ".join(letters if all(re.fullmatch("[A-E]", x) for x in letters) else parts)


def complete(key: dict[int, str]) -> dict[int, str]:
    return parse_key("", lambda _: dict(sorted(key.items())))


def table_rows(lines: list[str]) -> dict[int, list[tuple[int, str]]]:
    """Qatorlar 1, 2, 3... deb boshlansa: {qator: [(raqam, javob)]}, aks holda bo'sh.

    Har qatorda bitta savol, yoki PDF jadvalining yonma-yon ustunlari: 15 qatorli jadvalda '1 yadro 16 46 31 DNK'.
    Javob ichidagi '10-12' yangi savol deb olinmaydi."""
    starts = []
    for i, line in enumerate(lines):
        if not starts and LABEL.match(line):
            line = re.sub(r"^\D+", "", line)
        m = START.match(line)
        if m and int(m[1]) == len(starts) + 1:
            starts.append((i, line[m.end():]))
        elif m and starts and not HEADER.match(line):
            return {}
    rows = len(starts)
    if rows < 3:
        return {}
    result, numbers, sure = {}, [], 0
    for n, (i, value) in enumerate(starts, 1):
        items = []
        while m := re.search(rf"(?<=\s){n + rows}(\s*[-–—):=]\s*|\s*\.(?!\d)\s*|\s+)(?=\S)", value):
            items.append((n, value[:m.start()].strip(" ,;|")))
            n, value, sure = n + rows, value[m.end():], sure + (1 if m[1].strip() else 0.5)
        items.append((n, value.strip(" ,;|")))
        result[i] = items
        numbers += [n for n, _ in items]
    if len(numbers) == rows:
        return result
    if sure >= 1 and sorted(numbers) == list(range(1, len(numbers) + 1)):
        return result
    return {}


def scan(text: str) -> tuple[list[tuple[int, str, str]], list[str]]:
    """Kalitdagi (raqam, javob, qator) va tushunilmagan qatorlar."""
    found, skipped = [], []
    lines = split_lines(text)
    table = table_rows(lines)
    for i, line in enumerate(lines):
        if i in table:
            found += [(n, v, line) for n, v in table[i]]
            continue
        header = HEADER.match(line)
        if header and not (found and int(header[1]) == found[-1][0] + 1):  # "5-sinf", "1-variant", "30-dekabr"
            rest = line[header.end():]
            if not START.match(rest):
                if found:
                    skipped.append(line)
                continue
            line = rest
        if LABEL.match(line) and re.search(r"\d", line):
            line = re.sub(r"^\D+", "", line)
        last_is_letter = not found or is_choice(clean_value(found[-1][1]))
        if last_is_letter and LETTERS.fullmatch(line.translate(CYRILLIC)):  # raqamsiz harflar davom etadi
            begin = found[-1][0] + 1 if found else 1
            letters = re.findall("[A-Ea-e]", line.translate(CYRILLIC))
            found += [(n, a.upper(), line) for n, a in enumerate(letters, begin)]
            continue
        items = []
        if re.search(r"\d", line):
            try:
                items = list(parse_typed(line).items())
            except AnswerError:
                items = entries(line, MAX_QUESTIONS)
        if items and (found or items[0][0] == 1 or not re.match(r"\d+\s+[^\W\d]", line)):
            found += [(n, v, line) for n, v in items]
        elif found and line[0].islower() and not last_is_letter:
            n, v, start = found[-1]  # javob keyingi qatorga o'tib ketgan
            found[-1] = (n, f"{v} {line}", start)
        elif found or not NOISE.search(line):
            skipped.append(line)
    return found, skipped


def build(found) -> dict[int, str]:
    key: dict[int, str] = {}
    for n, v, _ in found:
        put(key, n, key_value(n, v))
    return key


def read_key(text: str, typed: bool) -> tuple[dict[int, str], list[str]]:
    """Kalit va hisobga olinmagan qatorlar. Hech narsa jim tushib qolmaydi: ular adminga ko'rsatiladi."""
    text = tidy(text)
    letters, problem = None, None
    try:
        letters = parse_key(text, parse_typed if typed else parse_answers)
        if typed:
            return letters, []
    except AnswerError as e:
        problem = e

    found, skipped = scan(text)
    numbers = {n for n, _, _ in found}
    # Har savolda bir nechta "A) ..." bo'lsa, bu savollar fayli: yoziladigan javob qidirilmaydi
    is_questions = not typed and len(OPTIONS.findall(text)) > len(numbers)
    key, error = None, problem
    if not is_questions:
        lines = text.split("\n")
        if NOISE.search(lines[0]) and not re.search(r"\d", lines[0]):
            lines = lines[1:]
        if typed and 1 not in numbers and len(lines) > 1 and not any(re.match(r"\d{1,3}\s*[-–—):=]", x) for x in lines):
            return {n: key_value(n, x) for n, x in enumerate(lines, 1)}, []  # har qatorda bitta javob, raqamsiz
        starts = [i for i, (n, _, _) in enumerate(found) if n == 1]
        for candidate in (found, found[starts[0]:] if starts else []):
            if not candidate:
                continue
            try:
                key = complete(build(candidate))
                break
            except AnswerError as e:
                # Yetishmaganini aytish boshqa xatolardan foydaliroq
                error = e if error is problem or isinstance(e, Incomplete) else error
    if key and (len(key) > len(letters or {}) or not all(map(is_choice, key.values()))):
        return key, skipped
    if letters:
        if max(numbers, default=0) > max(letters) and not is_questions:
            raise error if error else problem
        lost = [line for n, v, line in found if clean_value(v).translate(CYRILLIC).upper() != letters.get(n)]
        lost += [line for line in skipped if START.match(line)]
        return letters, [] if is_questions else list(dict.fromkeys(lost))
    raise error


def read_fix(text: str) -> dict[int, str]:
    """Admin yuborgan tuzatish yoki davomi: '5-B', '36-yadro / nukleus'."""
    found, skipped = scan(tidy(text))
    if not found or skipped:
        raise AnswerError("Savol raqami bilan yuboring, masalan: 5-B")
    return build(found)


def looks_like_key(text: str) -> bool:
    """Savollar o'rniga kalit yuborilganmi. Yoziladigan javoblar qisqa bo'ladi, savollar esa uzun."""
    try:
        key, _ = read_key(text, typed=False)
    except AnswerError:
        return False
    written = [v for v in key.values() if not is_choice(v)]
    return "?" not in "".join(written) and sum(len(v.split()) for v in written) <= 3 * len(written)


GREETING = re.compile(r"\W*(?:(?:assalom\w*|salom\w*|alayk\w*|va|raxmat|rahmat\w*|ustoz\w*|domla|mana|mening|menda|javob\w*|test\w*"
                      r"|kalit\w*|tayyor|tugadi|bo.?ldi)\b\W*)+", re.I)


def read_choice(value: str) -> str | None:
    """'a', 'A)', 'a hujayra' -> 'A'. 'b yoki c' kabi ikki xil javob olinmaydi."""
    value = clean_value(value).translate(CYRILLIC)
    if re.fullmatch("[A-Ea-e]", value):
        return value.upper()
    m = re.match(r"([A-Ea-e])(?![^\W_])\W*(.*)", value, re.S)
    if m and not re.search(r"\d|(?<![^\W_])[A-Ea-e](?![^\W_])", m[2]) and not re.search(r"\b(emas|yoki)\b", m[2], re.I):
        return m[1].upper()
    return None


def _without_numbers(lines: list[str], choice: list[int], written: list[int]) -> list[tuple[int, str]]:
    """Raqamsiz javoblar. Faqat soni aniq to'g'ri kelsa olinadi, aks holda javoblar surilib ketadi."""
    both = sorted(choice + written)
    letters = [re.findall("[A-Ea-e]", x) if re.fullmatch(r"[A-Ea-e\s,.]+", x) else None
               for x in (line.translate(CYRILLIC) for line in lines)]
    if len(lines) == len(both) and all((n in written) or (x and len(x) == 1) for n, x in zip(both, letters)):
        return list(zip(both, lines))
    head = 0
    while head < len(lines) and letters[head]:
        head += 1
    found = [x for part in letters[:head] for x in part]
    if found and len(found) == len(choice) and len(lines) - head in (0, len(written)):
        return [*zip(choice, found), *zip(written, lines[head:])]
    return []


def read_student(text: str, key: dict[int, str]) -> tuple[dict[int, str], list[str]]:
    """O'quvchi javoblari va tushunilmagan joylar. Savolning turini kalit belgilaydi.

    Tushunarli javoblar saqlanadi, qolgani o'quvchiga ko'rsatiladi: jim tashlab ketilmaydi."""
    total = len(key)
    choice = [n for n in sorted(key) if is_choice(key[n])]
    written = [n for n in sorted(key) if n not in choice]
    lines = [line for line in split_lines(tidy(text)) if not GREETING.fullmatch(line)]
    if not lines:
        raise AnswerError("Javoblar topilmadi.")

    items: list[tuple[int, str]] = []
    problems: list[str] = []
    def has_number(line):  # "46 ta" raqamsiz ro'yxatdagi javob bo'lishi mumkin
        m = START.match(line)
        return m and (not m[0].strip().isdigit() or int(m[1]) in key and len(lines) != total)

    numbered = any(map(has_number, lines))
    if not numbered:
        items = _without_numbers(lines, choice, written)
    if not items and not re.search(r"\d", " ".join(lines)):
        if re.fullmatch(r"[A-Ea-e\s,.]+", " ".join(lines).translate(CYRILLIC)) and choice:
            raise AnswerError(f"Testda {len(choice)} ta {'variantli ' if written else ''}savol bor, siz raqamsiz "
                              f"{sum(len(re.findall('[A-Ea-e]', x.translate(CYRILLIC))) for x in lines)} ta harf "
                              "yozdingiz. Savol raqamini ham yozing.")
        raise AnswerError(f"Tushunarsiz: «{lines[0][:40]}». Savol raqamini ham yozing.")
    if not items:
        try:
            items = list(parse_typed("\n".join(lines)).items())
        except AnswerError:
            for line in lines:
                items += _student_line(line, key, problems)

    given: dict[int, str] = {}
    twice = set()
    for n, value in items:
        value = " ".join(value.split()).strip(" ,;|")
        if n not in key:
            problems.append(f"{n}-savol yo'q, testda {total} ta savol bor")
            continue
        if n in choice:
            letter = read_choice(value)
            if not letter:
                problems.append(f"{n}-savol variantli, faqat A, B, C, D yoki E yoziladi")
                continue
            value = letter
        elif not value:
            problems.append(f"{n}-savolning javobi yozilmagan")
            continue
        elif len(value) > MAX_WRITTEN:
            problems.append(f"{n}-savol javobi juda uzun ({MAX_WRITTEN} belgidan oshmasin)")
            continue
        if given.setdefault(n, value) != value:
            twice.add(n)
    for n in sorted(twice):
        del given[n]
        problems.append(f"{n}-savolga ikki xil javob yozilgan")
    if not given:
        raise AnswerError((problems or ["Javoblar topilmadi"])[0] + ".")
    return dict(sorted(given.items())), problems


def _student_line(line: str, key: dict[int, str], problems: list[str]) -> list[tuple[int, str]]:
    plain = re.sub(r"^\D+", "", line) if GREETING.match(line) and re.search(r"\d", line) else line  # "ustoz 1a 2b"
    last = re.search(r"(?:\s+(?:rahmat|raxmat|ustoz|domla)\w*[\s.!]*)+$", plain, re.I)
    if last:
        plain = plain[:last.start()]
    try:
        return list(parse_typed(plain).items())
    except AnswerError:
        pass
    # "36yadro": raqam yoziladigan savolniki bo'lsa
    glued = re.match(r"(\d{1,3})(?=[^\W\d_]{2})", plain)
    if glued and int(glued[1]) in key and not is_choice(key[int(glued[1])]):
        plain = f"{glued[1]}-{plain[glued.end():]}"
    items = entries(plain, len(key), key)
    if items:
        return items
    pairs = [(int(n), a.upper()) for n, a in PAIR.findall(plain.translate(CYRILLIC))]
    rest = PAIR.sub(" ", plain.translate(CYRILLIC))
    if pairs and all(n in key and is_choice(key[n]) for n, _ in pairs) and not re.search(r"\d", rest):
        return pairs
    problems.append(f"«{line[:40]}»")
    return []


def ranges(numbers) -> str:
    """[1, 2, 3, 5] -> '1–3, 5'"""
    groups = []
    for n in sorted(numbers):
        if groups and groups[-1][1] == n - 1:
            groups[-1][1] = n
        else:
            groups.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in groups)


def format_answers(answers: dict[int, str]) -> str:
    return "  ".join(f"{n}-{a}" for n, a in sorted(answers.items()))
