# Biologiya test bot

## Ishga tushirish
1. [@BotFather](https://t.me/BotFather) da `/newbot` orqali bot yarating va tokenni oling.
2. [@userinfobot](https://t.me/userinfobot) dan o'z Telegram ID raqamingizni bilib oling.
3. `.env` faylini to'ldiring (`BOT_TOKEN`, `ADMIN_IDS`).
4. `python -m pip install -r requirements.txt`
5. `python bot.py`

Bot ishlashi uchun dastur doim yoniq turishi kerak (kompyuter yoki server).

## Railway serveriga joylash
Bir vaqtda faqat bitta joyda ishlasin: avval kompyuterdagi botni to'xtating.

1. `railway login`
2. `railway init` (loyiha nomini yozing)
3. `railway up --detach` (birinchi marta sozlamalar yo'qligi uchun to'xtaydi, bu normal)
4. `railway link` (servisni tanlang)
5. `railway volume add --mount-path /data`
6. railway.com saytida servis → **Variables**: `BOT_TOKEN` va `ADMIN_IDS` qo'shing, **Deploy** ni bosing.
7. Servis → **Settings**: **Serverless** o'chiq bo'lsin, aks holda bot uxlab qoladi.
8. `railway logs` da `Run polling for bot` chiqsa, bot ishlayapti.

Kodni yangilash: `railway up`. Baza Volume'da (`/data/bot.db`) saqlanib qoladi.

## Admin: `/start` yoki `/admin`
Admin test yechmaydi, unga faqat admin panel ko'rinadi.
- **Yangi test**: nom → savollar PDF → kalit (PDF, Word yoki matn) → sana → soat oralig'i (`19:00-21:00`) → daqiqa → tasdiqlash.
  Testni oldindan qo'yish mumkin (bir yilgacha): yaqin 7 kun tugmada turadi, uzoqroq sana yoziladi (`25.01` yoki `25.01.2027`).
  Test shu kuni shu soatda o'zi ochiladi va yopiladi (Toshkent vaqti, bir marta). Ochilguncha o'quvchilar uning faqat
  nomi va ochilish vaqtini ko'radi, savollar PDF'i berilmaydi. O'quvchining vaqti yopilish
  soatidan oshmaydi. Ochilganda o'quvchilarga, tugashiga 10 daqiqa qolganda ishlayotganlarga xabar boradi, yopilganda
  natijalar adminga keladi.
- **Natijalar** → test: natijalar (Excel ochadigan CSV), sana va vaqtni o'zgartirish, yopish, o'chirish.
- **Yangi o'quvchi**: ro'yxatdan o'tgach adminga so'rov keladi (Qabul qilish / Rad etish). Qabul qilinmaguncha
  testlar ochilmaydi. Kutayotganlar **O'quvchilar** bo'limida ham ko'rinadi.
- **O'quvchilar** → **Bloklash / blokdan chiqarish**: o'qishni tashlagan o'quvchi botdan foydalana olmaydi,
  natijalari saqlanib qoladi.
- **Testni o'chirish**: ro'yxatdan keraksiz testni tanlab, tasdiqlab o'chirish.
- **Hozir yakunlash**: testni yopadi, ishlayotganlarning javobini darhol tekshirib, natijasini yuboradi.
- **Reyting** (faqat adminga ko'rinadi): test tanlanadi va o'sha testning reytingi chiqadi. Ro'yxat oxiridagi
  **Barcha testlar bo'yicha**: barcha testlardagi to'g'ri javoblar yig'indisi, eng yuqori 20 kishi va
  to'liq CSV. Ball teng bo'lsa, kam vaqt sarflagan yuqorida. O'chirilgan testlar hisoblanmaydi.
  Yonida foiz ham turadi: to'g'ri javoblar / o'quvchi ishlagan testlardagi jami savollar. O'rin ball bo'yicha.

Kalit PDF ichida matn bo'lishi kerak (skaner/rasm emas): `1-A 2-B 3-C`, yoki jadval.
Kalitni xohlagan ko'rinishda yozsa bo'ladi: `1. A`, `1) A`, `1-savol: A`, `1. Javob: A`, `№1 A`, `1-5: ABCDE`, `abcde`.
Bot o'qiganini ko'rsatadi; xatosi bo'lsa, faqat o'sha savol yuboriladi (`5-B`). Shubhali joyi bo'lsagina tasdiq so'raydi.
O'quvchi ham javobni shunday erkin yozadi: tushunarlisi saqlanadi, tushunilmagani o'ziga ko'rsatiladi.

Bitta testda variantli va yoziladigan savollar aralash bo'lishi mumkin, turini kalit belgilaydi:
`1-A` variantli, `36-mitoxondriya` yoziladigan (har biri yangi qatorda), `38-yadro / nukleus` bir nechta to'g'ri javob.
Katta-kichik harf, bo'shliq, apostrof, chiziqcha, kirill/lotin yozuvi, `46`/`46 ta` va `3,5`/`3.5` farq qilmaydi.
Imlo xatosi va boshqa son xato hisoblanadi.

## O'quvchi: `/start`
Ism familiya (xato yozilgani qabul qilinmaydi) → tasdiqlash → admin qabul qilishi → test tanlash → Boshlash (PDF keladi, vaqt ketadi) → javoblar: `1a 2b 3c` yoki hammasi birdan `abc`.
Savollar PDF'i himoyalangan holda yuboriladi: Telegram uni uzatish va saqlashga yo'l qo'ymaydi.
Vaqt tugasa bot xabar beradi, yangi javob olmaydi va vaqtida yuborilganlarini tekshiradi.
Test yakunlangach o'quvchi nechta to'g'ri, noto'g'ri va javobsiz ekanini hamda xato javoblari va javobsiz savollar raqamini ko'radi
(to'g'ri javobning o'zi aytilmaydi).
Boshqalarning natijalari va reytingni faqat admin ko'radi.

## Yordam: «🆘 Yordam» yoki `/help`
O'quvchi savolini yozadi, avval Gemini javob beradi: faqat botdan foydalanish haqida, `assistant.py` dagi qo'llanma asosida.
Javob bo'lmasa yoki yordam bermasa, «👤 Adminga yozish» 7956307081 ning shaxsiy chatini ochadi (`bot.py` dagi `SUPPORT_ID`).
Bloklanganlarga yordam yopiq. Bir kishiga kuniga 20 ta savol.

- Kalit: [Google AI Studio](https://aistudio.google.com/apikey) → `GEMINI_API_KEY` (`.env` da va Railway → **Variables** da).
  Kalit bo'lmasa, o'quvchi darhol adminga yo'naltiriladi.
- Bepul tarif limiti tugasa, avval zaxira model (`assistant.py` dagi `MODELS`) sinaladi, u ham bo'lmasa savol adminga yo'naltiriladi.
- Gemini API faqat 18 yoshdan kattalar foydalanadigan botlarga ruxsat etilgan.
- Gemini'ga ism, ID, ball va javoblar kaliti yuborilmaydi. Bepul tarifda Google yozilgan savollarni o'z xizmatlarini
  yaxshilash uchun ishlatishi mumkin.
- Adminda @username bo'lsin: shunda o'quvchining savoli yozish maydonida tayyor turadi.
- Botda o'quvchi ko'radigan narsa o'zgarsa, `assistant.py` dagi `GUIDE` ni ham yangilang, aks holda Gemini eskisini aytadi.

## Yangilanish haqida xabar
Yangi versiya ishga tushib, 1 daqiqa barqaror ishlagach, bot hammaga (tasdiq kutayotganlarga ham, bloklanganlardan tashqari)
«Bot yangilandi» xabarini bir marta yuboradi, adminga esa nechta odamga yetganini yozadi.
Keyingi yangilanishda `bot.py` dagi `NEWS` matnini va `NEWS_ID` ni o'zgartiring. `NEWS_ID` o'zgarmasa, hech kimga xabar bormaydi.

Ma'lumotlar `bot.db` faylida. Testlar: `python -m unittest discover tests`
