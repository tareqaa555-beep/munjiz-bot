import asyncio, base64, hashlib, hmac, json, secrets, string, time
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
import config as cfg
import storage as st
import tg
import handlers as h
import features as ft

router = APIRouter()
ADMIN_COOKIE = "mj_admin"

def make_token():
    exp = int(time.time()) + 7 * 86400
    sig = hmac.new(cfg.SECRET_KEY.encode(), str(exp).encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"

def token_ok(tok):
    try:
        exp_s, sig = tok.split(".", 1)
        if int(exp_s) < time.time():
            return False
        good = hmac.new(cfg.SECRET_KEY.encode(), exp_s.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, good)
    except Exception:
        return False

async def require_admin(request: Request):
    tok = request.cookies.get(ADMIN_COOKIE, "")
    if not token_ok(tok):
        raise HTTPException(status_code=401, detail="غير مصرح")
    return True

async def body_json(request: Request):
    try:
        return await request.json()
    except Exception:
        return {}

@router.post("/admin/login")
async def admin_login(request: Request):
    d = await body_json(request)
    pw = str(d.get("password", ""))
    if not hmac.compare_digest(pw, cfg.ADMIN_PASSWORD):
        raise HTTPException(status_code=401, detail="كلمة المرور غير صحيحة")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(ADMIN_COOKIE, make_token(), httponly=True, samesite="lax", max_age=7 * 86400, path="/")
    return resp

@router.post("/admin/logout")
async def admin_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(ADMIN_COOKIE, path="/")
    return resp

@router.get("/api/admin/overview")
async def api_overview(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    users = db["users"]
    now = st.now_iso()
    active_plans = [u for u in users.values() if st.plan_active(u)]
    merchants = [u for u in users.values() if u.get("merchant")]
    orders = db["orders"]
    payments = db["payments"]
    tickets = db["tickets"]
    try:
        uname = await h.bot_username()
    except Exception:
        uname = ""
    return {
        "ok": True,
        "stats": {
            "users": len(users), "active_plans": len(active_plans), "merchants": len(merchants),
            "points_total": sum(int(u.get("points", 0)) for u in users.values()),
            "orders_new": sum(1 for o in orders if o.get("status") == "new"),
            "orders_total": len(orders),
            "payments_pending": sum(1 for p in payments if p.get("status") == "pending"),
            "tickets_open": sum(1 for t in tickets if t.get("status") == "open"),
            "store_items": len(db["store"]), "providers": len(db["providers"]),
        },
        "bot_username": uname,
        "pending_payments": [p for p in payments if p.get("status") == "pending"][-20:][::-1],
        "recent_users": sorted(users.values(), key=lambda u: u.get("created_at", ""), reverse=True)[:8],
        "recent_orders": orders[-10:][::-1],
    }

@router.get("/api/admin/users")
async def api_users(request: Request, q: str = "", _=Depends(require_admin)):
    db = st.get_db()
    q2 = q.strip().lower()
    out = []
    for u in sorted(db["users"].values(), key=lambda x: x.get("last_seen", ""), reverse=True):
        hay = f"{u.get('name','')} {u.get('username','')} {u.get('id','')}".lower()
        if q2 and q2 not in hay:
            continue
        out.append({k: u.get(k) for k in ("id", "name", "username", "points", "plan", "plan_expiry", "merchant", "created_at", "last_seen", "referred_by")} | {"plan_active": st.plan_active(u)})
        if len(out) >= 200:
            break
    return {"ok": True, "users": out}

@router.post("/api/admin/users/{uid}/points")
async def api_user_points(uid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    u = db["users"].get(str(uid))
    if not u:
        raise HTTPException(404, "المستخدم غير موجود")
    try:
        delta = int(d.get("delta", 0))
    except Exception:
        raise HTTPException(400, "قيمة غير صحيحة")
    u["points"] = max(0, int(u.get("points", 0)) + delta)
    db["audit"].append({"at": st.now_iso(), "action": "points", "uid": uid, "delta": delta, "note": d.get("reason", "admin")})
    st.save_db()
    if delta > 0:
        try:
            await tg.send_message(int(uid), f"🎁 تمت إضافة {delta} نقطة إلى رصيدك. رصيدك الآن: {u['points']} نقطة.")
        except Exception:
            pass
    return {"ok": True, "points": u["points"]}

@router.post("/api/admin/users/{uid}/plan")
async def api_user_plan(uid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    u = db["users"].get(str(uid))
    if not u:
        raise HTTPException(404, "المستخدم غير موجود")
    plan = str(d.get("plan", ""))
    if plan in ("", "none", "cancel"):
        u["plan"] = ""; u["plan_expiry"] = ""
        st.save_db()
        return {"ok": True}
    if plan not in db["settings"]["plans"]:
        raise HTTPException(400, "باقة غير معروفة")
    ft.activate_plan(u, plan, db)
    st.save_db()
    try:
        await tg.send_message(int(uid), f"✅ تم تفعيل {db['settings']['plans'][plan]['name']} لحسابك.")
    except Exception:
        pass
    return {"ok": True, "plan": u.get("plan"), "plan_expiry": u.get("plan_expiry"), "points": u["points"]}

@router.get("/api/admin/codes")
async def api_codes(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    return {"ok": True, "codes": db["codes"][::-1][:300]}

@router.post("/api/admin/codes")
async def api_codes_create(request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    try:
        count = max(1, min(100, int(d.get("count", 1))))
        points = max(1, int(d.get("points", 50)))
    except Exception:
        raise HTTPException(400, "قيم غير صحيحة")
    prefix = "".join(ch for ch in str(d.get("prefix", "MJ")).upper() if ch.isalnum())[:6] or "MJ"
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    existing = {str(c.get("code", "")).upper() for c in db["codes"]}
    made = []
    for _i in range(count):
        for _try in range(20):
            code = f"{prefix}-{''.join(secrets.choice(alphabet) for _ in range(4))}-{''.join(secrets.choice(alphabet) for _ in range(4))}"
            if code not in existing:
                break
        existing.add(code)
        item = {"code": code, "points": points, "used_by": "", "used_at": "", "note": d.get("note", ""), "created_at": st.now_iso()}
        db["codes"].append(item); made.append(item)
    st.save_db()
    return {"ok": True, "codes": made}

@router.delete("/api/admin/codes/{code}")
async def api_code_delete(code: str, request: Request, _=Depends(require_admin)):
    db = st.get_db()
    db["codes"] = [c for c in db["codes"] if not (str(c.get("code", "")).upper() == code.upper() and not c.get("used_by"))]
    st.save_db()
    return {"ok": True}

@router.get("/api/admin/orders")
async def api_orders(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    return {"ok": True, "orders": db["orders"][::-1][:300]}

@router.post("/api/admin/orders/{oid}")
async def api_order_update(oid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    o = next((x for x in db["orders"] if x["id"] == oid), None)
    if not o:
        raise HTTPException(404, "الطلب غير موجود")
    old = o.get("status")
    if "status" in d:
        o["status"] = str(d["status"])
    if "provider_id" in d:
        o["provider_id"] = d["provider_id"] or None
    o["updated_at"] = st.now_iso()
    st.save_db()
    if o.get("status") != old:
        ar = {"new": "جديد", "processing": "قيد التنفيذ", "done": "مكتمل", "cancelled": "ملغي"}.get(o["status"], o["status"])
        try:
            await tg.send_message(int(o["user_id"]), f"📋 تحديث طلبك <code>{o['id']}</code> ({tg.esc(o.get('service',''))}): الحالة الآن <b>{ar}</b>.")
        except Exception:
            pass
    return {"ok": True, "order": o}

@router.get("/api/admin/payments")
async def api_payments(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    return {"ok": True, "payments": db["payments"][::-1][:300]}

@router.post("/api/admin/payments/{pid}")
async def api_payment_update(pid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    p = next((x for x in db["payments"] if x["id"] == pid), None)
    if not p:
        raise HTTPException(404, "طلب الشراء غير موجود")
    status = str(d.get("status", ""))
    if status == "paid" and p.get("status") != "paid":
        await ft.on_payment_paid(p, db)
    elif status == "cancelled":
        p["status"] = "cancelled"; p["cancelled_at"] = st.now_iso(); st.save_db()
        try:
            await tg.send_message(int(p["user_id"]), f"⚠️ تم إلغاء طلب الشراء <code>{p['id']}</code>. تواصل مع الدعم لمعرفة السبب.")
        except Exception:
            pass
    else:
        p["status"] = status; st.save_db()
    return {"ok": True, "payment": p}

@router.get("/api/admin/appointments")
async def api_appts(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    return {"ok": True, "appointments": db["appointments"][::-1][:300]}

@router.delete("/api/admin/appointments/{aid}")
async def api_appt_delete(aid: str, request: Request, _=Depends(require_admin)):
    db = st.get_db()
    db["appointments"] = [a for a in db["appointments"] if a["id"] != aid]
    st.save_db()
    return {"ok": True}

@router.get("/api/admin/store")
async def api_store(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    items = [{k: v for k, v in it.items() if k != "file_id"} for it in db["store"]]
    return {"ok": True, "store": items[::-1]}

@router.post("/api/admin/store")
async def api_store_add(request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    title = str(d.get("title", "")).strip()
    if not title:
        raise HTTPException(400, "العنوان مطلوب")
    try:
        price = max(0, int(d.get("price_points", 0)))
    except Exception:
        price = 0
    item = {"id": st.new_id("st"), "title": title, "desc": str(d.get("desc", "")), "price_points": price, "downloads": 0, "created_at": st.now_iso(), "category": str(d.get("category", ""))}
    if d.get("file_id"):
        item["file_id"] = str(d["file_id"]); item["filename"] = str(d.get("filename", "file.bin"))
    elif d.get("url"):
        item["url"] = str(d["url"]); item["filename"] = str(d.get("filename", "file.bin"))
    elif d.get("data_base64"):
        try:
            raw = base64.b64decode(str(d["data_base64"]).split(",")[-1])
        except Exception:
            raise HTTPException(400, "ملف غير صالح")
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(400, "حجم الملف أكبر من 5 ميجا")
        fname = str(d.get("filename", "file.bin"))
        remote, stored = st.save_upload(fname, raw)
        item["upload_path"] = remote; item["filename"] = fname; item["size"] = len(raw)
    else:
        raise HTTPException(400, "أضف ملفاً أو رابطاً أو file_id")
    db["store"].append(item)
    st.save_db()
    return {"ok": True, "item": item}

@router.delete("/api/admin/store/{sid}")
async def api_store_delete(sid: str, request: Request, _=Depends(require_admin)):
    db = st.get_db()
    db["store"] = [x for x in db["store"] if x["id"] != sid]
    st.save_db()
    return {"ok": True}

@router.get("/api/admin/providers")
async def api_providers(request: Request, _=Depends(require_admin)):
    return {"ok": True, "providers": st.get_db()["providers"][::-1][:300]}

@router.post("/api/admin/providers/{pid}")
async def api_provider_update(pid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    p = next((x for x in db["providers"] if x["id"] == pid), None)
    if not p:
        raise HTTPException(404, "المزود غير موجود")
    if "active" in d:
        p["active"] = bool(d["active"])
    for k in ("name", "category", "desc", "phone", "city"):
        if k in d:
            p[k] = str(d[k])
    st.save_db()
    return {"ok": True, "provider": p}

@router.delete("/api/admin/providers/{pid}")
async def api_provider_delete(pid: str, request: Request, _=Depends(require_admin)):
    db = st.get_db()
    db["providers"] = [x for x in db["providers"] if x["id"] != pid]
    st.save_db()
    return {"ok": True}

@router.get("/api/admin/merchants")
async def api_merchants(request: Request, _=Depends(require_admin)):
    db = st.get_db()
    out = []
    for u in db["users"].values():
        if u.get("merchant") or u.get("plan") == "merchant":
            out.append({"id": u["id"], "name": u.get("name", ""), "plan": u.get("plan", ""), "plan_active": st.plan_active(u), "plan_expiry": u.get("plan_expiry", ""), "merchant": u.get("merchant")})
    return {"ok": True, "merchants": out}

@router.get("/api/admin/ads")
async def api_ads(request: Request, _=Depends(require_admin)):
    return {"ok": True, "ads": st.get_db()["ads"][::-1]}

@router.post("/api/admin/ads")
async def api_ads_add(request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    if not str(d.get("title", "")).strip() and not str(d.get("text", "")).strip():
        raise HTTPException(400, "أدخل عنواناً أو نصاً")
    a = {"id": st.new_id("ad"), "title": str(d.get("title", "")).strip(), "text": str(d.get("text", "")).strip(), "url": str(d.get("url", "")).strip(), "active": bool(d.get("active", True)), "created_at": st.now_iso()}
    db["ads"].append(a); st.save_db()
    return {"ok": True, "ad": a}

@router.delete("/api/admin/ads/{aid}")
async def api_ads_delete(aid: str, request: Request, _=Depends(require_admin)):
    db = st.get_db()
    db["ads"] = [x for x in db["ads"] if x["id"] != aid]
    st.save_db()
    return {"ok": True}

@router.get("/api/admin/tickets")
async def api_tickets(request: Request, _=Depends(require_admin)):
    return {"ok": True, "tickets": st.get_db()["tickets"][::-1][:300]}

@router.post("/api/admin/tickets/{tid}")
async def api_ticket_reply(tid: str, request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    t = next((x for x in db["tickets"] if x["id"] == tid), None)
    if not t:
        raise HTTPException(404, "التذكرة غير موجودة")
    reply = str(d.get("reply", "")).strip()
    if not reply:
        raise HTTPException(400, "أدخل الرد")
    try:
        await tg.send_message(int(t["user_id"]), f"📩 <b>رد الإدارة على رسالتك</b> <code>{t['id']}</code>:\n{tg.esc(reply)}")
    except Exception:
        pass
    t["reply"] = reply; t["status"] = "replied"; t["replied_at"] = st.now_iso(); st.save_db()
    return {"ok": True, "ticket": t}

@router.get("/api/admin/settings")
async def api_settings(request: Request, _=Depends(require_admin)):
    return {"ok": True, "settings": st.get_db()["settings"]}

@router.post("/api/admin/settings")
async def api_settings_update(request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    db = st.get_db()
    s = db["settings"]
    if "prices" in d and isinstance(d["prices"], dict):
        for k, v in d["prices"].items():
            try:
                s["prices"][k] = int(v)
            except Exception:
                pass
    for k in ("free_chat_daily",):
        if k in d:
            try: s[k] = int(d[k])
            except Exception: pass
    for k in ("store_title", "admin_note", "ai_prompt", "ai_training"):
        if k in d:
            s[k] = str(d[k])
    if "bundles" in d and isinstance(d["bundles"], list):
        s["bundles"] = d["bundles"]
    if "plans" in d and isinstance(d["plans"], dict):
        for pid, pv in d["plans"].items():
            if pid in s["plans"] and isinstance(pv, dict):
                for k in ("name", "desc"):
                    if k in pv: s["plans"][pid][k] = str(pv[k])
                for k in ("price", "points", "discount", "days"):
                    if k in pv:
                        try: s["plans"][pid][k] = int(pv[k])
                        except Exception: pass
    st.save_db()
    return {"ok": True, "settings": s}

@router.post("/api/admin/broadcast")
async def api_broadcast(request: Request, _=Depends(require_admin)):
    d = await body_json(request)
    text = str(d.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "أدخل نص الرسالة")
    db = st.get_db()
    sent = 0; failed = 0
    for uid in list(db["users"].keys()):
        j = await tg.send_message(int(uid), text)
        if j.get("ok"): sent += 1
        else: failed += 1
        await asyncio.sleep(0.05)
    return {"ok": True, "sent": sent, "failed": failed}

@router.get("/admin", response_class=HTMLResponse)
async def admin_page():
    return HTMLResponse(ADMIN_HTML)

ADMIN_HTML = r"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>لوحة تحكم مُنجِز</title>
<style>
:root{--navy:#0e1c30;--navy2:#142942;--gold:#c59a3a;--gold2:#e0b85a;--bg:#f5f3ee;--card:#fff;--ink:#182536;--mut:#6b7686;--ok:#1a7f5a;--bad:#b23b3b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Tahoma,Arial,sans-serif;font-size:14px}
header{background:var(--navy);color:#fff;padding:14px 20px;display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:9}
header h1{margin:0;font-size:20px}header h1 span{color:var(--gold2)}
#logoutBtn{background:transparent;border:1px solid #ffffff55;color:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
#loginBox{max-width:380px;margin:90px auto;background:#fff;padding:26px;border-radius:16px;box-shadow:0 14px 40px #0e1c3022;text-align:center}
#loginBox h2{color:var(--navy);margin:0 0 6px}#loginBox p{color:var(--mut);margin:0 0 18px}
input,select,textarea{font-family:inherit;font-size:14px;padding:9px 10px;border:1px solid #d8dce3;border-radius:9px;width:100%;background:#fff}
textarea{min-height:80px}button{font-family:inherit;cursor:pointer}
.btn{background:var(--navy);color:#fff;border:0;border-radius:9px;padding:9px 15px;font-size:14px}.btn.gold{background:var(--gold);color:#1d1608}.btn.sm{padding:5px 9px;font-size:12px;border-radius:7px}.btn.red{background:var(--bad)}.btn.green{background:var(--ok)}.btn.gray{background:#667085}
#app{display:none;max-width:1280px;margin:0 auto;padding:16px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px}
.tabs button{border:1px solid #d8dce3;background:#fff;border-radius:999px;padding:8px 14px;color:var(--navy);font-size:13px}
.tabs button.on{background:var(--navy);color:#fff;border-color:var(--navy)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:16px}
.card{background:#fff;border-radius:14px;padding:14px;box-shadow:0 4px 16px #0e1c300d;border:1px solid #edf0f4}
.card .n{font-size:24px;font-weight:bold;color:var(--navy)}.card .l{color:var(--mut);font-size:12px;margin-top:4px}
.panel{background:#fff;border-radius:14px;padding:16px;box-shadow:0 4px 16px #0e1c300d;border:1px solid #edf0f4;margin-bottom:16px;overflow:auto}
.panel h3{margin:0 0 12px;color:var(--navy);font-size:17px}
table{width:100%;border-collapse:collapse;min-width:700px}th,td{padding:9px 8px;border-bottom:1px solid #eef1f5;text-align:right;vertical-align:top}
th{color:var(--mut);font-weight:normal;font-size:12px;background:#fafbfc}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}.row>*{flex:1;min-width:120px}.row .btn{flex:0 0 auto}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;background:#eef2f8;color:var(--navy)}.badge.ok{background:#e5f5ee;color:var(--ok)}.badge.bad{background:#fbeaea;color:var(--bad)}.badge.gold{background:#fbf3df;color:#8a6516}
.mut{color:var(--mut);font-size:12px}.msg{margin-top:10px;color:var(--ok)}.err{color:var(--bad)}
.tabpane{display:none}.tabpane.on{display:block}
.row-actions{display:flex;gap:5px;flex-wrap:wrap}
@media(max-width:650px){header h1{font-size:16px}#app{padding:10px}.panel{padding:12px}}
</style></head><body>
<header><h1>مُنجِز <span>• لوحة التحكم</span></h1><button id="logoutBtn" onclick="logout()" style="display:none">خروج</button></header>
<div id="loginBox"><h2>لوحة تحكم مُنجِز</h2><p>أدخل كلمة مرور المدير</p><input id="pw" type="password" placeholder="كلمة المرور" onkeydown="if(event.key==='Enter')login()"><br><br><button class="btn gold" style="width:100%" onclick="login()">دخول</button><div id="loginMsg" class="err" style="margin-top:10px"></div></div>
<div id="app">
<div class="tabs" id="tabs"></div>
<div id="pane"></div>
</div>
<script>
const TABS=[['overview','نظرة عامة'],['payments','المدفوعات'],['orders','الطلبات'],['users','المستخدمون'],['codes','أكواد الشحن'],['store','المتجر'],['providers','مزودو الخدمات'],['merchants','التجار'],['ads','الإعلانات'],['tickets','الدعم'],['appointments','المواعيد'],['settings','الإعدادات'],['training','🧠 التدريب والبرومبت']];
let cur='overview', cache={};
async function api(path,method='GET',body){
  const opt={method,headers:{}};
  if(body!==undefined){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body);}
  const r=await fetch(path,opt);
  if(r.status===401){showLogin();throw new Error('401');}
  const j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.detail||('خطأ '+r.status));
  return j;
}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmt(iso){if(!iso)return '';try{const d=new Date(iso);return d.toLocaleString('ar-EG',{dateStyle:'short',timeStyle:'short'});}catch(e){return iso;}}
function toast(el,t,ok=true){el.innerHTML='<div class="'+(ok?'msg':'err')+'">'+esc(t)+'</div>';setTimeout(()=>{el.innerHTML='';},3500);}
function showLogin(){document.getElementById('loginBox').style.display='block';document.getElementById('app').style.display='none';document.getElementById('logoutBtn').style.display='none';}
async function login(){const b=document.getElementById('loginMsg');try{await api('/admin/login','POST',{password:document.getElementById('pw').value});boot();}catch(e){b.textContent=e.message;}}
async function logout(){await api('/admin/logout','POST',{});showLogin();}
async function boot(){try{await api('/api/admin/overview');document.getElementById('loginBox').style.display='none';document.getElementById('app').style.display='block';document.getElementById('logoutBtn').style.display='inline-block';renderTabs();show(cur);}catch(e){}}
function renderTabs(){document.getElementById('tabs').innerHTML=TABS.map(t=>'<button class="'+(t[0]===cur?'on':'')+'" onclick="show(\''+t[0]+'\')">'+t[1]+'</button>').join('');}
async function show(tab){cur=tab;renderTabs();const p=document.getElementById('pane');p.innerHTML='<div class="panel">جاري التحميل...</div>';try{await VIEWS[tab](p);}catch(e){p.innerHTML='<div class="panel err">'+esc(e.message)+'</div>';}}
const VIEWS={};
VIEWS.overview=async p=>{const d=await api('/api/admin/overview');const s=d.stats;
 p.innerHTML='<div class="cards">'+[['المستخدمون',s.users],['اشتراكات نشطة',s.active_plans],['تجار',s.merchants],['طلبات جديدة',s.orders_new],['مدفوعات معلقة',s.payments_pending],['تذاكر مفتوحة',s.tickets_open],['ملفات المتجر',s.store_items],['مزودون',s.providers],['إجمالي النقاط',s.points_total]].map(x=>'<div class="card"><div class="n">'+x[1]+'</div><div class="l">'+x[0]+'</div></div>').join('')+'</div>'
 +'<div class="panel"><h3>مدفوعات بانتظار التأكيد</h3>'+payTable(d.pending_payments)+'</div>'
 +'<div class="panel"><h3>أحدث المستخدمين</h3>'+usersTable(d.recent_users)+'</div>'
 +(d.bot_username?'<div class="panel">رابط البوت: <b>https://t.me/'+esc(d.bot_username)+'</b></div>':'');};
function payTable(list){if(!list.length)return '<div class="mut">لا توجد مدفوعات معلقة.</div>';return '<table><tr><th>الطلب</th><th>المستخدم</th><th>المنتج</th><th>المبلغ</th><th>التاريخ</th><th>إجراء</th></tr>'+list.map(p=>'<tr><td><code>'+esc(p.id)+'</code></td><td>'+esc(p.name)+'<div class="mut">'+esc(p.user_id)+'</div></td><td>'+esc(p.label)+'</td><td>'+p.price+' ريال</td><td>'+fmt(p.created_at)+'</td><td><div class="row-actions"><button class="btn green sm" onclick="payAct(\''+p.id+'\',\'paid\')">تأكيد الدفع</button><button class="btn red sm" onclick="payAct(\''+p.id+'\',\'cancelled\')">إلغاء</button></div></td></tr>').join('')+'</table>';}
async function payAct(id,st){if(!confirm('تأكيد تغيير حالة الطلب؟'))return;try{await api('/api/admin/payments/'+id,'POST',{status:st});show(cur);}catch(e){alert(e.message);}}
VIEWS.payments=async p=>{const d=await api('/api/admin/payments');p.innerHTML='<div class="panel"><h3>كل المدفوعات</h3><table><tr><th>الطلب</th><th>المستخدم</th><th>المنتج</th><th>المبلغ</th><th>الحالة</th><th>التاريخ</th><th>إجراء</th></tr>'+d.payments.map(x=>'<tr><td><code>'+esc(x.id)+'</code></td><td>'+esc(x.name)+'<div class="mut">'+esc(x.user_id)+'</div></td><td>'+esc(x.label)+'</td><td>'+x.price+'</td><td><span class="badge '+(x.status==='paid'?'ok':x.status==='pending'?'gold':'bad')+'">'+statusAr(x.status)+'</span></td><td>'+fmt(x.created_at)+'</td><td>'+(x.status==='pending'?'<button class="btn green sm" onclick="payAct(\''+x.id+'\',\'paid\')">تأكيد</button> <button class="btn red sm" onclick="payAct(\''+x.id+'\',\'cancelled\')">إلغاء</button>':'')+'</td></tr>').join('')+'</table></div>';};
function statusAr(s){return {new:'جديد',processing:'قيد التنفيذ',done:'مكتمل',cancelled:'ملغي',pending:'معلق',paid:'مدفوع',open:'مفتوح',replied:'تم الرد'}[s]||s;}
function usersTable(list){if(!list.length)return '<div class="mut">لا يوجد مستخدمون.</div>';return '<table><tr><th>المستخدم</th><th>النقاط</th><th>الاشتراك</th><th>آخر نشاط</th><th>إجراءات</th></tr>'+list.map(u=>'<tr><td>'+esc(u.name)+'<div class="mut">'+esc(u.username||'')+' • '+esc(u.id)+'</div></td><td><b>'+u.points+'</b></td><td>'+(u.plan_active?'<span class="badge gold">'+esc(u.plan)+' — '+fmt(u.plan_expiry)+'</span>':(u.plan?'<span class="badge">'+esc(u.plan)+' منتهي</span>':'<span class="mut">—</span>'))+'</td><td>'+fmt(u.last_seen)+'</td><td><div class="row-actions"><button class="btn sm" onclick="addPts(\''+u.id+'\',10)">+10</button><button class="btn sm" onclick="addPts(\''+u.id+'\',50)">+50</button><button class="btn sm gray" onclick="addPts(\''+u.id+'\',-10)">-10</button><button class="btn sm gold" onclick="setPlan(\''+u.id+'\',\'plus\')">بلس</button><button class="btn sm gold" onclick="setPlan(\''+u.id+'\',\'merchant\')">تاجر</button><button class="btn sm red" onclick="setPlan(\''+u.id+'\',\'none\')">إلغاء</button></div></td></tr>').join('')+'</table>';}
async function addPts(id,delta){const v=prompt('عدد النقاط (سالب للخصم):',delta);if(v===null)return;try{await api('/api/admin/users/'+id+'/points','POST',{delta:parseInt(v)});show(cur);}catch(e){alert(e.message);}}
async function setPlan(id,plan){if(!confirm('تغيير اشتراك المستخدم؟'))return;try{await api('/api/admin/users/'+id+'/plan','POST',{plan});show(cur);}catch(e){alert(e.message);}}
VIEWS.users=async p=>{await loadUsers(p,'');};
async function loadUsers(p,q){const d=await api('/api/admin/users?q='+encodeURIComponent(q));p.innerHTML='<div class="panel"><h3>المستخدمون</h3><div class="row"><input id="uq" placeholder="بحث بالاسم أو المعرف" value="'+esc(q)+'" onkeydown="if(event.key===\'Enter\')document.getElementById(\'searchBtn\').click()"><button id="searchBtn" class="btn" onclick="loadUsers(document.getElementById(\'pane\'),document.getElementById(\'uq\').value)">بحث</button></div>'+usersTable(d.users)+'</div>';}
VIEWS.orders=async p=>{const d=await api('/api/admin/orders');p.innerHTML='<div class="panel"><h3>الطلبات</h3>'+(d.orders.length?'<table><tr><th>الطلب</th><th>المستخدم</th><th>الخدمة والتفاصيل</th><th>الهاتف</th><th>الحالة</th><th>التاريخ</th><th>إجراء</th></tr>'+d.orders.map(o=>'<tr><td><code>'+esc(o.id)+'</code></td><td>'+esc(o.name)+'<div class="mut">'+esc(o.user_id)+'</div></td><td><b>'+esc(o.service)+'</b><div class="mut">'+esc(o.details)+'</div></td><td>'+esc(o.phone)+'</td><td><span class="badge">'+statusAr(o.status)+'</span></td><td>'+fmt(o.created_at)+'</td><td><div class="row-actions"><button class="btn sm gold" onclick="ordAct(\''+o.id+'\',\'processing\')">تنفيذ</button><button class="btn sm green" onclick="ordAct(\''+o.id+'\',\'done\')">إكمال</button><button class="btn sm red" onclick="ordAct(\''+o.id+'\',\'cancelled\')">إلغاء</button></div></td></tr>').join('')+'</table>':'<div class="mut">لا توجد طلبات.</div>')+'</div>';};
async function ordAct(id,st){try{await api('/api/admin/orders/'+id,'POST',{status:st});show(cur);}catch(e){alert(e.message);}}
VIEWS.codes=async p=>{const d=await api('/api/admin/codes');p.innerHTML='<div class="panel"><h3>توليد أكواد شحن</h3><div class="row"><input id="cCount" type="number" value="5" min="1" max="100" placeholder="العدد"><input id="cPoints" type="number" value="50" min="1" placeholder="النقاط لكل كود"><input id="cPrefix" value="MJ" placeholder="بادئة"><button class="btn gold" onclick="genCodes()">توليد</button></div><div id="cMsg"></div></div><div class="panel"><h3>الأكواد</h3>'+(d.codes.length?'<table><tr><th>الكود</th><th>النقاط</th><th>الحالة</th><th>استخدمه</th><th>التاريخ</th><th></th></tr>'+d.codes.map(c=>'<tr><td><code>'+esc(c.code)+'</code></td><td>'+c.points+'</td><td>'+(c.used_by?'<span class="badge bad">مستخدم</span>':'<span class="badge ok">متاح</span>')+'</td><td>'+esc(c.used_name||'')+'</td><td>'+fmt(c.created_at)+'</td><td>'+(c.used_by?'':'<button class="btn sm red" onclick="delCode(\''+c.code+'\')">حذف</button>')+'</td></tr>').join('')+'</table>':'<div class="mut">لا توجد أكواد.</div>')+'</div>';};
async function genCodes(){try{const d=await api('/api/admin/codes','POST',{count:+document.getElementById('cCount').value,points:+document.getElementById('cPoints').value,prefix:document.getElementById('cPrefix').value});toast(document.getElementById('cMsg'),'تم توليد '+d.codes.length+' كود');show('codes');}catch(e){alert(e.message);}}
async function delCode(c){if(!confirm('حذف الكود '+c+'؟'))return;try{await api('/api/admin/codes/'+encodeURIComponent(c),'DELETE');show(cur);}catch(e){alert(e.message);}}
VIEWS.store=async p=>{const d=await api('/api/admin/store');p.innerHTML='<div class="panel"><h3>إضافة ملف للمتجر</h3><div class="row"><input id="stTitle" placeholder="عنوان الملف"><input id="stPrice" type="number" min="0" value="50" placeholder="السعر بالنقاط"></div><div class="row"><input id="stDesc" placeholder="وصف مختصر"></div><div class="row"><input id="stFile" type="file"><input id="stUrl" placeholder="أو رابط مباشر (اختياري)"></div><div class="row"><input id="stFileId" placeholder="أو Telegram file_id (اختياري)"><button class="btn gold" onclick="addStore()">إضافة</button></div><div id="stMsg"></div></div><div class="panel"><h3>ملفات المتجر</h3>'+(d.store.length?'<table><tr><th>العنوان</th><th>الوصف</th><th>النقاط</th><th>التحميلات</th><th>المصدر</th><th></th></tr>'+d.store.map(s=>'<tr><td>'+esc(s.title)+'</td><td>'+esc(s.desc)+'</td><td>'+s.price_points+'</td><td>'+(s.downloads||0)+'</td><td class="mut">'+esc(s.filename||'')+(s.upload_path?' • مرفوع':s.file_id?' • file_id':s.url?' • رابط':'')+'</td><td><button class="btn sm red" onclick="delStore(\''+s.id+'\')">حذف</button></td></tr>').join('')+'</table>':'<div class="mut">المتجر فارغ.</div>')+'</div>';};
async function addStore(){const f=document.getElementById('stFile').files[0];const body={title:document.getElementById('stTitle').value,desc:document.getElementById('stDesc').value,price_points:+document.getElementById('stPrice').value,url:document.getElementById('stUrl').value,file_id:document.getElementById('stFileId').value};if(f){if(f.size>5*1024*1024){alert('الملف أكبر من 5 ميجا');return;}body.filename=f.name;body.data_base64=await new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>res(r.result);r.onerror=rej;r.readAsDataURL(f);});}try{await api('/api/admin/store','POST',body);show('store');}catch(e){alert(e.message);}}
async function delStore(id){if(!confirm('حذف الملف؟'))return;try{await api('/api/admin/store/'+id,'DELETE');show(cur);}catch(e){alert(e.message);}}
VIEWS.providers=async p=>{const d=await api('/api/admin/providers');p.innerHTML='<div class="panel"><h3>مزودو الخدمات</h3>'+(d.providers.length?'<table><tr><th>النشاط</th><th>التصنيف</th><th>الوصف</th><th>التواصل</th><th>الحالة</th><th></th></tr>'+d.providers.map(x=>'<tr><td><b>'+esc(x.name)+'</b><div class="mut">'+esc(x.owner_id||'')+'</div></td><td>'+esc(x.category)+'</td><td>'+esc(x.desc)+'</td><td>'+esc(x.phone)+'<div class="mut">'+esc(x.city)+'</div></td><td>'+(x.active?'<span class="badge ok">منشور</span>':'<span class="badge gold">بانتظار الموافقة</span>')+'</td><td><div class="row-actions"><button class="btn sm green" onclick="provToggle(\''+x.id+'\','+(!x.active)+')">'+(x.active?'إخفاء':'نشر')+'</button><button class="btn sm red" onclick="provDel(\''+x.id+'\')">حذف</button></div></td></tr>').join('')+'</table>':'<div class="mut">لا يوجد مزودون.</div>')+'</div>';};
async function provToggle(id,active){try{await api('/api/admin/providers/'+id,'POST',{active});show(cur);}catch(e){alert(e.message);}}
async function provDel(id){if(!confirm('حذف المزود؟'))return;try{await api('/api/admin/providers/'+id,'DELETE');show(cur);}catch(e){alert(e.message);}}
VIEWS.merchants=async p=>{const d=await api('/api/admin/merchants');p.innerHTML='<div class="panel"><h3>التجار وصفحات الأنشطة</h3>'+(d.merchants.length?'<table><tr><th>المستخدم</th><th>النشاط</th><th>التصنيف</th><th>الهاتف</th><th>المدينة</th><th>الاشتراك</th></tr>'+d.merchants.map(m=>'<tr><td>'+esc(m.name)+'<div class="mut">'+esc(m.id)+'</div></td><td>'+esc((m.merchant||{}).name||'')+'</td><td>'+esc((m.merchant||{}).category||'')+'</td><td>'+esc((m.merchant||{}).phone||'')+'</td><td>'+esc((m.merchant||{}).city||'')+'</td><td>'+(m.plan_active?'<span class="badge ok">نشط</span>':'<span class="badge bad">منتهي</span>')+'</td></tr>').join('')+'</table>':'<div class="mut">لا يوجد تجار.</div>')+'</div>';};
VIEWS.ads=async p=>{const d=await api('/api/admin/ads');p.innerHTML='<div class="panel"><h3>إضافة إعلان</h3><div class="row"><input id="adTitle" placeholder="العنوان"><input id="adUrl" placeholder="الرابط (اختياري)"></div><div class="row"><input id="adText" placeholder="نص الإعلان"><button class="btn gold" onclick="addAd()">إضافة</button></div></div><div class="panel"><h3>الإعلانات</h3>'+(d.ads.length?'<table><tr><th>العنوان</th><th>النص</th><th>الرابط</th><th>التاريخ</th><th></th></tr>'+d.ads.map(a=>'<tr><td><b>'+esc(a.title)+'</b></td><td>'+esc(a.text)+'</td><td class="mut">'+esc(a.url)+'</td><td>'+fmt(a.created_at)+'</td><td><button class="btn sm red" onclick="delAd(\''+a.id+'\')">حذف</button></td></tr>').join('')+'</table>':'<div class="mut">لا توجد إعلانات.</div>')+'</div>';};
async function addAd(){try{await api('/api/admin/ads','POST',{title:document.getElementById('adTitle').value,text:document.getElementById('adText').value,url:document.getElementById('adUrl').value});show('ads');}catch(e){alert(e.message);}}
async function delAd(id){if(!confirm('حذف الإعلان؟'))return;try{await api('/api/admin/ads/'+id,'DELETE');show(cur);}catch(e){alert(e.message);}}
VIEWS.tickets=async p=>{const d=await api('/api/admin/tickets');p.innerHTML='<div class="panel"><h3>رسائل الدعم وطلبات الإعلان</h3>'+(d.tickets.length?'<table><tr><th>النوع</th><th>المستخدم</th><th>الرسالة</th><th>الحالة</th><th>التاريخ</th><th>الرد</th></tr>'+d.tickets.map(t=>'<tr><td><span class="badge">'+(t.kind==='ad_request'?'إعلان':'دعم')+'</span><div class="mut">'+esc(t.id)+'</div></td><td>'+esc(t.name)+'<div class="mut">'+esc(t.user_id)+'</div></td><td>'+esc(t.text)+'</td><td><span class="badge '+(t.status==='open'?'gold':'ok')+'">'+statusAr(t.status)+'</span></td><td>'+fmt(t.created_at)+'</td><td>'+(t.reply?'<div class="mut">'+esc(t.reply)+'</div>':'<button class="btn sm" onclick="replyTicket(\''+t.id+'\')">رد</button>')+'</td></tr>').join('')+'</table>':'<div class="mut">لا توجد رسائل.</div>')+'</div>';};
async function replyTicket(id){const v=prompt('نص الرد الذي سيرسل للمستخدم:');if(!v)return;try{await api('/api/admin/tickets/'+id,'POST',{reply:v});show(cur);}catch(e){alert(e.message);}}
VIEWS.appointments=async p=>{const d=await api('/api/admin/appointments');p.innerHTML='<div class="panel"><h3>المواعيد</h3>'+(d.appointments.length?'<table><tr><th>العنوان</th><th>المستخدم</th><th>الوقت</th><th>التذكير</th><th>الحالة</th><th></th></tr>'+d.appointments.map(a=>'<tr><td>'+esc(a.title)+'</td><td>'+esc(a.user_id)+'</td><td>'+fmt(a.when)+'</td><td>'+(a.reminded?'تم':'بانتظار')+'</td><td>'+(a.cancelled?'<span class="badge bad">ملغي</span>':a.done?'<span class="badge">منتهي</span>':'<span class="badge ok">نشط</span>')+'</td><td><button class="btn sm red" onclick="delAppt(\''+a.id+'\')">حذف</button></td></tr>').join('')+'</table>':'<div class="mut">لا توجد مواعيد.</div>')+'</div>';};
async function delAppt(id){try{await api('/api/admin/appointments/'+id,'DELETE');show(cur);}catch(e){alert(e.message);}}
VIEWS.settings=async p=>{const d=await api('/api/admin/settings');p.innerHTML='<div class="panel"><h3>الإعدادات</h3><div class="row"><input id="setStore" value="'+esc(d.settings.store_title||'')+'" placeholder="اسم المتجر"><input id="setFree" type="number" value="'+d.settings.free_chat_daily+'" placeholder="محادثات مجانية يومياً"></div><h3>الأسعار (نقاط)</h3><div class="row" id="pricesRow">'+Object.entries(d.settings.prices).map(([k,v])=>'<label style="min-width:110px;flex:1">'+k+'<input data-price="'+k+'" type="number" value="'+v+'" style="margin-top:4px"></label>').join('')+'</div><button class="btn gold" onclick="saveSettings()">حفظ الإعدادات</button><div id="setMsg"></div></div><div class="panel"><h3>إرسال رسالة جماعية</h3><div class="row"><textarea id="bcText" placeholder="نص الرسالة لكل المستخدمين"></textarea></div><button class="btn" onclick="sendBroadcast()">إرسال للجميع</button><div id="bcMsg"></div></div>';};
VIEWS.training=async p=>{const d=await api('/api/admin/settings');const s=d.settings;p.innerHTML='<div class="panel"><h3>🧠 البرومبت الأساسي (شخصية البوت)</h3><div class="mut">تعليمات النظام للبوت في كل رد. اتركه فارغاً لاستخدام البرومبت الافتراضي.</div><textarea id="trPrompt" style="width:100%;min-height:160px;margin-top:8px"></textarea></div><div class="panel"><h3>📚 التدريب: أي شيء تبيه البوت يعرفه</h3><div class="mut">معلومات وتعليمات إضافية يلتزم بها البوت (خدماتك، أسعارك، أسلوب الرد، أسئلة العملاء الشائعة...).</div><textarea id="trTraining" style="width:100%;min-height:280px;margin-top:8px" placeholder="اكتب هنا كل ما تريد أن يتعلمه البوت..."></textarea></div><button class="btn gold" onclick="saveTraining()">حفظ التدريب والبرومبت</button><div id="trMsg"></div>';document.getElementById('trPrompt').value=s.ai_prompt||'';document.getElementById('trTraining').value=s.ai_training||'';};
async function saveTraining(){try{await api('/api/admin/settings','POST',{ai_prompt:document.getElementById('trPrompt').value,ai_training:document.getElementById('trTraining').value});toast(document.getElementById('trMsg'),'تم الحفظ');}catch(e){alert(e.message);}}
async function saveSettings(){const prices={};document.querySelectorAll('[data-price]').forEach(i=>prices[i.dataset.price]=+i.value);try{await api('/api/admin/settings','POST',{prices,store_title:document.getElementById('setStore').value,free_chat_daily:+document.getElementById('setFree').value});toast(document.getElementById('setMsg'),'تم الحفظ');}catch(e){alert(e.message);}}
async function sendBroadcast(){if(!confirm('إرسال الرسالة لكل المستخدمين؟'))return;try{const d=await api('/api/admin/broadcast','POST',{text:document.getElementById('bcText').value});toast(document.getElementById('bcMsg'),'أُرسلت لـ '+d.sent+' وفشلت '+d.failed);}catch(e){alert(e.message);}}
boot();
</script></body></html>"""
