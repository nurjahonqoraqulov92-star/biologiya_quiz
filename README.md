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
- **Yangi test**: nom → savollar PDF → kalit PDF → soat oralig'i (`19:00-21:00`) → daqiqa → tasdiqlash.
  Test shu vaqtda o'zi ochiladi va yopiladi (Toshkent vaqti, eng yaqin kun, bir marta). O'quvchining vaqti yopilish
  soatidan oshmaydi. Ochilganda o'quvchilarga, tugashiga 10 daqiqa qolganda ishlayotganlarga xabar boradi, yopilganda
  natijalar adminga keladi.
- **Natijalar** → test: natijalar (Excel ochadigan CSV), vaqtni o'zgartirish, yopish, o'chirish.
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
O'qilmasa, kalitni matn qilib yuborish mumkin. Variantlar: A–E.

Bitta testda variantli va yoziladigan savollar aralash bo'lishi mumkin, turini kalit belgilaydi:
`1-A` variantli, `36-mitoxondriya` yoziladigan (har biri yangi qatorda), `38-yadro / nukleus` bir nechta to'g'ri javob.
Katta-kichik harf, ortiqcha bo'shliq va `3,5`/`3.5` farq qilmaydi, imlo xatosi esa xato hisoblanadi.

## O'quvchi: `/start`
Ism familiya (xato yozilgani qabul qilinmaydi) → tasdiqlash → admin qabul qilishi → test tanlash → Boshlash (PDF keladi, vaqt ketadi) → javoblar: `1a 2b 3c` yoki hammasi birdan `abc`.
Savollar PDF'i himoyalangan holda yuboriladi: Telegram uni uzatish va saqlashga yo'l qo'ymaydi.
Vaqt tugasa bot xabar beradi, yangi javob olmaydi va vaqtida yuborilganlarini tekshiradi.
Test yakunlangach o'quvchi nechta to'g'ri, noto'g'ri va javobsiz ekanini hamda xato javoblari va javobsiz savollar raqamini ko'radi
(to'g'ri javobning o'zi aytilmaydi).
Boshqalarning natijalari va reytingni faqat admin ko'radi.

Ma'lumotlar `bot.db` faylida. Testlar: `python -m unittest discover tests`
