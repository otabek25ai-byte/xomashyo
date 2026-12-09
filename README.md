# Xomashyo qabuli va nazorat tizimi (to'liq versiya)

Ikkilamchi xomashyo (metallolom, baklashka, qog'oz...) qabuli, kassa (avans) nazorati, vaqtga bog'liq narx,
oflayn ishlash, hisobotlar va obuna (SaaS) tizimi. Telegram bot + Mini App + xo'jayin paneli + super-admin paneli.

## Ishga tushirish (Windows — eng oson yo'l)
`start.bat` faylini **ikki marta bosing**. U o'zi virtual muhit yaratadi, kutubxonalarni o'rnatadi va brauzerda
`http://localhost:8000` ni ochadi. Kompyuterda Python o'rnatilgan bo'lishi kerak (o'rnatishda "Add python.exe to PATH").

## Ishga tushirish (qo'lda)
```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # BOT_TOKEN, WEBAPP_URL ni kiriting (bot ixtiyoriy)
python server.py
```
Brauzerda `http://localhost:8000` oching. Birinchi ishga tushishda **super-admin paroli** konsolga chiqadi
(yoki `.env` dagi `SUPERADMIN_PASSWORD` ishlatiladi).

Tekshiruv: `python tests/test_core.py` (17 ta test).

## Birinchi qadamlar
1. Super-admin bilan kiring (`/admin.html`) -> **Yangi mijoz** yarating (15 kun bepul sinov avtomatik).
2. Xo'jayin login/paroli bilan kiring -> **Mahsulotlar** (narx qo'shing) -> **Ishchilar** (ishchi qo'shing, avans bering).
3. Ishchi login/parol bilan yoki Telegram orqali kiradi: xo'jayin "Ulash kodi" beradi, ishchi botga `/link 123456` yuboradi.
4. Xo'jayin ham "Telegramni ulash" tugmasi orqali botga ulansa, har kuni **20:00** da hisobot keladi.

## Telegram Mini App uchun
Telegram faqat **HTTPS** manzilni ochadi: serverni domen + HTTPS (nginx/Caddy + Let's Encrypt) ortiga qo'ying,
`WEBAPP_URL=https://domeningiz.uz` yozing. @BotFather da bot yarating va tokenni `BOT_TOKEN` ga qo'ying.

## Asosiy qoidalar qanday ta'minlangan
| Talab | Amalga oshirilishi |
|---|---|
| Ishchi narx/summani o'zgartira olmaydi | Narx va summani **server** xarid vaqtiga qarab hisoblaydi |
| Xaridni tahrirlash/o'chirish taqiqi | Bazada trigger (`IMMUTABLE_TABLE`) — hatto SQL bilan ham bo'lmaydi |
| Xato tuzatish | Ishchi so'rov yuboradi; xo'jayin bekor qiladi yoki to'g'rilaydi (eski yozuv qoladi, yangisi yoziladi) |
| Vaqtga bog'liq narx | `product_prices` tarixi; eski xarid eski narxda qoladi; o'tmishga narx o'zgartirib bo'lmaydi |
| Oflayn rejim | Telefonda IndexedDB navbat, `client_uid` bilan takrorlanmasdan sinxronlanadi |
| Vaqt firibgarligi | Kelajak vaqt -> hozirga tuzatiladi; 72 soatdan eski -> belgilanadi va ogohlantiriladi |
| GPS, rasm | Xarid bilan saqlanadi, xo'jayin ko'radi |
| Audit jurnal | O'chirilmaydi + zanjirli SHA-256 (buzilsa panelda "BUZILGAN" chiqadi) |
| Obuna | TRIAL (15 kun) -> ACTIVE -> GRACE (3 kun, ogohlantirish) -> BLOCKED; super-admin qo'lda ham bloklaydi |
| Aqlli ogohlantirish | Manfiy kassa, g'ayrioddiy katta vazn, shubhali vaqt, GPS'siz xarid, kech sinxron |
| Ko'p mijozli (SaaS) | Har korxona ma'lumoti `org_id` bilan ajratilgan |

## Fayllar
`core.py` — biznes mantiq | `server.py` — API | `bot.py` — Telegram bot | `static/` — worker/owner/admin sahifalari |
`tests/` — testlar | `data/` — baza va rasmlar (zaxira nusxasini muntazam oling!)

## Eslatma
- Baza SQLite (kichik/o'rta biznes uchun yetarli). Katta yuk uchun PostgreSQL ga ko'chirish mumkin.
- Bitta server jarayonida ishlating (bot va 20:00 rejalashtiruvchi shu jarayonda).
- `data/` papkasini kunlik zaxiralang: `cp data/xomashyo.db backup/`.

## Tuzatishlar (v1.1)
- **Narx firibgarligi yopildi:** onlayn xarid vaqtini endi server belgilaydi — ishchi vaqtni orqaga surib eski (qimmat) narxni ololmaydi.
  10 daqiqadan kech kelgan "onlayn" yozuv oflayn deb belgilanadi; oflayn xarid hozirgidan qimmat narxda qabul qilinsa, xo'jayinga ogohlantirish chiqadi.
- Login cheklovi faqat **xato** urinishlarni sanaydi (avval 10 marta to'g'ri kirgan foydalanuvchi ham bloklanardi).
- Telegram ulash kodini terib topish (brute-force) cheklandi; bir vaqtda ikki foydalanuvchiga bir xil kod berilmaydi.
- Rasm: buzilgan base64 va rasm bo'lmagan fayllar rad etiladi; takroriy yuborishda rasm qayta yozilmaydi; xato bo'lsa yetim fayl qolmaydi.
- NaN/Infinity summa va narxlar rad etiladi (avval 500 xato berardi); faqat kenglik (lng'siz) GPS saqlanmaydi.
- Bir vaqtga bir nechta narx rejalashtirilsa, panelda haqiqatda amal qiladigan (oxirgisi) ko'rsatiladi.
- Bekor qilingan xaridga tuzatish so'rovi yuborib bo'lmaydi; xo'jayin xaridni o'zi bekor qilsa, kutayotgan so'rov yopiladi.
- Noto'g'ri sana (`/api/owner/report?day=...`) endi 400 qaytaradi; kutilmagan xatolar tushunarli JSON xabar bilan qaytadi.
- Token endi URL orqali qabul qilinmaydi (loglarga tushib qolardi).
- Bot: `Ctrl+C` serverni to'xtatmay qolishi tuzatildi; 4096 belgidan uzun xabarlar bo'lib yuboriladi; bitta xo'jayinga xabar ketmasa, boshqalarga kunlik hisobot to'xtamaydi.
- Ishchi ilovasi: server vaqtincha ishlamasa yozuv "XATO" bo'lib qolmay, avtomatik qayta yuboriladi; bir telefonda boshqa ishchi kirsa, oldingi ishchining navbatdagi xaridlari uning nomidan yuborilmaydi.
- Service worker faqat o'z sayt fayllarini va muvaffaqiyatli javoblarni keshlaydi; PWA ikonka qo'shildi.
- `start.bat` (Windows ishga tushirgich) va `.gitignore` qo'shildi.

## Android ilova (APK)
`android/` papkasida telefon uchun ilova bor. U serverdagi saytni ilova ichida ochadi (oflayn navbat, GPS, kamera ishlaydi).
- APK ni GitHub o'zi yig'adi: `android/` o'zgarganda yoki **Actions → Android APK → Run workflow** bosilganda.
  Tayyor fayl **Releases → apk → Xomashyo.apk** da turadi.
- **Sinov rejimi (standart):** ilova ochilishi bilan serversiz ishlaydi — sahifalar APK ichida, ma'lumotlar telefonda saqlanadi.
  Akkauntlar: `ishchi` / `123456`, `xojayin` / `123456`, `admin` / `123456`.
- **Haqiqiy serverga ulanish:** ilovada "Orqaga" tugmasi → "Haqiqiy serverga ulanish" → `https://domeningiz.uz`.
  Shu menyudan sinov ma'lumotlarini tozalash yoki sinov rejimiga qaytish mumkin.
- GPS faqat https manzilda ishlaydi (sinov rejimi ham https hisoblanadi).
