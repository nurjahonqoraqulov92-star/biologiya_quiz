"""Javob kalitini va o'quvchi javoblarini matndan ajratib olish."""
import io
import re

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


def format_answers(answers: dict[int, str]) -> str:
    return "  ".join(f"{n}-{a}" for n, a in sorted(answers.items()))
