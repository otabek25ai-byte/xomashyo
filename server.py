"""FastAPI server: API + statik sahifalar + Telegram bot + 20:00 hisobot."""
import asyncio, logging
from contextlib import asynccontextmanager
from datetime import date
from typing import Optional
from fastapi import FastAPI, Depends, Header, Request
from fastapi.responses import JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import uvicorn
import core as C

log = logging.getLogger("xomashyo")

async def _run_bot():
    import bot
    try:
        await bot.run(asyncio.get_running_loop())
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Telegram bot ishdan chiqdi (BOT_TOKEN to'g'rimi?). Veb-sayt ishlashda davom etadi.")

@asynccontextmanager
async def lifespan(app):
    C.init_db()
    task = asyncio.create_task(_run_bot())
    yield
    task.cancel()
    try: await task
    except (asyncio.CancelledError, Exception): pass

app = FastAPI(title="Xomashyo nazorat tizimi", lifespan=lifespan)

@app.exception_handler(C.AppError)
async def app_error(_, e: C.AppError):
    return JSONResponse({"detail": e.msg}, status_code=e.status)

@app.exception_handler(Exception)
async def any_error(_, e: Exception):
    log.exception("Kutilmagan xato")
    return JSONResponse({"detail": "Serverda kutilmagan xato. Qayta urinib ko'ring."}, status_code=500)

# ------------------------------------------------------------ autentifikatsiya
def auth(authorization: str = Header(default="")):
    # token faqat sarlavhada qabul qilinadi (URL dagi token server/proksi loglariga tushib qoladi)
    u = C.user_from_token(authorization[7:].strip() if authorization[:7].lower() == "bearer " else "")
    if not u: raise C.AppError(401, "Avtorizatsiya talab qilinadi.")
    return u

def role(*roles):
    def dep(u=Depends(auth)):
        if u["role"] not in roles: raise C.AppError(403, "Ruxsat yo'q.")
        return u
    return dep

class LoginIn(BaseModel): login: str; password: str
class TgIn(BaseModel): init_data: str
class PwIn(BaseModel): old: str; new: str

@app.post("/api/auth/login")
def login(d: LoginIn, r: Request): return C.login(d.login, d.password, r.client.host if r.client else "-")

@app.post("/api/auth/telegram")
def login_tg(d: TgIn): return C.login_telegram(d.init_data)

@app.get("/api/me")
def me(u=Depends(auth)):
    return {"id": u["id"], "name": u["full_name"], "role": u["role"], "org": u["org"]["name"] if u["org"] else None,
            "sub": C.sub_info(u["org"]) if u["org"] else None, "telegram_linked": u["telegram_id"] is not None}

@app.post("/api/me/password")
def my_pw(d: PwIn, u=Depends(auth)): C.change_own_password(u, d.old, d.new); return {"ok": True}

@app.post("/api/me/link-code")
def my_link(u=Depends(auth)): return {"code": C.new_link_code(u["id"])}

# ------------------------------------------------------------ ishchi
class PurchaseIn(BaseModel):
    client_uid: str; product_id: int; kg: float
    purchased_at: Optional[str] = None
    lat: Optional[float] = None; lng: Optional[float] = None
    photo: Optional[str] = Field(default=None, max_length=2_800_000); is_offline: bool = False
class CorrIn(BaseModel): purchase_id: int; reason: str

@app.get("/api/worker/state")
def worker_state(u=Depends(role("worker"))):
    return {"worker": u["full_name"], "worker_id": u["id"], "sub": C.sub_info(u["org"]),
            "products": [{"id": p["id"], "name": p["name"], "price": p["price"]} for p in C.list_products(u["org_id"], True)],
            "cash": C.cash_of(u["id"]), "purchases": C.worker_purchases(u)}

@app.post("/api/purchases")
def purchase(d: PurchaseIn, u=Depends(role("worker"))):
    p, new = C.create_purchase(u, d.model_dump())
    return {"ok": True, "created": new, "purchase": p, "cash": C.cash_of(u["id"])}

@app.post("/api/corrections")
def correction(d: CorrIn, u=Depends(role("worker"))): C.request_correction(u, d.purchase_id, d.reason); return {"ok": True}

@app.get("/api/photos/{pid}")
def photo(pid: int, u=Depends(role("owner", "worker"))): return FileResponse(C.photo_file(u, pid))

# ------------------------------------------------------------ xo'jayin
class ProdIn(BaseModel): name: str; price: float
class PriceIn(BaseModel): price: float; effective_from: Optional[str] = None
class ActiveIn(BaseModel): active: bool
class WorkerIn(BaseModel): full_name: str; login: Optional[str] = None; password: Optional[str] = None
class AdvIn(BaseModel): worker_id: int; amount: float; note: str = ""
class VoidIn(BaseModel): reason: str; new_kg: Optional[float] = None
class ResolveIn(BaseModel): action: str; new_kg: Optional[float] = None; note: str = ""
class ResetIn(BaseModel): password: str
Owner = Depends(role("owner"))

@app.get("/api/owner/overview")
def overview(u=Owner):
    o = u["org"]; today = C.report(o["id"], "daily")
    return {"org": o["name"], "sub": C.sub_info(o), "today": {k: today[k] for k in ("total_kg", "total_sum", "count")},
            "cash": today["cash"], "alerts": C.alerts(o), "telegram_linked": u["telegram_id"] is not None}

@app.get("/api/owner/products")
def products(u=Owner): return C.list_products(u["org_id"])
@app.post("/api/owner/products")
def add_product(d: ProdIn, u=Owner): return {"id": C.add_product(u, d.name, d.price)}
@app.post("/api/owner/products/{pid}/price")
def price(pid: int, d: PriceIn, u=Owner): C.set_price(u, pid, d.price, d.effective_from); return {"ok": True}
@app.post("/api/owner/products/{pid}/active")
def prod_active(pid: int, d: ActiveIn, u=Owner): C.toggle_product(u, pid, d.active); return {"ok": True}
@app.get("/api/owner/products/{pid}/prices")
def prices(pid: int, u=Owner): return C.price_history(u, pid)

@app.get("/api/owner/workers")
def workers(u=Owner): return C.workers_cash(u["org_id"])
@app.post("/api/owner/workers")
def add_worker(d: WorkerIn, u=Owner):
    wid, code = C.add_worker(u, d.full_name, d.login, d.password); return {"id": wid, "link_code": code}
@app.post("/api/owner/workers/{wid}/active")
def worker_active(wid: int, d: ActiveIn, u=Owner): C.worker_set_active(u, wid, d.active); return {"ok": True}
@app.post("/api/owner/workers/{wid}/link-code")
def worker_code(wid: int, u=Owner):
    if not C.row("SELECT id FROM users WHERE id=? AND org_id=? AND role='worker'", (wid, u["org_id"])): raise C.AppError(404, "Ishchi topilmadi.")
    return {"code": C.new_link_code(wid)}
@app.post("/api/owner/workers/{wid}/password")
def worker_pw(wid: int, d: ResetIn, u=Owner): C.set_password(u, wid, d.password); return {"ok": True}
@app.post("/api/owner/advances")
def advance(d: AdvIn, u=Owner): C.advance(u, d.worker_id, d.amount, d.note); return {"ok": True}

@app.get("/api/owner/purchases")
def owner_purchases(start: Optional[str] = None, end: Optional[str] = None, worker_id: Optional[int] = None,
                    product_id: Optional[int] = None, u=Owner):
    return C.owner_purchases(u["org_id"], start, end, worker_id, product_id)
@app.post("/api/owner/purchases/{pid}/void")
def void(pid: int, d: VoidIn, u=Owner): C.void_purchase(u, pid, d.reason, d.new_kg); return {"ok": True}

@app.get("/api/owner/report")
def report(period: str = "daily", day: Optional[str] = None, worker_id: Optional[int] = None, u=Owner):
    try: d = date.fromisoformat(day) if day else None
    except ValueError: raise C.AppError(400, "Sana formati noto'g'ri (YYYY-MM-DD).")
    return C.report(u["org_id"], period, d, worker_id)
@app.get("/api/owner/export.csv")
def export(start: Optional[str] = None, end: Optional[str] = None, u=Owner):
    return Response(C.report_csv(u["org_id"], start, end), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=xaridlar.csv"})

@app.get("/api/owner/corrections")
def corrections(status: Optional[str] = None, u=Owner): return C.list_corrections(u["org_id"], status)
@app.post("/api/owner/corrections/{cid}")
def resolve(cid: int, d: ResolveIn, u=Owner): C.resolve_correction(u, cid, d.action, d.new_kg, d.note); return {"ok": True}

@app.get("/api/owner/audit")
def owner_audit(u=Owner): return {"logs": C.audit_list(u["org_id"]), "chain": C.verify_chain()}

# ------------------------------------------------------------ super-admin
class OrgIn(BaseModel):
    name: str; owner_name: str; login: str; password: str; phone: str = ""; trial_days: Optional[int] = None
class DaysIn(BaseModel): days: int
class BlockIn(BaseModel): blocked: bool
Admin = Depends(role("super_admin"))

@app.get("/api/admin/orgs")
def orgs(u=Admin): return C.list_orgs()
@app.post("/api/admin/orgs")
def new_org(d: OrgIn, u=Admin): return {"id": C.create_org(u, d.name, d.owner_name, d.login, d.password, d.phone, d.trial_days)}
@app.post("/api/admin/orgs/{oid}/renew")
def renew(oid: int, d: DaysIn, u=Admin): C.renew_org(u, oid, d.days); return {"ok": True}
@app.post("/api/admin/orgs/{oid}/block")
def block(oid: int, d: BlockIn, u=Admin): C.block_org(u, oid, d.blocked); return {"ok": True}
@app.post("/api/admin/orgs/{oid}/password")
def org_pw(oid: int, d: ResetIn, u=Admin):
    o = C.row("SELECT id FROM users WHERE org_id=? AND role='owner'", (oid,))
    if not o: raise C.AppError(404, "Xo'jayin topilmadi.")
    C.set_password(u, o["id"], d.password); return {"ok": True}
@app.get("/api/admin/audit")
def admin_audit(u=Admin): return {"logs": C.audit_list(None), "chain": C.verify_chain()}

@app.get("/api/health")
def health(): return {"ok": True}

app.mount("/", StaticFiles(directory=C.BASE / "static", html=True), name="static")

if __name__ == "__main__":
    import os
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8000")))
