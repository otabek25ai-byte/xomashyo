"""Telegram bot (aiogram 3). BOT_TOKEN bo'lmasa jim o'chiq turadi."""
import asyncio, logging
from datetime import timedelta
import core as C
log = logging.getLogger("xomashyo.bot")

def split(text, limit=4000):
    text = text or "-"
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            out.append(line[:limit]); line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            out.append(cur); cur = ""
        cur = (cur + "\n" + line) if cur else line
    if cur: out.append(cur)
    return out

async def run(loop):
    if not C.BOT_TOKEN:
        log.warning("BOT_TOKEN kiritilmagan — Telegram bot o'chiq.")
        return
    try:
        from aiogram import Bot, Dispatcher
        from aiogram.filters import Command, CommandObject
        from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
    except ImportError:
        log.warning("aiogram o'rnatilmagan — bot o'chiq (pip install aiogram).")
        return
    bot, dp = Bot(C.BOT_TOKEN), Dispatcher()

    async def say(m, text, **kw):
        """Telegram xabari 4096 belgidan oshmasin — uzun hisobotni bo'lib yuboradi."""
        for part in split(text):
            await m.answer(part, **kw); kw = {}

    def user_of(m): return C.row("SELECT * FROM users WHERE telegram_id=? AND is_active=1", (m.from_user.id,))
    def kb():
        if not C.WEBAPP_URL.startswith("https://"): return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Xarid kiritish", web_app=WebAppInfo(url=C.WEBAPP_URL.rstrip("/") + "/worker.html"))]])

    @dp.message(Command("start"))
    async def start(m: Message):
        await m.answer("Assalomu alaykum! Xomashyo nazorat tizimi.\n\n/link KOD — akkauntni ulash\n/app — xarid kiritish (ishchi)\n"
                       "/kassa — kassa holati\n/hisobot, /hafta, /oy, /yil — hisobotlar (xo'jayin)", reply_markup=kb())

    @dp.message(Command("link"))
    async def link(m: Message, command: CommandObject):
        try:
            u = C.link_telegram(command.args or "", m.from_user.id)
            rol = "xo'jayin" if u["role"] == "owner" else "ishchi"
            await m.answer(f"Ulandi: {u['full_name']} ({rol}).", reply_markup=kb())
        except C.AppError as e:
            await m.answer(e.msg)

    @dp.message(Command("app"))
    async def app_(m: Message):
        k = kb()
        await m.answer("Ilovani ochish:" if k else "WEBAPP_URL (https) sozlanmagan.", reply_markup=k)

    @dp.message(Command("kassa"))
    async def kassa(m: Message):
        u = user_of(m)
        if not u: return await m.answer("Avval /link KOD bilan ulaning.")
        if u["role"] == "worker":
            c = C.cash_of(u["id"])
            return await say(m, f"Avans: {C.money(c['advance'])}\nSarflandi: {C.money(c['spent'])}\nQolishi kerak: {C.money(c['remaining'])} so'm")
        await say(m, "\n".join(f"{w['full_name']}: qolishi kerak {C.money(w['remaining'])} so'm" for w in C.workers_cash(u["org_id"])) or "Ishchi yo'q.")

    def owner_report(period):
        async def h(m: Message):
            u = user_of(m)
            if not u or u["role"] != "owner": return await m.answer("Bu buyruq faqat xo'jayin uchun.")
            await say(m, C.report_text(C.row("SELECT * FROM organizations WHERE id=?", (u["org_id"],)), period))
        return h
    for cmd, per in (("hisobot", "daily"), ("hafta", "weekly"), ("oy", "monthly"), ("yil", "yearly")):
        dp.message.register(owner_report(per), Command(cmd))

    @dp.message(Command("jurnal"))
    async def jurnal(m: Message):
        u = user_of(m)
        if not u or u["role"] != "owner": return await m.answer("Bu buyruq faqat xo'jayin uchun.")
        L = C.audit_list(u["org_id"], 10)
        await say(m, "\n".join(f"[{C.local(x['created_at'])}] {x['action']}: {x['details']}" for x in L) or "Jurnal bo'sh.")

    async def send_owner(org_id, text):
        o = C.row("SELECT telegram_id FROM users WHERE org_id=? AND role='owner' AND telegram_id IS NOT NULL", (org_id,))
        if not o: return
        for part in split(text):
            await bot.send_message(o["telegram_id"], part)

    async def notify_safe(org_id, text):
        try: await send_owner(org_id, text)
        except Exception: log.exception("xo'jayinga xabar yuborilmadi")
    C.notifier = lambda org_id, text: asyncio.run_coroutine_threadsafe(notify_safe(org_id, text), loop)

    async def daily():   # har kuni 20:00 (TIMEZONE) da hisobot
        while True:
            try:
                n = C.now().astimezone(C.TZ)
                if n.hour == 20 and n.minute < 10:
                    key = n.strftime("%Y-%m-%d")
                    for org in C.rows("SELECT * FROM organizations"):
                        if C.meta_get(f"daily:{org['id']}") == key or C.sub_info(org)["status"] == "BLOCKED": continue
                        C.meta_set(f"daily:{org['id']}", key)
                        try: await send_owner(org["id"], C.report_text(org, "daily"))
                        except Exception: log.exception("kunlik hisobot yuborilmadi: org %s", org["id"])   # bitta xato boshqalarni to'xtatmasin
            except Exception:
                log.exception("kunlik hisobot xatosi")
            await asyncio.sleep(30)

    daily_task = asyncio.create_task(daily())
    log.info("Telegram bot ishga tushdi.")
    try:
        # handle_signals=False: aks holda bot uvicorn'ning Ctrl+C ishlovchisini egallab, server to'xtamay qoladi
        await dp.start_polling(bot, handle_signals=False)
    finally:
        C.notifier = None
        daily_task.cancel()
        await bot.session.close()
