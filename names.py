"""O'quvchi ism-familiyasini tekshirish va bir xil ko'rinishga keltirish."""
import re

WORD = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]*)*")
VOWELS = "aeiouyáéíóúöüäəıаеёиоуўыэюяәөүұі"
NO_VOWEL_RUN = re.compile(rf"[^\W\d_{VOWELS}]{{5,}}")
KEYBOARD = ("qwer", "asdf", "zxcv", "йцук", "фыва", "ячсм")
NOT_NAMES = {"ism", "ismi", "ismim", "familiya", "familiyam", "familya", "test", "admin", "salom", "assalomu",
             "alaykum", "bot", "user", "name", "yoq", "yo'q", "bilmayman"}
SUFFIXES = {"o'g'li", "og'li", "ogli", "o'gli", "ugli", "qizi", "kizi", "ўғли", "қизи", "угли", "кизи"}


class BadName(ValueError):
    pass


def _title(word):
    return word if word in SUFFIXES else "-".join(p[:1].upper() + p[1:] for p in word.split("-"))


def clean_name(text: str) -> str:
    """Tartibga keltirilgan ism-familiya; xato bo'lsa BadName."""
    words = re.sub(r"[’‘ʻʼ`´]", "'", text).lower().split()
    if not all(WORD.fullmatch(w) for w in words):
        raise BadName("Ism va familiyada faqat harflar bo'lsin: raqam, belgi va smayliklarsiz.")
    if len([w for w in words if w not in SUFFIXES]) < 2:
        raise BadName("Ism va familiyani to'liq yozing, ikkalasi ham kerak.")
    if len(words) > 4 or sum(map(len, words)) > 56:
        raise BadName("Juda uzun. Faqat ism va familiyangizni yozing.")
    joined = "".join(words)
    if re.search("[a-z]", joined) and re.search("[а-яёўқғҳ]", joined):
        raise BadName("Lotin va kirill harflarini aralashtirmang.")
    if len(set(words)) < len(words):
        raise BadName("Ism va familiya bir xil bo'lib qoldi.")
    for word in words:
        letters = re.sub("['-]", "", word)
        # sh, ch bitta tovush: Eshchanov kabi familiyalar o'tishi kerak
        sounds = re.sub("sh|ch", "h", letters)
        if (len(letters) < 2 or word in NOT_NAMES or letters.startswith(KEYBOARD)
                or not set(letters) & set(VOWELS)
                or re.search(r"(.)\1\1", letters) or NO_VOWEL_RUN.search(sounds)):
            raise BadName(f"«{_title(word)}» ism yoki familiyaga o'xshamaydi.")
    return " ".join(map(_title, words))
