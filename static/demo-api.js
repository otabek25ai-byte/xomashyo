/* Xomashyo — SINOV REJIMI (serversiz).
   Barcha /api/... so'rovlarini telefon/brauzer ichida bajaradi, ma'lumot localStorage da saqlanadi.
   Faqat Android ilovaning sinov rejimida (yoki sahifaga qo'lda ulanganda) ishlaydi; haqiqiy server buni ishlatmaydi.
   Sinov akkauntlari: xojayin / 123456, ishchi / 123456, admin / 123456 */
(function () {
  "use strict";
  const KEY = "xom_demo_db_v1";
  const DAY = 86400000;
  const nowIso = () => new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  const addDays = (iso, d) => new Date(Date.parse(iso) + d * DAY).toISOString().replace(/\.\d{3}Z$/, "Z");
  const money = n => Math.round(n || 0).toLocaleString("ru-RU").replace(/ /g, " ");

  // ------------------------------------------------------------------ baza
  function seed() {
    const t = nowIso(), db = { seq: 100, orgs: [], users: [], products: [], prices: [], advances: [], purchases: [], voids: [], corrections: [], audit: [] };
    db.orgs.push({ id: 1, name: "Sinov korxona", owner_name: "Xo'jayin", phone: "+998 90 000 00 00", trial_ends_at: addDays(t, 15), paid_until: addDays(t, 15), grace_days: 3, is_blocked: 0, created_at: t });
    db.users.push({ id: 1, org_id: null, role: "super_admin", full_name: "Super Admin", login: "admin", password: "123456", is_active: 1 });
    db.users.push({ id: 2, org_id: 1, role: "owner", full_name: "Xo'jayin", login: "xojayin", password: "123456", is_active: 1 });
    db.users.push({ id: 3, org_id: 1, role: "worker", full_name: "Ishchi Aziz", login: "ishchi", password: "123456", is_active: 1 });
    [["Mis", 80000], ["Alyuminiy", 15000], ["Temir (metallolom)", 3500], ["Baklashka", 2000], ["Qog'oz / karton", 1200]].forEach(([n, p], i) => {
      db.products.push({ id: i + 1, org_id: 1, name: n, unit: "kg", is_active: 1, created_at: t });
      db.prices.push({ id: i + 1, product_id: i + 1, price_per_kg: p, effective_from: t, by: "Xo'jayin" });
    });
    db.advances.push({ id: 1, org_id: 1, worker_id: 3, amount: 2000000, note: "Boshlang'ich avans", given_at: t });
    log(db, 1, "SYSTEM", "DEMO_SEEDED", "Sinov ma'lumotlari yaratildi");
    return db;
  }
  let DB;
  function load() {
    try { DB = JSON.parse(localStorage.getItem(KEY)); } catch (e) { DB = null; }
    if (!DB || !DB.users) { DB = seed(); save(); }
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(DB)); } catch (e) { console.warn("demo save", e); } }
  const nid = () => ++DB.seq;
  function log(db, org_id, actor, action, details) {
    db.audit.push({ id: db.audit.length + 1, org_id, actor_name: actor, action, details, created_at: nowIso() });
  }

  class E extends Error { constructor(status, msg) { super(msg); this.status = status; } }
  const need = (c, s, m) => { if (!c) throw new E(s, m); };
  const num = (v, m) => { const n = Number(v); need(v !== null && v !== "" && Number.isFinite(n), 400, m); return n; };

  // ------------------------------------------------------------------ yordamchilar
  function priceAt(pid, at) {
    const ps = DB.prices.filter(p => p.product_id === pid).sort((a, b) => a.effective_from.localeCompare(b.effective_from) || a.id - b.id);
    let cur = ps[0];
    for (const p of ps) if (p.effective_from <= at) cur = p;
    return cur ? cur.price_per_kg : 0;
  }
  const voided = pid => DB.voids.find(v => v.purchase_id === pid);
  function status(org) {
    if (org.is_blocked) return "BLOCKED";
    const n = Date.now(), paid = Date.parse(org.paid_until);
    if (n <= paid) return paid <= Date.parse(org.trial_ends_at) ? "TRIAL" : "ACTIVE";
    if (n <= paid + org.grace_days * DAY) return "GRACE_PERIOD";
    return "BLOCKED";
  }
  function sub(org) {
    return { status: status(org), paid_until: org.paid_until, grace_days: org.grace_days, grace_until: addDays(org.paid_until, org.grace_days),
      days_left: Math.ceil((Date.parse(org.paid_until) - Date.now()) / DAY), blocked_manual: !!org.is_blocked };
  }
  const orgOf = u => DB.orgs.find(o => o.id === u.org_id);
  function writable(u) { need(status(orgOf(u)) !== "BLOCKED", 403, "Obuna muddati tugagan yoki tizim bloklangan."); }
  function cashOf(wid) {
    const advance = DB.advances.filter(a => a.worker_id === wid).reduce((s, a) => s + a.amount, 0);
    const spent = DB.purchases.filter(p => p.worker_id === wid && !voided(p.id)).reduce((s, p) => s + p.total_amount, 0);
    return { advance, spent, remaining: advance - spent };
  }
  function workersCash(org_id) {
    return DB.users.filter(u => u.org_id === org_id && u.role === "worker").map(u => ({ id: u.id, full_name: u.full_name, is_active: u.is_active, login: u.login, tg_linked: 0, ...cashOf(u.id) }));
  }
  const userName = id => (DB.users.find(u => u.id === id) || {}).full_name || "";
  const prodName = id => (DB.products.find(p => p.id === id) || {}).name || "";
  const pub = p => ({ id: p.id, worker_id: p.worker_id, product_id: p.product_id, client_uid: p.client_uid, kg: p.kg, unit_price_locked: p.unit_price_locked,
    total_amount: p.total_amount, has_photo: p.photo ? 1 : 0, lat: p.lat, lng: p.lng, purchased_at: p.purchased_at, synced_at: p.synced_at, is_offline: p.is_offline, time_flag: p.time_flag });
  const kgf = n => String(+(+n).toFixed(3));

  function voidPurchase(owner, p, reason, newKg) {
    need(!voided(p.id), 409, "Bu xarid allaqachon bekor qilingan.");
    let nid_ = null;
    if (newKg !== null && newKg !== undefined && newKg !== "") {
      const kg = Math.round(num(newKg, "Yangi vazn noto'g'ri.") * 1000) / 1000;
      need(kg > 0 && kg <= 100000, 400, "Yangi vazn noto'g'ri.");
      nid_ = nid();
      DB.purchases.push({ ...p, id: nid_, client_uid: "corr-" + p.id + "-" + nid_, kg, total_amount: Math.round(kg * p.unit_price_locked), synced_at: nowIso(), is_offline: 0, time_flag: "corrected" });
    }
    DB.voids.push({ purchase_id: p.id, reason, voided_at: nowIso(), replaced_by: nid_ });
    log(DB, p.org_id, owner.full_name, nid_ ? "PURCHASE_CORRECTED" : "PURCHASE_VOIDED", `#${p.id} (${kgf(p.kg)} kg, ${money(p.total_amount)} so'm) bekor qilindi${nid_ ? `; yangi #${nid_}: ${kgf(newKg)} kg` : ""}. Sabab: ${reason}`);
  }

  function localDate(iso) { const d = new Date(iso); return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
  function bounds(period, day) {
    const d = day ? new Date(day + "T00:00:00") : localDate(new Date().toISOString());
    need(!isNaN(d), 400, "Sana formati noto'g'ri.");
    let s, e;
    if (period === "daily") { s = d; e = new Date(d); e.setDate(e.getDate() + 1); }
    else if (period === "weekly") { s = new Date(d); s.setDate(d.getDate() - ((d.getDay() + 6) % 7)); e = new Date(s); e.setDate(s.getDate() + 7); }
    else if (period === "monthly") { s = new Date(d.getFullYear(), d.getMonth(), 1); e = new Date(d.getFullYear(), d.getMonth() + 1, 1); }
    else if (period === "yearly") { s = new Date(d.getFullYear(), 0, 1); e = new Date(d.getFullYear() + 1, 0, 1); }
    else throw new E(400, "Davr noto'g'ri.");
    return [s, e];
  }
  const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  function report(org_id, period, day) {
    const [s, e] = bounds(period || "daily", day);
    const si = s.toISOString(), ei = e.toISOString();
    const byP = {}, byW = {}; let kg = 0, sum = 0, count = 0, nv = 0;
    for (const p of DB.purchases.filter(p => p.org_id === org_id && p.purchased_at >= si && p.purchased_at < ei)) {
      if (voided(p.id)) { nv++; continue; }
      for (const [g, k] of [[byP, prodName(p.product_id)], [byW, userName(p.worker_id)]]) {
        const x = g[k] || (g[k] = { name: k, kg: 0, sum: 0, count: 0 }); x.kg += p.kg; x.sum += p.total_amount; x.count++;
      }
      kg += p.kg; sum += p.total_amount; count++;
    }
    const srt = g => Object.values(g).map(x => ({ ...x, kg: Math.round(x.kg * 1000) / 1000 })).sort((a, b) => b.sum - a.sum);
    const w = workersCash(org_id), last = new Date(e); last.setDate(last.getDate() - 1);
    return { period, from: ymd(s), to: ymd(last), by_product: srt(byP), by_worker: srt(byW), total_kg: Math.round(kg * 1000) / 1000, total_sum: sum, count, voided: nv,
      cash: { advance: w.reduce((a, x) => a + x.advance, 0), spent: w.reduce((a, x) => a + x.spent, 0), remaining: w.reduce((a, x) => a + x.remaining, 0), workers: w } };
  }
  function alerts(org) {
    const out = [], add = (level, text) => out.push({ level, text }), s = sub(org);
    out.push({ level: "info", text: "SINOV REJIMI: ma'lumotlar faqat shu telefonda saqlanadi. Haqiqiy ishlatish uchun serverga ulaning." });
    if (s.status === "GRACE_PERIOD") add("danger", "Obuna muddati tugagan!");
    else if (s.status === "BLOCKED") add("danger", "Tizim bloklangan.");
    else if (s.days_left <= 3) add("warn", `Obuna tugashiga ${s.days_left} kun qoldi.`);
    for (const w of workersCash(org.id)) {
      if (!w.is_active) continue;
      if (w.remaining < 0) add("danger", `${w.full_name}: kassa manfiy (${money(w.remaining)} so'm).`);
      else if (w.advance > 0 && w.remaining < 0.1 * w.advance) add("warn", `${w.full_name}: kassada oz qoldi (${money(w.remaining)} so'm).`);
    }
    const pend = DB.corrections.filter(c => c.org_id === org.id && c.status === "pending").length;
    if (pend) add("info", `${pend} ta tuzatish so'rovi ko'rib chiqilishini kutmoqda.`);
    return out;
  }
  function productsList(org_id, onlyActive) {
    const t = nowIso();
    return DB.products.filter(p => p.org_id === org_id && (!onlyActive || p.is_active)).map(p => {
      const nxt = DB.prices.filter(x => x.product_id === p.id && x.effective_from > t).sort((a, b) => a.effective_from.localeCompare(b.effective_from) || b.id - a.id)[0];
      return { ...p, price: priceAt(p.id, t), next_price: nxt ? { price_per_kg: nxt.price_per_kg, effective_from: nxt.effective_from } : null };
    });
  }
  function dataUrlToBlob(u) {
    const [h, b] = u.split(","), bin = atob(b), arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new Blob([arr], { type: h.slice(5, h.indexOf(";")) });
  }

  // ------------------------------------------------------------------ marshrutlar
  const R = [];
  const route = (m, re, roles, fn) => R.push({ m, re, roles, fn });

  route("POST", /^\/api\/auth\/login$/, null, (u, b) => {
    const x = DB.users.find(y => y.login === String(b.login || "").trim());
    need(x && x.is_active && x.password === b.password, 401, "Login yoki parol noto'g'ri. (Sinov: xojayin / ishchi / admin, parol 123456)");
    return { token: "demo:" + x.id, role: x.role, name: x.full_name };
  });
  route("POST", /^\/api\/auth\/telegram$/, null, () => { throw new E(401, "Sinov rejimida Telegram orqali kirish yo'q. Login/parol bilan kiring."); });
  route("GET", /^\/api\/me$/, "*", u => ({ id: u.id, name: u.full_name, role: u.role, org: u.org_id ? orgOf(u).name : null, sub: u.org_id ? sub(orgOf(u)) : null, telegram_linked: false }));
  route("POST", /^\/api\/me\/password$/, "*", (u, b) => {
    need(u.role !== "worker", 403, "Ishchi parolini xo'jayin o'zgartiradi."); need(b.old === u.password, 400, "Eski parol noto'g'ri.");
    need(String(b.new || "").length >= 6, 400, "Parol kamida 6 belgi bo'lsin."); u.password = b.new; return { ok: true };
  });
  route("POST", /^\/api\/me\/link-code$/, "*", () => ({ code: "000000 (sinov rejimida bot yo'q)" }));

  // ishchi
  route("GET", /^\/api\/worker\/state$/, ["worker"], u => ({
    worker: u.full_name, worker_id: u.id, sub: sub(orgOf(u)),
    products: productsList(u.org_id, true).map(p => ({ id: p.id, name: p.name, price: p.price })), cash: cashOf(u.id),
    purchases: DB.purchases.filter(p => p.worker_id === u.id).sort((a, b) => b.purchased_at.localeCompare(a.purchased_at) || b.id - a.id).slice(0, 60).map(p => {
      const v = voided(p.id), c = DB.corrections.filter(c => c.purchase_id === p.id).pop();
      return { ...pub(p), product: prodName(p.product_id), voided: v ? 1 : 0, void_reason: v ? v.reason : null, corr_status: c ? c.status : null };
    })
  }));
  route("POST", /^\/api\/purchases$/, ["worker"], (u, b) => {
    const uid = String(b.client_uid || "").trim(); need(uid.length >= 8 && uid.length <= 64, 400, "client_uid noto'g'ri.");
    const dup = DB.purchases.find(p => p.org_id === u.org_id && p.client_uid === uid);
    if (dup) return { ok: true, created: false, purchase: pub(dup), cash: cashOf(u.id) };
    const kg = Math.round(num(b.kg, "Vazn noto'g'ri.") * 1000) / 1000; need(kg > 0 && kg <= 100000, 400, "Vazn (kg) 0 dan katta bo'lishi kerak.");
    writable(u);
    const prod = DB.products.find(p => p.id === Number(b.product_id) && p.org_id === u.org_id); need(prod && prod.is_active, 404, "Mahsulot topilmadi yoki o'chirilgan.");
    const n = nowIso(); let at = b.purchased_at ? new Date(b.purchased_at).toISOString().replace(/\.\d{3}Z$/, "Z") : n, off = !!b.is_offline, flag = "";
    if (Date.parse(at) > Date.now() + 5 * 60000) { at = n; flag = "future_time"; }
    else if (!off) { if (Date.now() - Date.parse(at) > 10 * 60000) off = true; else at = n; }
    const price = priceAt(prod.id, at), total = Math.round(kg * price);
    const lat = Number.isFinite(b.lat) && Number.isFinite(b.lng) ? b.lat : null, lng = lat === null ? null : b.lng;
    const p = { id: nid(), org_id: u.org_id, worker_id: u.id, product_id: prod.id, client_uid: uid, kg, unit_price_locked: price, total_amount: total,
      photo: b.photo || null, lat, lng, purchased_at: at, synced_at: n, is_offline: off ? 1 : 0, time_flag: flag };
    DB.purchases.push(p);
    log(DB, u.org_id, u.full_name, "PURCHASE_CREATED", `#${p.id} ${prod.name}: ${kgf(kg)} kg x ${money(price)} = ${money(total)} so'm (GPS: ${lat !== null ? "bor" : "yoq"})`);
    return { ok: true, created: true, purchase: pub(p), cash: cashOf(u.id) };
  });
  route("POST", /^\/api\/corrections$/, ["worker"], (u, b) => {
    const reason = String(b.reason || "").trim(); need(reason.length >= 3, 400, "Sababni yozing.");
    const p = DB.purchases.find(p => p.id === Number(b.purchase_id) && p.worker_id === u.id); need(p, 404, "Xarid topilmadi.");
    need(!voided(p.id), 409, "Bu xarid allaqachon bekor qilingan.");
    need(!DB.corrections.find(c => c.purchase_id === p.id && c.status === "pending"), 409, "So'rov allaqachon yuborilgan.");
    DB.corrections.push({ id: nid(), org_id: u.org_id, purchase_id: p.id, worker_id: u.id, reason, status: "pending", owner_note: "", created_at: nowIso() });
    log(DB, u.org_id, u.full_name, "CORRECTION_REQUESTED", `#${p.id}: ${reason}`); return { ok: true };
  });
  route("GET", /^\/api\/photos\/(\d+)$/, ["owner", "worker"], (u, b, m) => {
    const p = DB.purchases.find(p => p.id === Number(m[1]));
    need(p && p.photo && p.org_id === u.org_id && (u.role !== "worker" || p.worker_id === u.id), 404, "Rasm topilmadi.");
    return dataUrlToBlob(p.photo);
  });

  // xo'jayin
  const O = ["owner"];
  route("GET", /^\/api\/owner\/overview$/, O, u => { const o = orgOf(u), r = report(o.id, "daily"); return { org: o.name, sub: sub(o), today: { total_kg: r.total_kg, total_sum: r.total_sum, count: r.count }, cash: r.cash, alerts: alerts(o), telegram_linked: false }; });
  route("GET", /^\/api\/owner\/products$/, O, u => productsList(u.org_id));
  route("POST", /^\/api\/owner\/products$/, O, (u, b) => {
    const name = String(b.name || "").trim(), price = num(b.price, "Narx noto'g'ri."); need(name, 400, "Mahsulot nomini kiriting."); need(price > 0, 400, "Narx 0 dan katta bo'lishi kerak.");
    writable(u); need(!DB.products.find(p => p.org_id === u.org_id && p.name === name), 409, "Bunday mahsulot allaqachon bor.");
    const id = nid(), t = nowIso(); DB.products.push({ id, org_id: u.org_id, name, unit: "kg", is_active: 1, created_at: t });
    DB.prices.push({ id: nid(), product_id: id, price_per_kg: price, effective_from: t, by: u.full_name });
    log(DB, u.org_id, u.full_name, "PRODUCT_ADDED", `${name}: ${money(price)} so'm/kg`); return { id };
  });
  route("POST", /^\/api\/owner\/products\/(\d+)\/price$/, O, (u, b, m) => {
    const p = DB.products.find(p => p.id === Number(m[1]) && p.org_id === u.org_id); need(p, 404, "Mahsulot topilmadi.");
    const price = num(b.price, "Narx noto'g'ri."); need(price > 0, 400, "Narx 0 dan katta bo'lishi kerak."); writable(u);
    const eff = b.effective_from ? new Date(b.effective_from).toISOString().replace(/\.\d{3}Z$/, "Z") : nowIso();
    need(Date.parse(eff) >= Date.now() - 120000, 400, "Narxni o'tgan vaqtga o'zgartirib bo'lmaydi.");
    const old = priceAt(p.id, nowIso()); DB.prices.push({ id: nid(), product_id: p.id, price_per_kg: price, effective_from: eff, by: u.full_name });
    log(DB, u.org_id, u.full_name, "PRICE_UPDATED", `${p.name}: ${money(old)} -> ${money(price)} so'm/kg`); return { ok: true };
  });
  route("POST", /^\/api\/owner\/products\/(\d+)\/active$/, O, (u, b, m) => {
    const p = DB.products.find(p => p.id === Number(m[1]) && p.org_id === u.org_id); need(p, 404, "Mahsulot topilmadi.");
    p.is_active = b.active ? 1 : 0; log(DB, u.org_id, u.full_name, b.active ? "PRODUCT_ACTIVE" : "PRODUCT_DISABLED", p.name); return { ok: true };
  });
  route("GET", /^\/api\/owner\/products\/(\d+)\/prices$/, O, (u, b, m) =>
    DB.prices.filter(x => x.product_id === Number(m[1])).sort((a, b) => b.effective_from.localeCompare(a.effective_from) || b.id - a.id).map(x => ({ price_per_kg: x.price_per_kg, effective_from: x.effective_from, by: x.by })));
  route("GET", /^\/api\/owner\/workers$/, O, u => workersCash(u.org_id));
  route("POST", /^\/api\/owner\/workers$/, O, (u, b) => {
    const name = String(b.full_name || "").trim(), login = String(b.login || "").trim() || null, pw = b.password || null;
    need(name, 400, "Ism kiriting."); need(!!login === !!pw, 400, "Login va parolni birga kiriting."); need(!pw || pw.length >= 6, 400, "Parol kamida 6 belgi bo'lsin.");
    need(!login || !DB.users.find(x => x.login === login), 409, "Bu login band."); writable(u);
    const id = nid(); DB.users.push({ id, org_id: u.org_id, role: "worker", full_name: name, login, password: pw, is_active: 1 });
    log(DB, u.org_id, u.full_name, "WORKER_ADDED", name); return { id, link_code: "000000 (sinov rejimida bot yo'q)" };
  });
  const worker = (u, id) => { const w = DB.users.find(x => x.id === Number(id) && x.org_id === u.org_id && x.role === "worker"); need(w, 404, "Ishchi topilmadi."); return w; };
  route("POST", /^\/api\/owner\/workers\/(\d+)\/active$/, O, (u, b, m) => { const w = worker(u, m[1]); w.is_active = b.active ? 1 : 0; log(DB, u.org_id, u.full_name, b.active ? "WORKER_ENABLED" : "WORKER_DISABLED", w.full_name); return { ok: true }; });
  route("POST", /^\/api\/owner\/workers\/(\d+)\/link-code$/, O, (u, b, m) => { worker(u, m[1]); return { code: "000000 (sinov rejimida bot yo'q)" }; });
  route("POST", /^\/api\/owner\/workers\/(\d+)\/password$/, O, (u, b, m) => {
    const w = worker(u, m[1]); need(String(b.password || "").length >= 6, 400, "Parol kamida 6 belgi bo'lsin.");
    w.password = b.password; if (!w.login) w.login = "ishchi" + w.id; log(DB, u.org_id, u.full_name, "PASSWORD_RESET", w.full_name); return { ok: true };
  });
  route("POST", /^\/api\/owner\/advances$/, O, (u, b) => {
    const w = worker(u, b.worker_id), amt = num(b.amount, "Summa noto'g'ri."); need(amt !== 0, 400, "Summa noto'g'ri."); writable(u);
    DB.advances.push({ id: nid(), org_id: u.org_id, worker_id: w.id, amount: amt, note: String(b.note || "").slice(0, 200), given_at: nowIso() });
    log(DB, u.org_id, u.full_name, amt > 0 ? "ADVANCE_GIVEN" : "CASH_RETURNED", `${w.full_name}: ${amt > 0 ? "+" : ""}${money(amt)} so'm`); return { ok: true };
  });
  function ownerPurchases(u, q) {
    return DB.purchases.filter(p => p.org_id === u.org_id && (!q.get("start") || p.purchased_at >= new Date(q.get("start")).toISOString().replace(/\.\d{3}Z$/, "Z"))
        && (!q.get("end") || p.purchased_at < new Date(q.get("end")).toISOString().replace(/\.\d{3}Z$/, "Z"))
        && (!q.get("worker_id") || p.worker_id === Number(q.get("worker_id"))) && (!q.get("product_id") || p.product_id === Number(q.get("product_id"))))
      .sort((a, b) => b.purchased_at.localeCompare(a.purchased_at) || b.id - a.id)
      .map(p => { const v = voided(p.id); return { ...pub(p), product: prodName(p.product_id), worker: userName(p.worker_id), voided: v ? 1 : 0, void_reason: v ? v.reason : null }; });
  }
  route("GET", /^\/api\/owner\/purchases$/, O, (u, b, m, q) => ownerPurchases(u, q).slice(0, 500));
  route("POST", /^\/api\/owner\/purchases\/(\d+)\/void$/, O, (u, b, m) => {
    const reason = String(b.reason || "").trim(); need(reason, 400, "Sababni yozing."); writable(u);
    const p = DB.purchases.find(p => p.id === Number(m[1]) && p.org_id === u.org_id); need(p, 404, "Xarid topilmadi.");
    voidPurchase(u, p, reason.slice(0, 300), b.new_kg);
    DB.corrections.filter(c => c.purchase_id === p.id && c.status === "pending").forEach(c => { c.status = "approved"; c.owner_note = "Xo'jayin xaridni o'zi bekor qildi/to'g'riladi"; });
    return { ok: true };
  });
  route("GET", /^\/api\/owner\/report$/, O, (u, b, m, q) => report(u.org_id, q.get("period") || "daily", q.get("day")));
  route("GET", /^\/api\/owner\/export\.csv$/, O, (u, b, m, q) => {
    const rows = [["ID", "Vaqt", "Ishchi", "Mahsulot", "Kg", "Narx (so'm/kg)", "Summa", "Oflayn", "GPS", "Bekor qilingan", "Belgi"]];
    for (const p of ownerPurchases(u, q).reverse()) rows.push([p.id, new Date(p.purchased_at).toLocaleString(), p.worker, p.product, p.kg, p.unit_price_locked, p.total_amount, p.is_offline ? "ha" : "yo'q", p.lat !== null ? p.lat + "," + p.lng : "", p.voided ? "ha" : "", p.time_flag]);
    return new Blob(["﻿" + rows.map(r => r.map(c => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n")], { type: "text/csv" });
  });
  route("GET", /^\/api\/owner\/corrections$/, O, (u, b, m, q) =>
    DB.corrections.filter(c => c.org_id === u.org_id && (!q.get("status") || c.status === q.get("status"))).slice().reverse().map(c => {
      const p = DB.purchases.find(p => p.id === c.purchase_id);
      return { ...c, worker: userName(c.worker_id), kg: p.kg, total_amount: p.total_amount, product: prodName(p.product_id), purchased_at: p.purchased_at };
    }));
  route("POST", /^\/api\/owner\/corrections\/(\d+)$/, O, (u, b, m) => {
    const c = DB.corrections.find(c => c.id === Number(m[1]) && c.org_id === u.org_id); need(c && c.status === "pending", 404, "So'rov topilmadi yoki ko'rib chiqilgan."); writable(u);
    if (b.action === "reject") { c.status = "rejected"; log(DB, u.org_id, u.full_name, "CORRECTION_REJECTED", `so'rov #${c.id} (xarid #${c.purchase_id})`); }
    else if (b.action === "void" || b.action === "correct") {
      need(b.action === "void" || (b.new_kg !== null && b.new_kg !== undefined), 400, "Yangi vaznni kiriting.");
      voidPurchase(u, DB.purchases.find(p => p.id === c.purchase_id), "Ishchi so'rovi: " + c.reason, b.action === "correct" ? b.new_kg : null); c.status = "approved";
    } else throw new E(400, "Noto'g'ri amal.");
    c.owner_note = String(b.note || "").slice(0, 200); return { ok: true };
  });
  route("GET", /^\/api\/owner\/audit$/, O, u => ({ logs: DB.audit.filter(a => a.org_id === u.org_id).slice().reverse().slice(0, 200), chain: { ok: true, checked: DB.audit.length, broken_at: null } }));

  // super-admin
  const A = ["super_admin"];
  route("GET", /^\/api\/admin\/orgs$/, A, () => DB.orgs.slice().reverse().map(o => ({ ...o, sub: sub(o),
    workers: DB.users.filter(u => u.org_id === o.id && u.role === "worker" && u.is_active).length, purchases: DB.purchases.filter(p => p.org_id === o.id).length })));
  route("POST", /^\/api\/admin\/orgs$/, A, (u, b) => {
    const name = String(b.name || "").trim(), owner = String(b.owner_name || "").trim(), login = String(b.login || "").trim();
    need(name && owner && login, 400, "Barcha maydonlarni to'ldiring."); need(String(b.password || "").length >= 6, 400, "Parol kamida 6 belgi bo'lsin.");
    need(!DB.users.find(x => x.login === login), 409, "Bu login band.");
    const id = nid(), t = nowIso(), end = addDays(t, b.trial_days == null ? 15 : Number(b.trial_days));
    DB.orgs.push({ id, name, owner_name: owner, phone: String(b.phone || ""), trial_ends_at: end, paid_until: end, grace_days: 3, is_blocked: 0, created_at: t });
    DB.users.push({ id: nid(), org_id: id, role: "owner", full_name: owner, login, password: b.password, is_active: 1 });
    log(DB, id, u.full_name, "ORG_CREATED", name); return { id };
  });
  const org = id => { const o = DB.orgs.find(o => o.id === Number(id)); need(o, 404, "Tashkilot topilmadi."); return o; };
  route("POST", /^\/api\/admin\/orgs\/(\d+)\/renew$/, A, (u, b, m) => {
    const o = org(m[1]), d = num(b.days, "Kunlar soni noto'g'ri."); need(d >= 1 && d <= 3660, 400, "Kunlar soni noto'g'ri.");
    const base = Math.max(Date.now(), Date.parse(o.paid_until)); o.paid_until = new Date(base + d * DAY).toISOString().replace(/\.\d{3}Z$/, "Z");
    log(DB, o.id, u.full_name, "SUBSCRIPTION_RENEWED", `+${d} kun`); return { ok: true };
  });
  route("POST", /^\/api\/admin\/orgs\/(\d+)\/block$/, A, (u, b, m) => { const o = org(m[1]); o.is_blocked = b.blocked ? 1 : 0; log(DB, o.id, u.full_name, b.blocked ? "ORG_BLOCKED" : "ORG_UNBLOCKED", "qo'lda"); return { ok: true }; });
  route("POST", /^\/api\/admin\/orgs\/(\d+)\/password$/, A, (u, b, m) => {
    const o = DB.users.find(x => x.org_id === Number(m[1]) && x.role === "owner"); need(o, 404, "Xo'jayin topilmadi.");
    need(String(b.password || "").length >= 6, 400, "Parol kamida 6 belgi bo'lsin."); o.password = b.password; return { ok: true };
  });
  route("GET", /^\/api\/admin\/audit$/, A, () => ({ logs: DB.audit.slice().reverse().slice(0, 200), chain: { ok: true, checked: DB.audit.length, broken_at: null } }));
  route("GET", /^\/api\/health$/, null, () => ({ ok: true, demo: true }));

  // ------------------------------------------------------------------ fetch ni ushlash
  const realFetch = window.fetch.bind(window);
  const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { "Content-Type": "application/json" } });
  window.fetch = async function (input, init) {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith("/api/")) return realFetch(input, init);
    load();
    const method = ((init && init.method) || (typeof input !== "string" && input.method) || "GET").toUpperCase();
    let body = {};
    try { body = init && init.body ? JSON.parse(init.body) : {}; } catch (e) { body = {}; }
    const auth = ((init && init.headers && (init.headers.Authorization || init.headers.authorization)) || "").replace(/^Bearer\s+/i, "");
    for (const r of R) {
      const m = r.m === method && url.pathname.match(r.re);
      if (!m) continue;
      try {
        let user = null;
        if (r.roles) {
          user = auth.startsWith("demo:") ? DB.users.find(x => x.id === Number(auth.slice(5)) && x.is_active) : null;
          if (!user) return json({ detail: "Avtorizatsiya talab qilinadi." }, 401);
          if (r.roles !== "*" && !r.roles.includes(user.role)) return json({ detail: "Ruxsat yo'q." }, 403);
        }
        const res = r.fn(user, body, m, url.searchParams);
        save();
        return res instanceof Blob ? new Response(res, { status: 200, headers: { "Content-Type": res.type || "application/octet-stream" } }) : json(res);
      } catch (e) {
        load();   // xato bo'lsa, yarim o'zgarishlar saqlanmaydi
        return json({ detail: e instanceof E ? e.message : "Sinov rejimida xato: " + e.message }, e instanceof E ? e.status : 500);
      }
    }
    return json({ detail: "Topilmadi" }, 404);
  };

  // sinov rejimida service worker kerak emas; ma'lumotlarni tozalash funksiyasi
  if (navigator.serviceWorker) navigator.serviceWorker.register = () => Promise.resolve(null);
  // "server" telefonning o'zida — internet bo'lmasa ham xaridlar darhol saqlansin
  try { Object.defineProperty(Navigator.prototype, "onLine", { get: () => true, configurable: true }); } catch (e) { }
  window.XOM_DEMO = { reset() { localStorage.removeItem(KEY); localStorage.removeItem("token"); localStorage.removeItem("role"); localStorage.removeItem("w_state"); load(); } };
  load();

  // kirish sahifasida sinov akkauntlarini ko'rsatish
  document.addEventListener("DOMContentLoaded", () => {
    if (!document.getElementById("go")) return;
    const box = document.createElement("div");
    box.style.cssText = "margin-top:12px;padding:10px;border-radius:10px;background:rgba(234,179,8,.15);border:1px solid rgba(234,179,8,.4);font-size:13px;line-height:1.6";
    box.innerHTML = "<b>Sinov rejimi</b> (server kerak emas)<br>Ishchi: <b>ishchi</b> / 123456<br>Xo'jayin: <b>xojayin</b> / 123456<br>Super-admin: <b>admin</b> / 123456";
    document.getElementById("go").closest(".card").append(box);
    [["ishchi", "Ishchi bo'lib kirish"], ["xojayin", "Xo'jayin bo'lib kirish"]].forEach(([l, t]) => {
      const b = document.createElement("button"); b.className = "s"; b.style.cssText = "width:100%;margin-top:8px"; b.textContent = t;
      b.onclick = () => { document.getElementById("l").value = l; document.getElementById("p").value = "123456"; document.getElementById("go").click(); };
      box.append(b);
    });
  });
})();
