const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = n => Math.round(n || 0).toLocaleString("ru-RU").replace(/\u00a0/g, " ");
const kgf = n => (+(+n).toFixed(3)).toLocaleString("ru-RU").replace(/\u00a0/g, " ");
const dt = s => new Date(s).toLocaleString("uz-UZ", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2, 12));
const token = () => localStorage.getItem("token");
function logout() { ["token", "role", "w_state"].forEach(k => localStorage.removeItem(k)); location.href = "/"; }
function toast(m, ms = 3200) { let t = $("#toast"); if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.append(t); } t.textContent = m; t.style.display = "block"; clearTimeout(t._t); t._t = setTimeout(() => t.style.display = "none", ms); }
class NetError extends Error {}
async function api(path, body, method) {
  const opt = { method: method || (body === undefined ? "GET" : "POST"), headers: { "Content-Type": "application/json" } };
  if (token()) opt.headers.Authorization = "Bearer " + token();
  if (body !== undefined) opt.body = JSON.stringify(body);
  let r; try { r = await fetch(path, opt); } catch (e) { throw new NetError("Internet yo'q"); }
  if (r.status === 401 && !path.startsWith("/api/auth")) { logout(); throw new Error("Sessiya tugadi"); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.blob();
  if (!r.ok) { const e = new Error(data.detail ? (Array.isArray(data.detail) ? "Ma'lumot noto'g'ri kiritildi" : data.detail) : "Xatolik"); e.status = r.status; throw e; }
  return data;
}
async function act(fn, okMsg) { try { const r = await fn(); if (okMsg) toast(okMsg); return r; } catch (e) { toast(e.message); return null; } }
function requireRole(role) { if (!token() || localStorage.getItem("role") !== role) { location.href = "/"; return false; } return true; }
const SUB = { TRIAL: ["b-info", "Sinov"], ACTIVE: ["b-ok", "Faol"], GRACE_PERIOD: ["b-warn", "Grace period"], BLOCKED: ["b-bad", "Bloklangan"] };
const subBadge = s => `<span class="badge ${SUB[s.status][0]}">${SUB[s.status][1]}</span>`;
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
