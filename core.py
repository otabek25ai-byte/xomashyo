"""Xomashyo qabuli va nazorat tizimi — yadro (faqat standart kutubxona).
Ma'lumotlar bazasi, xavfsizlik, obuna, narx, xarid, kassa, hisobot, audit jurnal."""
import os, json, hmac, base64, hashlib, secrets, sqlite3, math, re, uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.parse import parse_qsl

BASE = Path(__file__).resolve().parent

def _load_env():
    p = BASE / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
_load_env()

DATA_DIR = Path(os.getenv("DATA_DIR", BASE / "data"))
DB_PATH = DATA_DIR / "xomashyo.db"
PHOTO_DIR = DATA_DIR / "photos"
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
TRIAL_DAYS = int(os.getenv("TRIAL_DAYS", "15"))
GRACE_DAYS = int(os.getenv("GRACE_DAYS", "3"))
UTC = timezone.utc
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tashkent"))
except Exception:
    TZ = timezone(timedelta(hours=5))

class AppError(Exception):
    def __init__(self, status, msg):
        self.status, self.msg = status, msg

# ---------------------------------------------------------------- vaqt
def now(): return datetime.now(UTC)
def iso(dt): return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
def parse_iso(s):
    s = str(s).strip()
    if s.endswith("Z"): s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        raise AppError(400, "Vaqt formati noto'g'ri.")
    if dt.tzinfo is None: dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
def local(s): return parse_iso(s).astimezone(TZ).strftime("%d.%m.%Y %H:%M")
def money(n): return f"{n:,.0f}".replace(",", " ")
def kgfmt(n): return f"{n:,.3f}".rstrip("0").rstrip(".").replace(",", " ")

# ---------------------------------------------------------------- baza
SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_name TEXT NOT NULL, phone TEXT DEFAULT '',
  trial_ends_at TEXT NOT NULL, paid_until TEXT NOT NULL, grace_days INTEGER NOT NULL DEFAULT 3,
  is_blocked INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER REFERENCES organizations(id),
  role TEXT NOT NULL CHECK(role IN('super_admin','owner','worker')), full_name TEXT NOT NULL,
  login TEXT UNIQUE, password_hash TEXT, telegram_id INTEGER UNIQUE, link_code TEXT, link_expires TEXT,
  token_ver INTEGER NOT NULL DEFAULT 1, is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL REFERENCES organizations(id),
  name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'kg', is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, UNIQUE(org_id,name));
CREATE TABLE IF NOT EXISTS product_prices(
  id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL REFERENCES products(id),
  price_per_kg REAL NOT NULL CHECK(price_per_kg>0), effective_from TEXT NOT NULL,
  created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_prices ON product_prices(product_id, effective_from);
CREATE TABLE IF NOT EXISTS cash_advances(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL REFERENCES organizations(id),
  worker_id INTEGER NOT NULL REFERENCES users(id), amount REAL NOT NULL CHECK(amount<>0),
  note TEXT DEFAULT '', given_at TEXT NOT NULL, given_by INTEGER REFERENCES users(id));
CREATE TABLE IF NOT EXISTS purchases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL REFERENCES organizations(id),
  worker_id INTEGER NOT NULL REFERENCES users(id), product_id INTEGER NOT NULL REFERENCES products(id),
  client_uid TEXT NOT NULL, kg REAL NOT NULL CHECK(kg>0), unit_price_locked REAL NOT NULL, total_amount REAL NOT NULL,
  photo_path TEXT, lat REAL, lng REAL, purchased_at TEXT NOT NULL, synced_at TEXT NOT NULL,
  is_offline INTEGER NOT NULL DEFAULT 0, time_flag TEXT NOT NULL DEFAULT '', UNIQUE(org_id, client_uid));
CREATE INDEX IF NOT EXISTS ix_purch ON purchases(org_id, purchased_at);
CREATE TABLE IF NOT EXISTS purchase_voids(
  id INTEGER PRIMARY KEY AUTOINCREMENT, purchase_id INTEGER NOT NULL UNIQUE REFERENCES purchases(id),
  reason TEXT NOT NULL, voided_by INTEGER REFERENCES users(id), voided_at TEXT NOT NULL, replaced_by INTEGER REFERENCES purchases(id));
CREATE TABLE IF NOT EXISTS correction_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER NOT NULL, purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  worker_id INTEGER NOT NULL REFERENCES users(id), reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  owner_note TEXT DEFAULT '', reviewed_by INTEGER, created_at TEXT NOT NULL, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER, actor_id INTEGER, actor_name TEXT NOT NULL,
  action TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
IMMUTABLE = ["audit_logs", "purchases", "product_prices", "cash_advances", "purchase_voids"]

def connect():
    c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

@contextmanager
def tx():
    c = connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except BaseException:
        try: c.execute("ROLLBACK")
        except Exception: pass
        raise
    finally:
        c.close()

def rows(sql, args=(), c=None):
    own = c is None
    c = c or connect()
    try: return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        if own: c.close()

def row(sql, args=(), c=None):
    r = rows(sql, args, c)
    return r[0] if r else None

def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True); PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    c = connect()
    c.executescript(SCHEMA)
    for t in IMMUTABLE:  # o'chirib/o'zgartirib bo'lmaydigan jadvallar (bazaning o'zida himoya)
        for op in ("UPDATE", "DELETE"):
            c.execute(f"CREATE TRIGGER IF NOT EXISTS imm_{t}_{op.lower()} BEFORE {op} ON {t} "
                      f"BEGIN SELECT RAISE(ABORT,'IMMUTABLE_TABLE'); END")
    if not row("SELECT id FROM users WHERE role='super_admin'", c=c):
        login = os.getenv("SUPERADMIN_LOGIN", "admin")
        env_pw = os.getenv("SUPERADMIN_PASSWORD")
        pw = env_pw or secrets.token_urlsafe(9)
        c.execute("INSERT INTO users(role,full_name,login,password_hash,created_at) VALUES('super_admin','Super Admin',?,?,?)",
                  (login, hash_pw(pw), iso(now())))
        print(f"\n=== SUPER-ADMIN yaratildi ===\n login: {login}\n parol: {'(.env dagi SUPERADMIN_PASSWORD)' if env_pw else pw}\n")
    c.close()

# ---------------------------------------------------------------- xavfsizlik
def _secret():
    s = os.getenv("SECRET_KEY")
    if s: return s.encode()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = DATA_DIR / "secret.key"
    if not f.exists(): f.write_text(secrets.token_hex(32))
    return f.read_text().strip().encode()

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 200_000).hex()}"

def check_pw(pw, stored):
    try:
        salt, h = stored.split("$")
        return hmac.compare_digest(hash_pw(pw, salt).split("$")[1], h)
    except Exception:
        return False

def _b64(b): return base64.urlsafe_b64encode(b).decode().rstrip("=")
def _unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def make_token(user, ttl=7 * 86400):
    body = _b64(json.dumps({"u": user["id"], "v": user["token_ver"], "e": int(now().timestamp()) + ttl}).encode())
    return body + "." + _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())

def user_from_token(token):
    try:
        body, sig = token.split(".")
        if not hmac.compare_digest(sig, _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())): return None
        p = json.loads(_unb64(body))
        if p["e"] < now().timestamp(): return None
        u = row("SELECT * FROM users WHERE id=?", (p["u"],))
        if not u or not u["is_active"] or u["token_ver"] != p["v"]: return None
        u["org"] = row("SELECT * FROM organizations WHERE id=?", (u["org_id"],)) if u["org_id"] else None
        return u
    except Exception:
        return None

_attempts = {}
def _recent(key, window):
    t = now().timestamp()
    lst = [x for x in _attempts.get(key, []) if t - x < window]
    if lst: _attempts[key] = lst
    else: _attempts.pop(key, None)        # xotira cheksiz o'smasin
    return lst

def _rate_check(key, limit=10, window=300):
    if len(_recent(key, window)) >= limit:
        raise AppError(429, "Juda ko'p urinish. Bir necha daqiqadan keyin qayta urinib ko'ring.")

def _rate_fail(key):
    _attempts.setdefault(key, []).append(now().timestamp())

def login(login_, password, ip="-"):
    key = f"{ip}:{(login_ or '').strip().lower()}"
    _rate_check(key)                       # faqat XATO urinishlar sanaladi
    u = row("SELECT * FROM users WHERE login=?", ((login_ or "").strip(),))
    if not u or not u["is_active"] or not check_pw(password or "", u["password_hash"] or ""):
        _rate_fail(key)
        raise AppError(401, "Login yoki parol noto'g'ri.")
    _attempts.pop(key, None)
    return {"token": make_token(u), "role": u["role"], "name": u["full_name"]}

def verify_init_data(init_data, max_age=86400):
    """Telegram Mini App initData imzosini tekshiradi."""
    if not BOT_TOKEN: raise AppError(400, "BOT_TOKEN sozlanmagan.")
    d = dict(parse_qsl(init_data, keep_blank_values=True))
    h = d.pop("hash", None)
    check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not h or not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), h):
        raise AppError(401, "Telegram imzosi noto'g'ri.")
    try:
        if now().timestamp() - int(d.get("auth_date", 0)) > max_age: raise AppError(401, "Telegram sessiyasi eskirgan.")
        user = json.loads(d["user"])
        int(user["id"])
    except AppError:
        raise
    except Exception:
        raise AppError(400, "Telegram ma'lumoti noto'g'ri.")
    return user

def login_telegram(init_data):
    tg = verify_init_data(init_data)
    u = row("SELECT * FROM users WHERE telegram_id=?", (tg["id"],))
    if not u or not u["is_active"]:
        raise AppError(401, "Telegram akkaunt tizimga ulanmagan. Xo'jayindan ulash kodini oling va botga /link KOD yuboring.")
    return {"token": make_token(u), "role": u["role"], "name": u["full_name"]}

def new_link_code(user_id):
    with tx() as c:
        while True:   # bir vaqtda ikki foydalanuvchida bir xil kod bo'lmasin
            code = f"{secrets.randbelow(10**6):06d}"
            if not row("SELECT id FROM users WHERE link_code=? AND link_expires>? AND id<>?", (code, iso(now()), user_id), c): break
        c.execute("UPDATE users SET link_code=?, link_expires=? WHERE id=?", (code, iso(now() + timedelta(minutes=30)), user_id))
    return code

def link_telegram(code, tg_id):
    key = f"tglink:{tg_id}"
    _rate_check(key, limit=5, window=600)          # 6 xonali kodni terib topishga yo'l qo'ymaslik
    code = (code or "").strip()
    with tx() as c:
        u = row("SELECT * FROM users WHERE link_code=? AND link_expires>?", (code, iso(now())), c) if re.fullmatch(r"\d{6}", code) else None
        if not u:
            _rate_fail(key)
            raise AppError(404, "Kod noto'g'ri yoki muddati tugagan.")
        if row("SELECT id FROM users WHERE telegram_id=? AND id<>?", (tg_id, u["id"]), c):
            raise AppError(409, "Bu Telegram akkaunt boshqa foydalanuvchiga ulangan.")
        c.execute("UPDATE users SET telegram_id=?, link_code=NULL, link_expires=NULL WHERE id=?", (tg_id, u["id"]))
        audit(c, u["org_id"], u, "TELEGRAM_LINKED", f"{u['full_name']}: Telegram akkaunt ulandi")
    return u

# ---------------------------------------------------------------- audit (o'chirilmaydigan, zanjirli xesh)
def audit(c, org_id, actor, action, details):
    last = c.execute("SELECT hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else "GENESIS"
    ts = iso(now())
    aid = actor["id"] if actor else None
    name = actor["full_name"] if actor else "SYSTEM"
    h = hashlib.sha256(f"{prev}|{org_id}|{aid}|{name}|{action}|{details}|{ts}".encode()).hexdigest()
    c.execute("INSERT INTO audit_logs(org_id,actor_id,actor_name,action,details,created_at,prev_hash,hash) VALUES(?,?,?,?,?,?,?,?)",
              (org_id, aid, name, action, details, ts, prev, h))

def verify_chain():
    prev, n = "GENESIS", 0
    for r in rows("SELECT * FROM audit_logs ORDER BY id"):
        h = hashlib.sha256(f"{prev}|{r['org_id']}|{r['actor_id']}|{r['actor_name']}|{r['action']}|{r['details']}|{r['created_at']}".encode()).hexdigest()
        if r["prev_hash"] != prev or r["hash"] != h: return {"ok": False, "checked": n, "broken_at": r["id"]}
        prev, n = h, n + 1
    return {"ok": True, "checked": n, "broken_at": None}

def audit_list(org_id, limit=200):
    if org_id is None:
        return rows("SELECT id,org_id,actor_name,action,details,created_at FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,))
    return rows("SELECT id,actor_name,action,details,created_at FROM audit_logs WHERE org_id=? ORDER BY id DESC LIMIT ?", (org_id, limit))

# ---------------------------------------------------------------- obuna
def _status(org, at, manual=True):
    paid = parse_iso(org["paid_until"])
    if manual and org["is_blocked"]: return "BLOCKED"
    if at <= paid: return "TRIAL" if paid <= parse_iso(org["trial_ends_at"]) else "ACTIVE"
    if at <= paid + timedelta(days=org["grace_days"]): return "GRACE_PERIOD"
    return "BLOCKED"

def sub_info(org):
    n = now(); paid = parse_iso(org["paid_until"])
    return {"status": _status(org, n), "paid_until": org["paid_until"], "grace_days": org["grace_days"],
            "grace_until": iso(paid + timedelta(days=org["grace_days"])), "days_left": math.ceil((paid - n).total_seconds() / 86400),
            "blocked_manual": bool(org["is_blocked"])}

def assert_writable(org):
    if _status(org, now()) == "BLOCKED":
        raise AppError(403, "Obuna muddati va grace period tugagan yoki tizim bloklangan. To'lovni amalga oshiring.")

# ---------------------------------------------------------------- mahsulot va narx
def price_at(c, product_id, at_iso):
    r = c.execute("SELECT price_per_kg FROM product_prices WHERE product_id=? AND effective_from<=? ORDER BY effective_from DESC,id DESC LIMIT 1",
                  (product_id, at_iso)).fetchone()
    if not r:
        r = c.execute("SELECT price_per_kg FROM product_prices WHERE product_id=? ORDER BY effective_from,id LIMIT 1", (product_id,)).fetchone()
    return r["price_per_kg"]

def list_products(org_id, only_active=False, c=None):
    own = c is None
    c = c or connect()
    try:
        out, t = [], iso(now())
        for p in rows("SELECT * FROM products WHERE org_id=? " + ("AND is_active=1 " if only_active else "") + "ORDER BY id", (org_id,), c):
            p["price"] = price_at(c, p["id"], t)
            # bir vaqtga bir necha narx qo'yilsa, eng oxirgi kiritilgani amal qiladi (price_at bilan bir xil tartib)
            p["next_price"] = row("SELECT price_per_kg,effective_from FROM product_prices WHERE product_id=? AND effective_from>? "
                                  "ORDER BY effective_from, id DESC LIMIT 1", (p["id"], t), c)
            out.append(p)
        return out
    finally:
        if own: c.close()

def _num(v, err):
    try: v = float(v)
    except Exception: raise AppError(400, err)
    if not math.isfinite(v): raise AppError(400, err)   # NaN / Infinity ni rad etish
    return v

def _need_price(v):
    v = _num(v, "Narx noto'g'ri.")
    if not (0 < v < 1e9): raise AppError(400, "Narx 0 dan katta bo'lishi kerak.")
    return v

def add_product(owner, name, price, unit="kg"):
    name = (name or "").strip(); price = _need_price(price)
    if not name: raise AppError(400, "Mahsulot nomini kiriting.")
    if len(name) > 100: raise AppError(400, "Mahsulot nomi juda uzun (100 belgigacha).")
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        if row("SELECT id FROM products WHERE org_id=? AND name=?", (owner["org_id"], name), c): raise AppError(409, "Bunday mahsulot allaqachon bor.")
        t = iso(now())
        pid = c.execute("INSERT INTO products(org_id,name,unit,created_at) VALUES(?,?,?,?)", (owner["org_id"], name, unit, t)).lastrowid
        c.execute("INSERT INTO product_prices(product_id,price_per_kg,effective_from,created_by,created_at) VALUES(?,?,?,?,?)", (pid, price, t, owner["id"], t))
        audit(c, owner["org_id"], owner, "PRODUCT_ADDED", f"{name}: {money(price)} so'm/kg")
    return pid

def set_price(owner, product_id, price, effective_from=None):
    price = _need_price(price)
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        p = row("SELECT * FROM products WHERE id=? AND org_id=?", (product_id, owner["org_id"]), c)
        if not p: raise AppError(404, "Mahsulot topilmadi.")
        n = now(); eff = parse_iso(effective_from) if effective_from else n
        if eff < n - timedelta(minutes=2): raise AppError(400, "Narxni o'tgan vaqtga o'zgartirib bo'lmaydi.")
        old = price_at(c, product_id, iso(n))
        c.execute("INSERT INTO product_prices(product_id,price_per_kg,effective_from,created_by,created_at) VALUES(?,?,?,?,?)",
                  (product_id, price, iso(eff), owner["id"], iso(n)))
        audit(c, owner["org_id"], owner, "PRICE_UPDATED", f"{p['name']}: {money(old)} -> {money(price)} so'm/kg (kuchga kirish: {local(iso(eff))})")

def toggle_product(owner, product_id, active):
    with tx() as c:
        p = row("SELECT * FROM products WHERE id=? AND org_id=?", (product_id, owner["org_id"]), c)
        if not p: raise AppError(404, "Mahsulot topilmadi.")
        c.execute("UPDATE products SET is_active=? WHERE id=?", (1 if active else 0, product_id))
        audit(c, owner["org_id"], owner, "PRODUCT_ACTIVE" if active else "PRODUCT_DISABLED", p["name"])

def price_history(owner, product_id):
    if not row("SELECT id FROM products WHERE id=? AND org_id=?", (product_id, owner["org_id"])): raise AppError(404, "Mahsulot topilmadi.")
    return rows("SELECT pp.price_per_kg, pp.effective_from, u.full_name AS by FROM product_prices pp LEFT JOIN users u ON u.id=pp.created_by WHERE product_id=? ORDER BY effective_from DESC,pp.id DESC", (product_id,))

# ---------------------------------------------------------------- ishchilar
def add_worker(owner, full_name, login_=None, password=None):
    full_name = (full_name or "").strip()
    login_ = (login_ or "").strip() or None
    if not full_name: raise AppError(400, "Ism kiriting.")
    if len(full_name) > 100: raise AppError(400, "Ism juda uzun.")
    if bool(login_) != bool(password): raise AppError(400, "Login va parolni birga kiriting (yoki ikkalasini ham bo'sh qoldiring).")
    if password and len(password) < 6: raise AppError(400, "Parol kamida 6 belgi bo'lsin.")
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        if login_ and row("SELECT id FROM users WHERE login=?", (login_.strip(),), c): raise AppError(409, "Bu login band.")
        wid = c.execute("INSERT INTO users(org_id,role,full_name,login,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                        (owner["org_id"], "worker", full_name, login_.strip() if login_ else None, hash_pw(password) if password else None, iso(now()))).lastrowid
        audit(c, owner["org_id"], owner, "WORKER_ADDED", full_name)
    return wid, new_link_code(wid)

def worker_set_active(owner, worker_id, active):
    with tx() as c:
        w = row("SELECT * FROM users WHERE id=? AND org_id=? AND role='worker'", (worker_id, owner["org_id"]), c)
        if not w: raise AppError(404, "Ishchi topilmadi.")
        c.execute("UPDATE users SET is_active=?, token_ver=token_ver+1 WHERE id=?", (1 if active else 0, worker_id))
        audit(c, owner["org_id"], owner, "WORKER_ENABLED" if active else "WORKER_DISABLED", w["full_name"])

def set_password(admin_user, target_id, password):
    if len(password) < 6: raise AppError(400, "Parol kamida 6 belgi bo'lsin.")
    with tx() as c:
        t = row("SELECT * FROM users WHERE id=?", (target_id,), c)
        if not t or (admin_user["role"] == "owner" and (t["org_id"] != admin_user["org_id"] or t["role"] != "worker")):
            raise AppError(404, "Foydalanuvchi topilmadi.")
        c.execute("UPDATE users SET password_hash=?, token_ver=token_ver+1 WHERE id=?", (hash_pw(password), target_id))
        audit(c, t["org_id"], admin_user, "PASSWORD_RESET", t["full_name"])

def change_own_password(user, old, new):
    if user["role"] == "worker": raise AppError(403, "Ishchi parolini xo'jayin o'zgartiradi.")
    if not check_pw(old, user["password_hash"] or ""): raise AppError(400, "Eski parol noto'g'ri.")
    if len(new) < 6: raise AppError(400, "Parol kamida 6 belgi bo'lsin.")
    with tx() as c:
        c.execute("UPDATE users SET password_hash=?, token_ver=token_ver+1 WHERE id=?", (hash_pw(new), user["id"]))
        audit(c, user["org_id"], user, "PASSWORD_CHANGED", user["full_name"])

# ---------------------------------------------------------------- kassa
def advance(owner, worker_id, amount, note=""):
    amount = _num(amount, "Summa noto'g'ri.")
    if amount == 0 or abs(amount) > 1e12: raise AppError(400, "Summa noto'g'ri.")
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        w = row("SELECT * FROM users WHERE id=? AND org_id=? AND role='worker'", (worker_id, owner["org_id"]), c)
        if not w: raise AppError(404, "Ishchi topilmadi.")
        c.execute("INSERT INTO cash_advances(org_id,worker_id,amount,note,given_at,given_by) VALUES(?,?,?,?,?,?)",
                  (owner["org_id"], worker_id, amount, note.strip()[:200], iso(now()), owner["id"]))
        audit(c, owner["org_id"], owner, "ADVANCE_GIVEN" if amount > 0 else "CASH_RETURNED",
              f"{w['full_name']}: {'+' if amount > 0 else ''}{money(amount)} so'm. {note.strip()[:100]}")

def workers_cash(org_id, c=None):
    out = rows("""SELECT u.id, u.full_name, u.is_active, u.login, u.telegram_id IS NOT NULL AS tg_linked,
        COALESCE((SELECT SUM(amount) FROM cash_advances a WHERE a.worker_id=u.id),0) AS advance,
        COALESCE((SELECT SUM(p.total_amount) FROM purchases p WHERE p.worker_id=u.id AND NOT EXISTS
                  (SELECT 1 FROM purchase_voids v WHERE v.purchase_id=p.id)),0) AS spent
        FROM users u WHERE u.org_id=? AND u.role='worker' ORDER BY u.id""", (org_id,), c)
    for w in out: w["remaining"] = w["advance"] - w["spent"]
    return out

def cash_of(worker_id):
    r = row("""SELECT COALESCE((SELECT SUM(amount) FROM cash_advances WHERE worker_id=?),0) AS advance,
      COALESCE((SELECT SUM(p.total_amount) FROM purchases p WHERE p.worker_id=? AND NOT EXISTS
                (SELECT 1 FROM purchase_voids v WHERE v.purchase_id=p.id)),0) AS spent""", (worker_id, worker_id))
    r["remaining"] = r["advance"] - r["spent"]
    return r

# ---------------------------------------------------------------- xarid
_MAGIC = {"jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "webp": (b"RIFF",)}

def _decode_photo(data_url):
    """Rasmni tekshiradi va baytlarini qaytaradi (diskka yozmaydi)."""
    if len(data_url or "") > 2_800_000: raise AppError(400, "Rasm hajmi 2 MB dan oshmasin.")
    m = re.match(r"^data:image/(jpeg|png|webp);base64,(.+)$", data_url or "", re.S)
    if not m: raise AppError(400, "Rasm formati noto'g'ri.")
    try: raw = base64.b64decode(m.group(2), validate=True)
    except Exception: raise AppError(400, "Rasm buzilgan.")
    if len(raw) > 2_000_000: raise AppError(400, "Rasm hajmi 2 MB dan oshmasin.")
    if not raw.startswith(_MAGIC[m.group(1)]) or (m.group(1) == "webp" and raw[8:12] != b"WEBP"):
        raise AppError(400, "Fayl rasm emas.")
    return m.group(1), raw

def _write_photo(org_id, ext, raw):
    d = PHOTO_DIR / str(org_id); d.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (d / name).write_bytes(raw)
    return f"{org_id}/{name}"

PUB = "p.id,p.worker_id,p.product_id,p.client_uid,p.kg,p.unit_price_locked,p.total_amount,p.photo_path IS NOT NULL AS has_photo,p.lat,p.lng,p.purchased_at,p.synced_at,p.is_offline,p.time_flag"

ONLINE_MAX_DELAY = timedelta(minutes=10)

def _coord(v, lim):
    try: v = float(v)
    except Exception: return None
    return v if math.isfinite(v) and -lim <= v <= lim else None

def create_purchase(user, d):
    uid = str(d.get("client_uid") or "").strip()
    if not (8 <= len(uid) <= 64) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", uid): raise AppError(400, "client_uid noto'g'ri.")
    kg = _num(d.get("kg"), "Vazn noto'g'ri.")
    kg = round(kg, 3)
    if not (0 < kg <= 100000): raise AppError(400, "Vazn (kg) 0 dan katta bo'lishi kerak.")
    lat, lng = _coord(d.get("lat"), 90), _coord(d.get("lng"), 180)
    if lat is None or lng is None: lat = lng = None          # yarim koordinata saqlanmaydi
    photo = _decode_photo(d["photo"]) if d.get("photo") else None   # avval tekshiramiz, diskka keyin yozamiz
    photo_path = None
    try:
        with tx() as c:
            dup = row(f"SELECT {PUB} FROM purchases p WHERE org_id=? AND client_uid=?", (user["org_id"], uid), c)
            if dup:
                if dup["worker_id"] != user["id"]: raise AppError(409, "client_uid band.")
                return dup, False          # takroriy yuborish — idempotent (rasm qayta yozilmaydi)
            org = row("SELECT * FROM organizations WHERE id=?", (user["org_id"],), c)
            n = now(); p_at = parse_iso(d["purchased_at"]) if d.get("purchased_at") else n
            offline = bool(d.get("is_offline"))
            flag = ""
            if p_at > n + timedelta(minutes=5): p_at, flag = n, "future_time"
            elif not offline:
                # Onlayn xarid vaqtini SERVER belgilaydi: ishchi vaqtni orqaga surib eski (qimmat) narxni ololmaydi.
                # Juda kech kelgan "onlayn" yozuv aslida oflayn bo'lgan — shunday belgilanadi.
                if n - p_at > ONLINE_MAX_DELAY: offline = True
                else: p_at = n
            if flag == "" and n - p_at > timedelta(hours=72): flag = "stale_time"
            if _status(org, n) == "BLOCKED" and (org["is_blocked"] or not (offline and _status(org, p_at, manual=False) != "BLOCKED")):
                raise AppError(403, "Obuna muddati tugagan. Tizim bloklangan.")
            prod = row("SELECT * FROM products WHERE id=? AND org_id=?", (d.get("product_id"), user["org_id"]), c)
            if not prod or not prod["is_active"]: raise AppError(404, "Mahsulot topilmadi yoki o'chirilgan.")
            price = price_at(c, prod["id"], iso(p_at))
            total = float(round(kg * price))
            if photo: photo_path = _write_photo(user["org_id"], *photo)
            pid = c.execute("""INSERT INTO purchases(org_id,worker_id,product_id,client_uid,kg,unit_price_locked,total_amount,photo_path,lat,lng,
                               purchased_at,synced_at,is_offline,time_flag) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (user["org_id"], user["id"], prod["id"], uid, kg, price, total, photo_path, lat, lng, iso(p_at), iso(n), int(offline), flag)).lastrowid
            audit(c, user["org_id"], user, "PURCHASE_CREATED",
                  f"#{pid} {prod['name']}: {kgfmt(kg)} kg x {money(price)} = {money(total)} so'm ({local(iso(p_at))}, {'oflayn' if offline else 'onlayn'}, GPS: {'bor' if lat is not None else 'yoq'})")
            return row(f"SELECT {PUB} FROM purchases p WHERE id=?", (pid,), c), True
    except BaseException:
        if photo_path:                      # tranzaksiya bekor bo'lsa, yetim fayl qolmasin
            try: (PHOTO_DIR / photo_path).unlink()
            except Exception: pass
        raise

def worker_purchases(user, limit=60):
    return rows(f"""SELECT {PUB}, pr.name AS product, v.id IS NOT NULL AS voided, v.reason AS void_reason,
        (SELECT status FROM correction_requests cr WHERE cr.purchase_id=p.id ORDER BY cr.id DESC LIMIT 1) AS corr_status
        FROM purchases p JOIN products pr ON pr.id=p.product_id LEFT JOIN purchase_voids v ON v.purchase_id=p.id
        WHERE p.worker_id=? ORDER BY p.purchased_at DESC,p.id DESC LIMIT ?""", (user["id"], limit))

def owner_purchases(org_id, start=None, end=None, worker_id=None, product_id=None, limit=500):
    q = f"""SELECT {PUB}, pr.name AS product, u.full_name AS worker, v.id IS NOT NULL AS voided, v.reason AS void_reason
        FROM purchases p JOIN products pr ON pr.id=p.product_id JOIN users u ON u.id=p.worker_id
        LEFT JOIN purchase_voids v ON v.purchase_id=p.id WHERE p.org_id=?"""
    a = [org_id]
    if start: q += " AND p.purchased_at>=?"; a.append(iso(parse_iso(start)))
    if end: q += " AND p.purchased_at<?"; a.append(iso(parse_iso(end)))
    if worker_id: q += " AND p.worker_id=?"; a.append(worker_id)
    if product_id: q += " AND p.product_id=?"; a.append(product_id)
    return rows(q + " ORDER BY p.purchased_at DESC,p.id DESC LIMIT ?", a + [limit])

def photo_file(user, purchase_id):
    p = row("SELECT org_id,photo_path,worker_id FROM purchases WHERE id=?", (purchase_id,))
    if not p or not p["photo_path"] or p["org_id"] != user["org_id"] or (user["role"] == "worker" and p["worker_id"] != user["id"]):
        raise AppError(404, "Rasm topilmadi.")
    f = (PHOTO_DIR / p["photo_path"]).resolve()
    if PHOTO_DIR.resolve() not in f.parents or not f.exists(): raise AppError(404, "Rasm topilmadi.")
    return f

# ---------------------------------------------------------------- bekor qilish / tuzatish so'rovlari
def _void(c, owner, purchase, reason, new_kg=None, cid=None):
    p = purchase
    if row("SELECT id FROM purchase_voids WHERE purchase_id=?", (p["id"],), c): raise AppError(409, "Bu xarid allaqachon bekor qilingan.")
    new_id = None
    if new_kg is not None:
        new_kg = round(_num(new_kg, "Yangi vazn noto'g'ri."), 3)
        if not (0 < new_kg <= 100000): raise AppError(400, "Yangi vazn noto'g'ri.")
        new_id = c.execute("""INSERT INTO purchases(org_id,worker_id,product_id,client_uid,kg,unit_price_locked,total_amount,photo_path,lat,lng,
            purchased_at,synced_at,is_offline,time_flag) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,'corrected')""",
            (p["org_id"], p["worker_id"], p["product_id"], f"corr-{p['id']}-{uuid.uuid4().hex[:8]}", new_kg, p["unit_price_locked"],
             float(round(new_kg * p["unit_price_locked"])), p["photo_path"], p["lat"], p["lng"], p["purchased_at"], iso(now()))).lastrowid
    c.execute("INSERT INTO purchase_voids(purchase_id,reason,voided_by,voided_at,replaced_by) VALUES(?,?,?,?,?)",
              (p["id"], reason, owner["id"], iso(now()), new_id))
    audit(c, p["org_id"], owner, "PURCHASE_CORRECTED" if new_id else "PURCHASE_VOIDED",
          f"#{p['id']} ({kgfmt(p['kg'])} kg, {money(p['total_amount'])} so'm) bekor qilindi" + (f"; yangi #{new_id}: {kgfmt(new_kg)} kg" if new_id else "") + f". Sabab: {reason}")

def void_purchase(owner, purchase_id, reason, new_kg=None):
    reason = (reason or "").strip()
    if not reason: raise AppError(400, "Sababni yozing.")
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        p = row("SELECT * FROM purchases WHERE id=? AND org_id=?", (purchase_id, owner["org_id"]), c)
        if not p: raise AppError(404, "Xarid topilmadi.")
        _void(c, owner, p, reason[:300], new_kg)
        # shu xarid bo'yicha kutayotgan ishchi so'rovlari ham yopiladi
        c.execute("UPDATE correction_requests SET status='approved', owner_note=?, reviewed_by=?, reviewed_at=? WHERE purchase_id=? AND status='pending'",
                  ("Xo'jayin xaridni o'zi bekor qildi/to'g'riladi", owner["id"], iso(now()), purchase_id))

def request_correction(worker, purchase_id, reason):
    reason = reason or ""
    if len(reason.strip()) < 3: raise AppError(400, "Sababni yozing.")
    with tx() as c:
        p = row("SELECT * FROM purchases WHERE id=? AND worker_id=?", (purchase_id, worker["id"]), c)
        if not p: raise AppError(404, "Xarid topilmadi.")
        if row("SELECT id FROM purchase_voids WHERE purchase_id=?", (purchase_id,), c): raise AppError(409, "Bu xarid allaqachon bekor qilingan.")
        if row("SELECT id FROM correction_requests WHERE purchase_id=? AND status='pending'", (purchase_id,), c): raise AppError(409, "So'rov allaqachon yuborilgan.")
        c.execute("INSERT INTO correction_requests(org_id,purchase_id,worker_id,reason,created_at) VALUES(?,?,?,?,?)",
                  (worker["org_id"], purchase_id, worker["id"], reason.strip()[:300], iso(now())))
        audit(c, worker["org_id"], worker, "CORRECTION_REQUESTED", f"#{purchase_id}: {reason.strip()[:100]}")
    notify_owner(worker["org_id"], f"Tuzatish so'rovi: {worker['full_name']} — xarid #{purchase_id}\nSabab: {reason.strip()[:200]}")

def list_corrections(org_id, status=None):
    q = """SELECT cr.*, u.full_name AS worker, p.kg, p.total_amount, pr.name AS product, p.purchased_at
           FROM correction_requests cr JOIN users u ON u.id=cr.worker_id JOIN purchases p ON p.id=cr.purchase_id
           JOIN products pr ON pr.id=p.product_id WHERE cr.org_id=?"""
    a = [org_id]
    if status: q += " AND cr.status=?"; a.append(status)
    return rows(q + " ORDER BY cr.id DESC LIMIT 200", a)

def resolve_correction(owner, cid, action, new_kg=None, note=""):
    note = (note or "").strip()
    with tx() as c:
        assert_writable(row("SELECT * FROM organizations WHERE id=?", (owner["org_id"],), c))
        cr = row("SELECT * FROM correction_requests WHERE id=? AND org_id=?", (cid, owner["org_id"]), c)
        if not cr or cr["status"] != "pending": raise AppError(404, "So'rov topilmadi yoki ko'rib chiqilgan.")
        if action == "reject":
            status = "rejected"
            audit(c, owner["org_id"], owner, "CORRECTION_REJECTED", f"so'rov #{cid} (xarid #{cr['purchase_id']}). {note[:100]}")
        elif action in ("void", "correct"):
            p = row("SELECT * FROM purchases WHERE id=?", (cr["purchase_id"],), c)
            if action == "correct" and new_kg is None: raise AppError(400, "Yangi vaznni kiriting.")
            _void(c, owner, p, f"Ishchi so'rovi: {cr['reason']}", new_kg if action == "correct" else None)
            status = "approved"
        else:
            raise AppError(400, "Noto'g'ri amal.")
        c.execute("UPDATE correction_requests SET status=?, owner_note=?, reviewed_by=?, reviewed_at=? WHERE id=?",
                  (status, note[:200], owner["id"], iso(now()), cid))

# ---------------------------------------------------------------- hisobotlar
def period_bounds(period, d):
    if period == "daily": s, e = d, d + timedelta(days=1)
    elif period == "weekly": s = d - timedelta(days=d.weekday()); e = s + timedelta(days=7)
    elif period == "monthly": s = d.replace(day=1); e = (s + timedelta(days=32)).replace(day=1)
    elif period == "yearly": s, e = d.replace(month=1, day=1), date(d.year + 1, 1, 1)
    else: raise AppError(400, "Davr noto'g'ri (daily/weekly/monthly/yearly).")
    return s, e

def _utc(d): return iso(datetime(d.year, d.month, d.day, tzinfo=TZ))

def report(org_id, period="daily", d=None, worker_id=None):
    d = d or now().astimezone(TZ).date()
    s, e = period_bounds(period, d)
    q = """SELECT p.kg,p.total_amount,pr.name AS product,u.full_name AS worker,v.id IS NOT NULL AS voided
           FROM purchases p JOIN products pr ON pr.id=p.product_id JOIN users u ON u.id=p.worker_id
           LEFT JOIN purchase_voids v ON v.purchase_id=p.id WHERE p.org_id=? AND p.purchased_at>=? AND p.purchased_at<?"""
    a = [org_id, _utc(s), _utc(e)]
    if worker_id: q += " AND p.worker_id=?"; a.append(worker_id)
    by_p, by_w, tk, ts, cnt, voided = {}, {}, 0.0, 0.0, 0, 0
    for r in rows(q, a):
        if r["voided"]: voided += 1; continue
        for grp, key in ((by_p, r["product"]), (by_w, r["worker"])):
            g = grp.setdefault(key, {"name": key, "kg": 0.0, "sum": 0.0, "count": 0})
            g["kg"] += r["kg"]; g["sum"] += r["total_amount"]; g["count"] += 1
        tk += r["kg"]; ts += r["total_amount"]; cnt += 1
    srt = lambda g: sorted(({**x, "kg": round(x["kg"], 3)} for x in g.values()), key=lambda x: -x["sum"])
    cash = [w for w in workers_cash(org_id) if not worker_id or w["id"] == int(worker_id)]
    return {"period": period, "from": s.isoformat(), "to": (e - timedelta(days=1)).isoformat(), "by_product": srt(by_p), "by_worker": srt(by_w),
            "total_kg": round(tk, 3), "total_sum": ts, "count": cnt, "voided": voided,
            "cash": {"advance": sum(w["advance"] for w in cash), "spent": sum(w["spent"] for w in cash), "remaining": sum(w["remaining"] for w in cash), "workers": cash}}

def report_text(org, period="daily", d=None):
    r = report(org["id"], period, d)
    title = {"daily": "KUNLIK", "weekly": "HAFTALIK", "monthly": "OYLIK", "yearly": "YILLIK"}[period]
    L = [f"{title} HISOBOT — {org['name']}", f"Davr: {r['from']}" + (f" … {r['to']}" if r["from"] != r["to"] else "")]
    if not r["count"]: L.append("Bu davrda xarid kiritilmagan.")
    for x in r["by_product"]: L.append(f"• {x['name']}: {kgfmt(x['kg'])} kg — {money(x['sum'])} so'm")
    L.append(f"Jami: {kgfmt(r['total_kg'])} kg | {money(r['total_sum'])} so'm | {r['count']} ta xarid")
    if r["by_worker"] and len(r["by_worker"]) > 1:
        L.append("Ishchilar: " + "; ".join(f"{x['name']} {money(x['sum'])}" for x in r["by_worker"]))
    L.append("— KASSA —")
    for w in r["cash"]["workers"]:
        L.append(f"{w['full_name']}: avans {money(w['advance'])} | sarf {money(w['spent'])} | qolishi kerak {money(w['remaining'])}")
    L.append(f"Jami qo'lda qolishi kerak: {money(r['cash']['remaining'])} so'm")
    si = sub_info(org)
    if si["status"] in ("TRIAL", "ACTIVE") and si["days_left"] <= 5: L.append(f"Obuna tugashiga {si['days_left']} kun qoldi.")
    if si["status"] == "GRACE_PERIOD": L.append(f"DIQQAT: obuna muddati tugagan. Grace period: {si['grace_until'][:10]} gacha.")
    return "\n".join(L)

def report_csv(org_id, start, end):
    import csv, io
    out = io.StringIO(); w = csv.writer(out)
    w.writerow(["ID", "Vaqt", "Ishchi", "Mahsulot", "Kg", "Narx (so'm/kg)", "Summa", "Oflayn", "GPS", "Bekor qilingan", "Belgi"])
    for p in reversed(owner_purchases(org_id, start, end, limit=100000)):
        w.writerow([p["id"], local(p["purchased_at"]), p["worker"], p["product"], p["kg"], p["unit_price_locked"], p["total_amount"],
                    "ha" if p["is_offline"] else "yo'q", f"{p['lat']},{p['lng']}" if p["lat"] is not None else "", "ha" if p["voided"] else "", p["time_flag"]])
    return "\ufeff" + out.getvalue()

# ---------------------------------------------------------------- aqlli ogohlantirishlar
def alerts(org):
    out, oid, n = [], org["id"], now()
    def add(level, text): out.append({"level": level, "text": text})
    si = sub_info(org)
    if si["status"] == "GRACE_PERIOD": add("danger", f"Obuna muddati tugagan! {si['grace_until'][:10]} dan keyin tizim bloklanadi.")
    elif si["status"] == "BLOCKED": add("danger", "Tizim bloklangan. To'lov qiling.")
    elif si["days_left"] <= 3: add("warn", f"Obuna tugashiga {si['days_left']} kun qoldi.")
    for w in workers_cash(oid):
        if not w["is_active"]: continue
        if w["remaining"] < 0: add("danger", f"{w['full_name']}: kassa manfiy ({money(w['remaining'])} so'm) — avansdan ko'p xarid kiritilgan.")
        elif w["advance"] > 0 and w["remaining"] < 0.1 * w["advance"]: add("warn", f"{w['full_name']}: kassada oz qoldi ({money(w['remaining'])} so'm).")
    recent = rows("""SELECT p.id,p.kg,p.product_id,p.purchased_at,p.synced_at,p.is_offline,p.time_flag,p.lat,pr.name AS product,u.full_name AS worker
        FROM purchases p JOIN products pr ON pr.id=p.product_id JOIN users u ON u.id=p.worker_id
        WHERE p.org_id=? AND p.purchased_at>=? AND NOT EXISTS(SELECT 1 FROM purchase_voids v WHERE v.purchase_id=p.id)""", (oid, iso(n - timedelta(days=30))))
    week = iso(n - timedelta(days=7))
    hist = {}
    for r in recent:
        if r["purchased_at"] < week: hist.setdefault(r["product_id"], []).append(r["kg"])
    for r in recent:
        if r["purchased_at"] >= week:
            h = hist.get(r["product_id"], [])
            if len(h) >= 5 and r["kg"] > 3 * (sum(h) / len(h)):
                add("warn", f"G'ayrioddiy katta vazn: {r['worker']} — {r['product']} {kgfmt(r['kg'])} kg (odatdagi o'rtacha {kgfmt(sum(h) / len(h))} kg), xarid #{r['id']}.")
    flagged = [r for r in recent if r["time_flag"] in ("future_time", "stale_time") and r["purchased_at"] >= week]
    if flagged: add("warn", f"Oxirgi 7 kunda {len(flagged)} ta xaridning vaqti shubhali (telefon soati noto'g'ri yoki juda eski oflayn yozuv).")
    late = [r for r in recent if r["is_offline"] and r["synced_at"] >= week and parse_iso(r["synced_at"]) - parse_iso(r["purchased_at"]) > timedelta(hours=24)]
    if late: add("info", f"{len(late)} ta oflayn xarid 24 soatdan keyin sinxronlangan.")
    # oflayn deb kiritilib, sinxron paytidagi narxdan QIMMAT eski narxda qabul qilingan xaridlar (firibgarlik belgisi bo'lishi mumkin)
    c = connect()
    try:
        dear = [r for r in rows("""SELECT p.id,p.product_id,p.unit_price_locked,p.synced_at,u.full_name AS worker FROM purchases p JOIN users u ON u.id=p.worker_id
                   WHERE p.org_id=? AND p.is_offline=1 AND p.synced_at>=? AND NOT EXISTS(SELECT 1 FROM purchase_voids v WHERE v.purchase_id=p.id)""", (oid, week), c)
                if r["unit_price_locked"] > price_at(c, r["product_id"], r["synced_at"])]
    finally:
        c.close()
    if dear:
        who = ", ".join(sorted({r["worker"] for r in dear}))
        add("warn", f"Oxirgi 7 kunda {len(dear)} ta oflayn xarid hozirgidan qimmat eski narxda qabul qilingan ({who}). Tekshirib ko'ring.")
    today = _utc(n.astimezone(TZ).date())
    nogps = [r for r in recent if r["purchased_at"] >= today and r["lat"] is None]
    if nogps: add("info", f"Bugun {len(nogps)} ta xarid GPS joylashuvsiz kiritilgan.")
    pend = row("SELECT COUNT(*) AS n FROM correction_requests WHERE org_id=? AND status='pending'", (oid,))["n"]
    if pend: add("info", f"{pend} ta tuzatish so'rovi ko'rib chiqilishini kutmoqda.")
    return out

# ---------------------------------------------------------------- super-admin
def create_org(admin, name, owner_name, login_, password, phone="", trial_days=None):
    if not (name.strip() and owner_name.strip() and login_.strip()): raise AppError(400, "Barcha maydonlarni to'ldiring.")
    if len(password) < 6: raise AppError(400, "Parol kamida 6 belgi bo'lsin.")
    td = TRIAL_DAYS if trial_days is None else int(trial_days)
    end = iso(now() + timedelta(days=td))
    with tx() as c:
        if row("SELECT id FROM users WHERE login=?", (login_.strip(),), c): raise AppError(409, "Bu login band.")
        oid = c.execute("INSERT INTO organizations(name,owner_name,phone,trial_ends_at,paid_until,grace_days,created_at) VALUES(?,?,?,?,?,?,?)",
                        (name.strip(), owner_name.strip(), phone.strip(), end, end, GRACE_DAYS, iso(now()))).lastrowid
        c.execute("INSERT INTO users(org_id,role,full_name,login,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                  (oid, "owner", owner_name.strip(), login_.strip(), hash_pw(password), iso(now())))
        audit(c, oid, admin, "ORG_CREATED", f"{name.strip()} — {td} kunlik bepul sinov")
    return oid

def list_orgs():
    out = []
    for o in rows("SELECT * FROM organizations ORDER BY id DESC"):
        o["sub"] = sub_info(o)
        o["workers"] = row("SELECT COUNT(*) AS n FROM users WHERE org_id=? AND role='worker' AND is_active=1", (o["id"],))["n"]
        o["purchases"] = row("SELECT COUNT(*) AS n FROM purchases WHERE org_id=?", (o["id"],))["n"]
        out.append(o)
    return out

def renew_org(admin, org_id, days):
    days = int(days)
    if not (1 <= days <= 3660): raise AppError(400, "Kunlar soni noto'g'ri.")
    with tx() as c:
        o = row("SELECT * FROM organizations WHERE id=?", (org_id,), c)
        if not o: raise AppError(404, "Tashkilot topilmadi.")
        base = max(now(), parse_iso(o["paid_until"]))
        new = iso(base + timedelta(days=days))
        c.execute("UPDATE organizations SET paid_until=? WHERE id=?", (new, org_id))
        audit(c, org_id, admin, "SUBSCRIPTION_RENEWED", f"+{days} kun. Yangi sana: {new[:10]}")

def block_org(admin, org_id, blocked):
    with tx() as c:
        if not row("SELECT id FROM organizations WHERE id=?", (org_id,), c): raise AppError(404, "Tashkilot topilmadi.")
        c.execute("UPDATE organizations SET is_blocked=? WHERE id=?", (1 if blocked else 0, org_id))
        audit(c, org_id, admin, "ORG_BLOCKED" if blocked else "ORG_UNBLOCKED", "qo'lda")

# ---------------------------------------------------------------- bildirishnoma (bot ulanadi)
notifier = None   # bot.py ichida o'rnatiladi: callable(org_id, text)
def notify_owner(org_id, text):
    if notifier:
        try: notifier(org_id, text)
        except Exception: pass

def meta_get(k):
    r = row("SELECT value FROM meta WHERE key=?", (k,)); return r["value"] if r else None
def meta_set(k, v):
    with tx() as c: c.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
