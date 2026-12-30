"""Javob kalitini va o'quvchi javoblarini matndan ajratib olish."""
import io
import re
import unicodedata

from pypdf import PdfReader

MAX_QUESTIONS = 300
# Kirillcha yozilgan, ko'rinishi lotinchaga o'xshash harflar
CYRILLIC = str.maketrans("АВСДЕавсде", "ABCDEabcde")
TOKEN = re.compile(r"\d+|[^\W\d_]+(?:['’‘ʻʼ`][^\W\d_]+)*")
LABEL = re.compile(r"^(javob|kalit|savol|answer|key|ответ|жавоб|калит|савол)", re.I)


PAIR = re.compile(r"(\d+)\s*[-–—.):=]*\s*([A-E])(?![^\W\d_])", re.I)


class AnswerError(ValueError):
    """Matnni aniq o'qib bo'lmadi; xabar foydalanuvchiga ko'rsatiladi."""


def pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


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
        raise AnswerError("Bu savollarning javobi topilmadi: " + ", ".join(map(str, missing)))
    return key


# ---------------------------------------------------------------- yoziladigan (variantsiz) savollar
# Kalitda "A" yoki "A / B" variantli savol, qolgani yoziladigan savol. " / " bir nechta to'g'ri javobni ajratadi.
MAX_WRITTEN = 100
LOOKALIKE = str.maketrans("авсеорх", "abceopx")
_LETTER = r"(?=[A-Ea-eАВСДЕавсде](?![^\W_]))"
START = re.compile(rf"\s*([0-9]{{1,3}})(?!\d)(?:\s*\.?[-–—):=]+\s*|\s*\.(?!\d)\s*|\s+(?=[^\W\d_])|\s*{_LETTER})(?=\S)")
INLINE = re.compile(rf"(?<=[\s,;])([0-9]{{1,3}})(?!\d)(?:\s*[-–—)]+\s*|\s*\.(?!\d)\s*|\s*{_LETTER})(?=\S)")
OPTIONS = re.compile(r"(?:^|\s)[A-Ea-e]\)\s*\S", re.M)  # "A) ..." faqat savollar faylida bo'ladi


def alternatives(value: str) -> list[str]:
    # 3/4 kasr bo'lib qoladi: ikki raqam orasidagi, bo'shliqsiz "/" ajratmaydi
    parts = re.split(r"\s+/\s*|/\s+|(?<!\d)/|/(?!\d)", value)
    return [p for p in (" ".join(part.split()).strip(" ,;") for part in parts) if p]


def is_choice(value: str) -> bool:
    return all(re.fullmatch("[A-E]", a) for a in value.split(" / "))


def fold(text: str) -> str:
    """Solishtirish uchun: katta-kichik harf, bo'shliq, apostrof turi va oxirgi nuqta farq qilmaydi."""
    text = unicodedata.normalize("NFC", text).casefold().translate(LOOKALIKE)
    text = re.sub("[’‘ʻʼ`]", "'", text)
    text = re.sub("[–—−]", "-", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"\s*([-=+:,/])\s*", r"\1", " ".join(text.split()))
    return text.strip(" .,;!?")


def is_correct(key_value: str, given: str | None) -> bool:
    if given is None:
        return False
    return fold(given) in {fold(a) for a in key_value.split(" / ")}


def entries(line: str, limit: int) -> list[tuple[int, str]]:
    """'36-mitoxondriya 37-46' -> [(36, 'mitoxondriya'), (37, '46')]. Raqam bilan boshlanmasa bo'sh."""
    first = START.match(line)
    if not first:
        return []
    marks = [(int(first[1]), first.start(), first.end())]
    for m in INLINE.finditer(line, first.end()):
        n, prev = int(m[1]), marks[-1][0]
        # "yurak 60-80 marta" javobning ichidagi son, yangi savol emas
        after_letter = re.fullmatch("[A-E]", line[marks[-1][2]:m.start()].strip(" ,;").translate(CYRILLIC).upper())
        if prev < n <= limit and (n == prev + 1 or line[m.end()].isalpha() or after_letter):
            marks.append((n, m.start(), m.end()))
    ends = [start for _, start, _ in marks[1:]] + [len(line)]
    return [(n, line[begin:end].strip(" ,;\t")) for (n, _, begin), end in zip(marks, ends)]


def put(result: dict[int, str], number: int, value: str):
    if not 1 <= number <= MAX_QUESTIONS:
        raise AnswerError(f"{number}-savol yo'q.")
    if result.setdefault(number, value) != value:
        raise AnswerError(f"{number}-savolga ikki xil javob berilgan.")


def split_lines(text: str) -> list[str]:
    text = re.sub("[\ufe0f\u20e3]", "", text)
    return [line.strip() for line in re.split(r"[\n;]", text) if line.strip()]


def parse_lines(text: str, limit: int) -> dict[int, str]:
    """Aralash javoblar, qatorma-qator. Tushunarsiz qator jim tashlab ketilmaydi."""
    result: dict[int, str] = {}
    for line in split_lines(text):
        found = []
        if re.search(r"\d", line):
            try:
                found = list(parse_typed(line).items())
            except AnswerError:
                found = entries(line, limit)
        if not found:
            raise AnswerError(f"Tushunarsiz qator: «{line[:40]}». Avval savol raqami yozilsin.")
        for number, value in found:
            if not value:
                raise AnswerError(f"{number}-savolning javobi yozilmagan.")
            put(result, number, value)
    if not result:
        raise AnswerError("Javoblar topilmadi.")
    return result


def key_value(number: int, value: str) -> str:
    parts = alternatives(value)
    if not parts:
        raise AnswerError(f"{number}-savolning javobi yozilmagan.")
    if re.match(r"[A-Ea-e]\s+\d", value) or max(map(len, parts)) > MAX_WRITTEN:
        raise AnswerError(f"{number}-savol javobi tushunarsiz: «{value[:40]}».")
    letters = [p.translate(CYRILLIC).upper() for p in parts]
    return " / ".join(letters if all(re.fullmatch("[A-E]", x) for x in letters) else parts)


def complete(key: dict[int, str]) -> dict[int, str]:
    return parse_key("", lambda _: dict(sorted(key.items())))


def read_key(text: str, typed: bool) -> tuple[dict[int, str], list[str]]:
    """Kalit va (PDF'da) hisobga olinmagan qatorlar."""
    if typed:
        try:
            return parse_key(text, parse_typed), []
        except AnswerError:
            return complete({n: key_value(n, v) for n, v in parse_lines(text, MAX_QUESTIONS).items()}), []

    try:
        letters, problem = parse_key(text), None
    except AnswerError as e:
        letters, problem = None, e
    if OPTIONS.search(text):  # savollar fayliga o'xshaydi, yoziladigan javob qidirilmaydi
        if letters:
            return letters, []
        raise problem

    found, skipped = [], []
    for line in split_lines(text):
        if LABEL.match(line):
            line = re.sub(r"^\D+", "", line)
        items = entries(line, MAX_QUESTIONS)
        if items and (found or items[0][0] == 1):
            found += [(n, v, line) for n, v in items]
        elif found:
            skipped.append(line)
    written = [(n, line) for n, v, line in found if not re.fullmatch("[A-E](/[A-E])*", v.translate(CYRILLIC).upper())]
    if not written:
        if letters:
            return letters, []
        raise problem
    if letters and all(n in letters for n, _ in written):  # "30-dekabr" kabi begona qator
        return letters, [line for _, line in written]
    key: dict[int, str] = {}
    for n, v, _ in found:
        put(key, n, key_value(n, v))
    return complete(key), skipped


def looks_like_key(text: str) -> bool:
    """Savollar o'rniga kalit yuborilganmi. Yoziladigan javoblar qisqa bo'ladi, savollar esa uzun."""
    try:
        key, _ = read_key(text, typed=False)
    except AnswerError:
        return False
    written = [v for v in key.values() if not is_choice(v)]
    return "?" not in "".join(written) and sum(len(v.split()) for v in written) <= 3 * len(written)


def parse_student(text: str, key: dict[int, str]) -> dict[int, str]:
    """O'quvchi javobi. Savolning turini kalit belgilaydi."""
    choice = [n for n in sorted(key) if is_choice(key[n])]
    total = len(key)
    try:
        given = parse_typed(text)
    except AnswerError:
        if len(choice) == total:
            raise
        given = parse_lines(text, total)
    # Raqamsiz harflar tartib bilan sanaladi: to'liq bo'lmasa, avvalgi javoblarni buzib qo'yishi mumkin
    if not re.search(r"\d", text):
        if len(given) != len(choice):
            raise AnswerError(f"Testda {len(choice)} ta {'' if len(choice) == total else 'variantli '}savol bor, siz "
                              f"raqamsiz {len(given)} ta harf yozdingiz. Savol raqamini ham yozing.")
        given = dict(zip(choice, given.values()))
    if max(given) > total:
        raise AnswerError(f"Testda {total} ta savol bor, siz {max(given)}-savolga javob yozdingiz.")
    for n, value in given.items():
        value = " ".join(value.split())
        if is_choice(key[n]):
            value = value.translate(CYRILLIC).upper()
            if not re.fullmatch("[A-E]", value):
                raise AnswerError(f"{n}-savol variantli, faqat A, B, C, D yoki E yoziladi.")
        elif len(value) > MAX_WRITTEN:
            raise AnswerError(f"{n}-savol javobi juda uzun ({MAX_WRITTEN} belgidan oshmasin).")
        given[n] = value
    return dict(sorted(given.items()))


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
