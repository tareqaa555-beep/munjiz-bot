import asyncio, base64, io, json, logging, math, re, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import config as cfg
import storage as st
import tg
import ai
import files as fl

log = logging.getLogger("munjiz.handlers")
ADEN = timezone(timedelta(hours=3))
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

MAIN_BUTTONS = {
    "🤖 المساعد الذكي": "chat",
    "📝 تلخيص وترجمة": "sum",
    "✍️ محتوى": "content",
    "🎨 صور وتصاميم": "img",
    "🎙️ الصوت": "audio",
    "📁 الملفات": "files",
    "🛒 المتجر": "store",
    "💼 الخدمات والطلبات": "services",
    "🏪 نشاطي التجاري": "merchant",
    "📅 المواعيد": "appts",
    "📣 الإعلانات": "ads",
    "💎 حسابي": "account",
    "☎️ الدعم": "support",
}
MAIN_KB = {"inline_keyboard": [
    [{"text": "🤖 المساعد الذكي", "callback_data": "menu:chat"}, {"text": "📝 تلخيص وترجمة", "callback_data": "menu:sum"}],
    [{"text": "✍️ محتوى", "callback_data": "menu:content"}, {"text": "🎨 صور وتصاميم", "callback_data": "menu:img"}],
    [{"text": "🎙️ الصوت", "callback_data": "menu:audio"}, {"text": "📁 الملفات", "callback_data": "menu:files"}],
    [{"text": "🛒 المتجر", "callback_data": "menu:store"}, {"text": "💼 الخدمات والطلبات", "callback_data": "menu:services"}],
    [{"text": "🏪 نشاطي التجاري", "callback_data": "menu:merchant"}, {"text": "📅 المواعيد", "callback_data": "menu:appts"}],
    [{"text": "📣 الإعلانات", "callback_data": "menu:ads"}, {"text": "💎 حسابي", "callback_data": "menu:account"}],
    [{"text": "☎️ الدعم", "callback_data": "menu:support"}],
]}

def kb(rows):
    return {"inline_keyboard": rows}

def btn(text, data):
    return {"text": text, "callback_data": data}

def fmt_time(iso):
    try:
        d = datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(ADEN).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso or ""

def now():
    return datetime.now(timezone.utc)

def price_of(kind, db=None, u=None):
    db = db or st.get_db()
    p = int(db["settings"]["prices"].get(kind, 1))
    if u and kind in ("image", "poster", "video", "file", "excel", "qr", "cv"):
        d = st.user_discount(u, db)
        if d:
            p = max(1, round(p * (100 - d) / 100))
    return p

def charge(u, kind, allow_free_chat=True):
    db = st.get_db()
    u["_trial_charge"] = 0
    if kind == "chat" and allow_free_chat:
        left = st.free_chat_left(u, db)
        if left > 0:
            u["free_chat_used"] = int(u.get("free_chat_used", 0)) + 1
            st.save_db()
            return 0, True
    cost = price_of(kind, db, u)
    tp = st.trial_left(u)
    use_trial = min(tp, cost)
    pay = cost - use_trial
    if int(u.get("points", 0)) < pay:
        return None, False
    if use_trial:
        u["trial_points"] = tp - use_trial
    if pay:
        u["points"] = int(u.get("points", 0)) - pay
    u["_trial_charge"] = use_trial
    st.save_db()
    return cost, False

def refund(u, cost, free_used=False):
    tc = int(u.pop("_trial_charge", 0) or 0)
    if cost and cost > 0:
        trial_back = min(int(cost), tc)
        if trial_back:
            u["trial_points"] = int(u.get("trial_points", 0)) + trial_back
        rest = int(cost) - trial_back
        if rest > 0:
            u["points"] = int(u.get("points", 0)) + rest
    if free_used:
        u["free_chat_used"] = max(0, int(u.get("free_chat_used", 0)) - 1)
    st.save_db()

async def notify_admin(text, reply_markup=None):
    if cfg.ADMIN_CHAT_ID:
        try:
            await tg.send_message(cfg.ADMIN_CHAT_ID, text, reply_markup)
        except Exception as e:
            log.warning("notify_admin: %s", e)

async def typing(chat_id):
    await tg.api("sendChatAction", {"chat_id": chat_id, "action": "typing"})

async def safe_send(chat_id, text, reply_markup=None):
    return await tg.send_long(chat_id, text, reply_markup)

def insufficient_text(u, kind):
    db = st.get_db()
    cost = price_of(kind, db, u)
    return f"⚠️ نقاطك لا تكفي. تكلفة الخدمة {cost} نقطة ولديك {u.get('points',0)} نقطة.\nيمكنك شراء نقاط من «💎 حسابي» ثم إعادة المحاولة."

def reset_state(u):
    u["state"] = ""
    u["state_data"] = {}
    st.save_db()

async def send_menu(chat_id, u):
    left = st.free_chat_left(u)
    plan = ""
    if st.plan_active(u):
        p = st.get_db()["settings"]["plans"].get(u.get("plan"), {})
        plan = f"\n⭐ اشتراكك: {p.get('name', u.get('plan'))} حتى {fmt_time(u.get('plan_expiry',''))}"
    trial = st.trial_left(u)
    trial_txt = f"\n🎁 نقاط التجربة المجانية: <b>{trial}</b> (تنتهي {fmt_time(u.get('trial_until',''))})" if trial > 0 else ""
    txt = f"أهلاً {tg.esc(u.get('name',''))} 👋\nرصيدك: <b>{u.get('points',0)}</b> نقطة | محادثات مجانية اليوم: {left}{plan}{trial_txt}\n\nاختر خدمة من الأزرار أدناه."
    await tg.send_message(chat_id, txt, MAIN_KB)

async def show_account(chat_id, u):
    db = st.get_db()
    left = st.free_chat_left(u, db)
    plan_txt = "لا يوجد اشتراك"
    if st.plan_active(u):
        p = db["settings"]["plans"].get(u.get("plan"), {})
        plan_txt = f"{p.get('name', u.get('plan'))} — ينتهي {fmt_time(u.get('plan_expiry',''))}"
    trial = st.trial_left(u)
    trial_line = f"🎁 نقاط التجربة المجانية: <b>{trial}</b> — تنتهي {fmt_time(u.get('trial_until',''))}\n" if trial > 0 else ""
    txt = (
        f"💎 <b>حسابي</b>\n\n"
        f"👤 الاسم: {tg.esc(u.get('name',''))}\n"
        f"🆔 المعرف: <code>{u.get('id')}</code>\n"
        f"💰 النقاط: <b>{u.get('points',0)}</b>\n"
        f"{trial_line}"
        f"🤖 محادثات مجانية متبقية اليوم: {left}\n"
        f"⭐ الاشتراك: {tg.esc(plan_txt)}\n"
        f"🎟️ كود الإحالة: <code>{u.get('referral_code','')}</code>\n"
        f"🔗 رابط الإحالة: https://t.me/{(await bot_username())}?start=ref_{u.get('referral_code','')}"
    )
    rows = [
        [btn("🛍️ شراء نقاط", "acc:buy"), btn("⭐ الاشتراكات", "acc:plans")],
        [btn("🎟️ كود شحن", "acc:code"), btn("🎁 دعوة صديق", "acc:ref")],
        [btn("🧾 طلبات الشراء", "acc:payments")],
        [btn("🔙 رجوع", "end")],
    ]
    await tg.send_message(chat_id, txt, kb(rows))

_bot_username = ""
async def bot_username():
    global _bot_username
    if not _bot_username:
        j = await tg.get_me()
        _bot_username = (j.get("result") or {}).get("username", "") if j.get("ok") else ""
    return _bot_username

async def show_services(chat_id, u):
    txt = (
        "💼 <b>الخدمات والطلبات</b>\n\n"
        "اطلب أي خدمة (تصميم، تطبيق، إعلان، تركيب، صيانة...) وسيصل طلبك للمدير، وتقدر تضيف نشاطك لمزودي الخدمات."
    )
    rows = [
        [btn("➕ طلب خدمة جديد", "ord:new")],
        [btn("📋 طلباتي", "ord:list"), btn("🧰 مزودو الخدمات", "prov:list")],
        [btn("🏪 أضف نشاطك للمزودين", "prov:add")],
        [btn("🔙 رجوع", "end")],
    ]
    await tg.send_message(chat_id, txt, kb(rows))

async def show_files_menu(chat_id, u):
    db = st.get_db()
    prices = db["settings"]["prices"]
    txt = (
        "📁 <b>الملفات</b>\n\n"
        f"ضغط صورة ({prices['file']}) • صورة إلى PDF ({prices['file']}) • دمج PDF ({prices['file']})\n"
        f"استخراج نص PDF ({prices['file']}) • قراءة OCR ({prices['file']}) • قراءة Word ({prices['file']})\n"
        f"رمز QR ({prices['qr']}) • سيرة ذاتية Word ({prices['cv']}) • تحليل Excel ({prices['excel']})"
    )
    rows = [
        [btn("🗜️ ضغط صورة", "file:compress"), btn("🖼️ صورة إلى PDF", "file:img2pdf")],
        [btn("📎 دمج PDF", "file:merge"), btn("📄 استخراج نص PDF", "file:pdftext")],
        [btn("🔎 OCR قراءة صورة", "file:ocr"), btn("📝 قراءة Word", "file:docx")],
        [btn("🔳 رمز QR", "file:qr"), btn("📑 تحليل Excel", "file:excel")],
        [btn("🧾 سيرة ذاتية Word", "file:cv")],
        [btn("🔙 رجوع", "end")],
    ]
    await tg.send_message(chat_id, txt, kb(rows))

async def show_merchant(chat_id, u):
    db = st.get_db()
    m = u.get("merchant")
    active = bool(st.plan_active(u) and u.get("plan") == "merchant")
    if not active:
        txt = (
            "🏪 <b>نشاطي التجاري</b>\n\n"
            "باقة التاجر تمنحك صفحة نشاط داخل منصة مُنجِز، واستقبال طلبات ومواعيد غير محدودة، و100 نقطة شهرياً.\n"
            f"السعر: {db['settings']['plans']['merchant']['price']} ريال / شهر."
        )
        await tg.send_message(chat_id, txt, kb([[btn("⭐ اشترك في باقة التاجر", "plan:merchant")], [btn("💎 حسابي", "acc:menu")], [btn("🔙 رجوع", "end")]]))
        return
    if not m:
        m = {"name": u.get("name"), "category": "", "desc": "", "phone": "", "city": ""}
        u["merchant"] = m
        st.save_db()
    orders = [o for o in db["orders"] if str(o.get("provider_id", "")) == str(u.get("id"))]
    appts = [a for a in db["appointments"] if str(a.get("provider_id", "")) == str(u.get("id"))]
    txt = (
        "🏪 <b>صفحة نشاطي التجاري</b>\n\n"
        f"الاسم: {tg.esc(m.get('name',''))}\n"
        f"التصنيف: {tg.esc(m.get('category','—'))}\n"
        f"الوصف: {tg.esc(m.get('desc','—'))}\n"
        f"الهاتف: {tg.esc(m.get('phone','—'))}\n"
        f"المدينة: {tg.esc(m.get('city','—'))}\n\n"
        f"📥 الطلبات الواردة: {len(orders)} | 📅 المواعيد: {len(appts)}"
    )
    rows = [
        [btn("✏️ تعديل بيانات الصفحة", "mer:edit")],
        [btn("📥 طلباتي الواردة", "mer:orders"), btn("📅 مواعيدي", "appt:list")],
        [btn("📣 طلب إعلان", "ad:req")],
        [btn("🔙 رجوع", "end")],
    ]
    await tg.send_message(chat_id, txt, kb(rows))

async def show_appts(chat_id, u):
    db = st.get_db()
    mine = [a for a in db["appointments"] if str(a.get("user_id")) == str(u.get("id")) and not a.get("done")]
    mine.sort(key=lambda a: a.get("when", ""))
    txt = "📅 <b>المواعيد والتذكير</b>\n\n"
    rows = []
    if not mine:
        txt += "لا توجد مواعيد قادمة."
    else:
        for a in mine[:12]:
            txt += f"• {tg.esc(a['title'])} — {fmt_time(a['when'])}\n"
            rows.append([btn(f"🗑️ حذف {a['title'][:20]}", f"appt:del:{a['id']}")])
    rows.append([btn("➕ إضافة موعد", "appt:new")])
    rows.append([btn("🔙 رجوع", "end")])
    await tg.send_message(chat_id, txt, kb(rows))

async def show_ads(chat_id, u):
    db = st.get_db()
    ads = [a for a in db["ads"] if a.get("active", True)]
    txt = "📣 <b>الإعلانات والقنوات</b>\n\n"
    if ads:
        for a in ads[-10:]:
            txt += f"🔹 <b>{tg.esc(a.get('title',''))}</b>\n{tg.esc(a.get('text',''))}\n"
            if a.get("url"):
                txt += f"🔗 {tg.esc(a['url'])}\n"
            txt += "\n"
    else:
        txt += "لا توجد إعلانات حالياً.\n"
    txt += "للإعلان هنا أو إضافة قناتك تواصل مع الإدارة عبر زر «طلب إعلان»."
    await tg.send_message(chat_id, txt, kb([[btn("📢 طلب إعلان", "ad:req")], [btn("🔙 رجوع", "end")]]))

async def show_providers(chat_id, u, page=0):
    db = st.get_db()
    provs = [p for p in db["providers"] if p.get("active", True)]
    if not provs:
        await tg.send_message(chat_id, "🧰 لا يوجد مزودو خدمات منشورون بعد. يمكنك إضافة نشاطك عبر «أضف نشاطك للمزودين».", kb([[btn("➕ أضف نشاطك", "prov:add")], [btn("🔙 رجوع", "end")]]))
        return
    provs.sort(key=lambda p: p.get("created_at", ""), reverse=True)
    chunk = provs[page*5:(page+1)*5]
    txt = "🧰 <b>مزودو الخدمات</b>\n\n"
    for p in chunk:
        txt += f"🔸 <b>{tg.esc(p.get('name',''))}</b> — {tg.esc(p.get('category',''))}\n{tg.esc(p.get('desc',''))}\n📞 {tg.esc(p.get('phone',''))} | {tg.esc(p.get('city',''))}\n\n"
    rows = []
    nav = []
    if page > 0:
        nav.append(btn("◀️ السابق", f"prov:page:{page-1}"))
    if (page+1)*5 < len(provs):
        nav.append(btn("التالي ▶️", f"prov:page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("➕ أضف نشاطك", "prov:add")])
    rows.append([btn("🔙 رجوع", "end")])
    await tg.send_message(chat_id, txt, kb(rows))

async def show_orders(chat_id, u):
    db = st.get_db()
    mine = [o for o in db["orders"] if str(o.get("user_id")) == str(u.get("id"))]
    mine.sort(key=lambda o: o.get("created_at", ""), reverse=True)
    if not mine:
        await tg.send_message(chat_id, "📋 لا توجد طلبات بعد.", kb([[btn("➕ طلب خدمة جديد", "ord:new")], [btn("🔙 رجوع", "end")]]))
        return
    txt = "📋 <b>طلباتي</b>\n\n"
    for o in mine[:10]:
        txt += f"• طلب <code>{o['id']}</code>: {tg.esc(o.get('service',''))}\nالحالة: {status_ar(o.get('status','new'))} — {fmt_time(o.get('created_at',''))}\n\n"
    await safe_send(chat_id, txt, kb([[btn("➕ طلب خدمة جديد", "ord:new")], [btn("🔙 رجوع", "end")]]))

def status_ar(s):
    return {"new":"جديد","processing":"قيد التنفيذ","done":"مكتمل","cancelled":"ملغي","pending":"بانتظار الدفع","paid":"مدفوع","active":"نشط"}.get(s, s)

async def show_merchant_orders(chat_id, u):
    db = st.get_db()
    mine = [o for o in db["orders"] if str(o.get("provider_id", "")) == str(u.get("id"))]
    mine.sort(key=lambda o: o.get("created_at", ""), reverse=True)
    if not mine:
        await tg.send_message(chat_id, "📥 لا توجد طلبات واردة لنشاطك بعد.", kb([[btn("🔙 رجوع", "end")]]))
        return
    txt = "📥 <b>طلبات نشاطي</b>\n\n"
    for o in mine[:12]:
        txt += f"• <code>{o['id']}</code> {tg.esc(o.get('service',''))}\nمن: {tg.esc(o.get('name',''))} — {tg.esc(o.get('phone',''))}\nالحالة: {status_ar(o.get('status','new'))}\n\n"
    await safe_send(chat_id, txt, kb([[btn("🔙 رجوع", "end")]]))

async def show_payments(chat_id, u):
    db = st.get_db()
    mine = [p for p in db["payments"] if str(p.get("user_id")) == str(u.get("id"))]
    mine.sort(key=lambda p: p.get("created_at", ""), reverse=True)
    if not mine:
        await tg.send_message(chat_id, "🧾 لا توجد طلبات شراء بعد.", kb([[btn("🛍️ شراء نقاط", "acc:buy")], [btn("🔙 رجوع", "end")]]))
        return
    txt = "🧾 <b>طلبات الشراء</b>\n\n"
    for p in mine[:10]:
        txt += f"• <code>{p['id']}</code> — {tg.esc(p.get('label',''))} — {p.get('price',0)} ريال — {status_ar(p.get('status','pending'))}\n"
    await safe_send(chat_id, txt, kb([[btn("🔙 رجوع", "end")]]))

async def show_plans(chat_id, u):
    db = st.get_db()
    txt = "⭐ <b>الاشتراكات</b>\n\n"
    rows = []
    for pid, p in db["settings"]["plans"].items():
        txt += f"🔹 <b>{tg.esc(p['name'])}</b> — {p['price']} ريال / {p.get('days',30)} يوم\n{p.get('desc','')}\nنقاط: {p.get('points',0)}\n\n"
        rows.append([btn(f"اشترك: {p['name']} ({p['price']} ريال)", f"plan:{pid}")])
    txt += "بعد الطلب يتواصل معك المدير لتأكيد الدفع ثم يُفعّل الاشتراك تلقائياً."
    rows.append([btn("🔙 رجوع", "end")])
    await tg.send_message(chat_id, txt, kb(rows))

async def show_buy(chat_id, u):
    db = st.get_db()
    txt = "🛍️ <b>شراء نقاط</b>\n\nاختر الباقة:"
    rows = []
    for b in db["settings"]["bundles"]:
        txt += f"\n• {b['label']} = {b['price']} ريال"
        rows.append([btn(f"{b['label']} — {b['price']} ريال", f"buy:{b['id']}")])
    txt += "\n\nالدفع عبر محافظ جيب / ONE CASH / كاش. بعد الطلب يتواصل معك المدير."
    rows.append([btn("🔙 رجوع", "end")])
    await tg.send_message(chat_id, txt, kb(rows))

async def create_payment(u, chat_id, kind, item):
    db = st.get_db()
    if kind == "bundle":
        b = next((x for x in db["settings"]["bundles"] if x["id"] == item), None)
        if not b:
            await tg.send_message(chat_id, "الباقة غير متاحة.")
            return
        p = {"id": st.new_id("pay"), "user_id": str(u["id"]), "name": u.get("name",""), "kind": "bundle", "item_id": b["id"], "label": b["label"] + " نقاط", "points": b["points"], "price": b["price"], "status": "pending", "created_at": st.now_iso()}
    else:
        pl = db["settings"]["plans"].get(item)
        if not pl:
            await tg.send_message(chat_id, "الباقة غير متاحة.")
            return
        p = {"id": st.new_id("pay"), "user_id": str(u["id"]), "name": u.get("name",""), "kind": "plan", "item_id": item, "label": pl["name"], "points": pl.get("points",0), "price": pl["price"], "status": "pending", "created_at": st.now_iso()}
    db["payments"].append(p)
    st.save_db()
    await tg.send_message(chat_id, f"✅ تم تسجيل طلب الشراء <code>{p['id']}</code> ({tg.esc(p['label'])} — {p['price']} ريال).\nسيتواصل معك المدير لتأكيد الدفع، وبعدها يُضاف الرصيد/يُفعّل الاشتراك تلقائياً.")
    await notify_admin(f"💳 <b>طلب شراء جديد</b>\nالطلب: <code>{p['id']}</code>\nالمستخدم: {tg.esc(u.get('name',''))} (<code>{u['id']}</code>)\nالمنتج: {tg.esc(p['label'])} — {p['price']} ريال\nالنوع: {'باقة نقاط' if p['kind']=='bundle' else 'اشتراك'}")

async def handle_callback(cq):
    import features as ft
    await ft.handle_callback(cq)

async def handle_update(update):
    try:
        if "message" in update:
            await handle_message(update["message"])
        elif "callback_query" in update:
            await handle_callback(update["callback_query"])
    except Exception:
        log.exception("handle_update error")

async def handle_message(msg):
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    frm = msg.get("from", {})
    if not chat_id or not frm or frm.get("is_bot"):
        return
    uid = frm["id"]
    name = (frm.get("first_name", "") + " " + frm.get("last_name", "")).strip() or frm.get("username", "") or "مستخدم"
    u = st.get_user(uid, name, frm.get("username", ""))
    text = (msg.get("text") or "").strip()
    # deep link /start ref
    if text.startswith("/start"):
        parts = text.split()
        if len(parts) > 1 and parts[1].startswith("ref_"):
            code = parts[1][4:].upper()
            if not u.get("referred_by") and code != u.get("referral_code"):
                db = st.get_db()
                ref_user = next((x for x in db["users"].values() if x.get("referral_code") == code), None)
                if ref_user:
                    u["referred_by"] = str(ref_user["id"])
                    ref_user["points"] = int(ref_user.get("points", 0)) + 10
                    u["points"] = int(u.get("points", 0)) + 10
                    st.save_db()
                    try:
                        await tg.send_message(int(ref_user["id"]), "🎁 انضم صديق بكود الإحالة، حصلت على 10 نقاط إضافية.")
                    except Exception:
                        pass
                    await tg.send_message(chat_id, "🎁 تم استخدام كود الإحالة، حصلت على 10 نقاط إضافية.")
        reset_state(u)
        await send_menu(chat_id, u)
        return
    if text in ("/menu", "/help", "القائمة", "رجوع", "إلغاء", "/cancel"):
        reset_state(u)
        await send_menu(chat_id, u)
        return
    if text in MAIN_BUTTONS:
        reset_state(u)
        await route_main(chat_id, u, MAIN_BUTTONS[text])
        return
    state = u.get("state", "")
    # media states
    if msg.get("photo"):
        if state in ("files_compress", "files_img2pdf", "files_ocr"):
            await process_photo(chat_id, u, msg, state)
            return
        if state == "chat":
            await tg.send_message(chat_id, "اكتب سؤالك نصاً، ولتحليل الصور استخدم قسم الملفات.")
            return
        await tg.send_message(chat_id, "لتحليل الصور اختر الخدمة من «📁 الملفات» أولاً.")
        return
    if msg.get("voice") or msg.get("audio"):
        if state == "transcribe":
            await process_audio(chat_id, u, msg)
            return
        if state == "chat":
            await tg.send_message(chat_id, "المحادثة حالياً نصية. لتفريغ تسجيل صوتي اذهب إلى «🎙️ الصوت» ← تفريغ تسجيل.")
            return
        await tg.send_message(chat_id, "لتفريغ التسجيلات اختر «🎙️ الصوت» ← تفريغ تسجيل أولاً.")
        return
    if msg.get("document"):
        await process_document_state(chat_id, u, msg, state)
        return
    if not text:
        await tg.send_message(chat_id, "أرسل نصاً أو اختر خدمة من القائمة.")
        return
    if not state:
        # free text fallback -> AI chat
        await start_chat(chat_id, u)
        await process_chat(chat_id, u, text)
        return
    # text states
    data = u.setdefault("state_data", {})
    if state == "chat":
        await process_chat(chat_id, u, text)
    elif state == "summarize":
        await process_summarize(chat_id, u, text, data.get("mode", "summarize"))
    elif state == "content":
        await process_content(chat_id, u, text, data.get("kind", "منشور سوشيال ميديا"))
    elif state == "image":
        await process_image(chat_id, u, text, data.get("mode", "image"))
    elif state == "tts":
        await process_tts(chat_id, u, text)
    elif state == "files_qr":
        await process_qr(chat_id, u, text)
    elif state == "files_cv":
        await process_cv_step(chat_id, u, text)
    elif state == "order_service":
        await process_order_step(chat_id, u, text)
    elif state == "provider_apply":
        await process_provider_step(chat_id, u, text)
    elif state.startswith("merchant_edit"):
        await process_merchant_edit(chat_id, u, text)
    elif state in ("appt_title", "appt_when", "appt_remind"):
        await process_appt_step(chat_id, u, text)
    elif state == "support":
        await process_support(chat_id, u, text)
    elif state == "redeem":
        await process_redeem(chat_id, u, text)
    elif state == "ad_request":
        await process_ad_request(chat_id, u, text)
    elif state == "files_merge":
        await tg.send_message(chat_id, "أرسل ملفات PDF ثم اضغط «✅ دمج الآن» في الرسالة السابقة.")
    else:
        reset_state(u)
        await send_menu(chat_id, u)

async def route_main(chat_id, u, key):
    if key == "chat":
        await start_chat(chat_id, u)
    elif key == "sum":
        await tg.send_message(chat_id, "📝 اختر نوع المعالجة ثم أرسل النص:", kb([[btn("📌 تلخيص", "sum:summarize"), btn("🌍 ترجمة", "sum:translate")]]))
    elif key == "content":
        rows = [[btn("📱 منشور سوشيال ميديا", "content:منشور سوشيال ميديا"), btn("📢 إعلان", "content:إعلان")],
                [btn("📧 رسالة تسويقية", "content:رسالة تسويقية"), btn("🛍️ وصف منتج", "content:وصف منتج")],
                [btn("🗓️ خطة محتوى", "content:خطة محتوى")]]
        await tg.send_message(chat_id, "✍️ اختر نوع المحتوى:", kb(rows))
    elif key == "img":
        db = st.get_db()
        txt = f"🎨 اختر نوع التوليد:\nصورة ({price_of('image',db,u)}) • بوستر/شعار ({price_of('poster',db,u)}) • فيديو موشن قصير ({price_of('video',db,u)})"
        await tg.send_message(chat_id, txt, kb([[btn("🖼️ صورة", "img:image"), btn("🎨 بوستر/شعار", "img:poster")], [btn("🎬 فيديو موشن قصير", "img:video")]]))
    elif key == "audio":
        db = st.get_db()
        txt = f"🎙️ اختر الخدمة:\nتفريغ تسجيل صوتي ({price_of('transcribe',db,u)}) • تحويل نص إلى صوت ({price_of('tts',db,u)})"
        await tg.send_message(chat_id, txt, kb([[btn("🎧 تفريغ تسجيل", "aud:tr"), btn("🔊 تحويل نص لصوت", "aud:tts")]]))
    elif key == "files":
        await show_files_menu(chat_id, u)
    elif key == "store":
        await show_store(chat_id, u)
    elif key == "services":
        await show_services(chat_id, u)
    elif key == "merchant":
        await show_merchant(chat_id, u)
    elif key == "appts":
        await show_appts(chat_id, u)
    elif key == "ads":
        await show_ads(chat_id, u)
    elif key == "account":
        await show_account(chat_id, u)
    elif key == "support":
        u["state"] = "support"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, "☎️ اكتب رسالتك أو استفسارك للمدير وسنرد عليك هنا:", kb([[btn("إلغاء", "end")]]))

def hist(u):
    return u.setdefault("chat_history", [])

async def start_chat(chat_id, u):
    u["state"] = "chat"; u["state_data"] = {}; st.save_db()
    left = st.free_chat_left(u)
    await tg.send_message(chat_id, f"🤖 <b>المساعد الذكي</b>\nاكتب سؤالك أو طلبك وسأجيبك.\nمحادثات مجانية متبقية اليوم: {left}، ثم كل رسالة بنقطة واحدة.", kb([[btn("🛑 إنهاء المحادثة", "end")], [btn("🧹 محادثة جديدة", "chat:clear")], [btn("🏠 القائمة الرئيسية", "menu:open")]]))

async def process_chat(chat_id, u, text):
    cost, free = charge(u, "chat")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "chat"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await typing(chat_id)
    system = "أنت مُنجِز، مساعد ذكي عربي عملي. أجب بالعربية الفصحى المبسطة أو بلهجة قريبة من المستخدم، بشكل مختصر ومفيد ومنظم دون حشو. لا تخترع معلومات."
    h = hist(u)[-12:]
    try:
        reply = await ai.chat(text, system=system, history=h)
    except Exception as e:
        log.warning("chat failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر الحصول على رد الآن. لم تُخصم نقاط، حاول مرة أخرى.", kb([[btn("🏠 القائمة الرئيسية", "menu:open")]]))
        return
    hist(u).append({"role": "user", "text": text})
    hist(u).append({"role": "assistant", "text": reply})
    u["chat_history"] = hist(u)[-16:]
    st.save_db()
    note = "مجاناً" if free else f"-{cost} نقطة"
    await safe_send(chat_id, reply + f"\n\n<i>— مُنجِز ({note})</i>", kb([[btn("🏠 القائمة الرئيسية", "menu:open")]]))

async def process_summarize(chat_id, u, text, mode):
    if len(text.strip()) < 10:
        await tg.send_message(chat_id, "أرسل نصاً أطول من 10 أحرف.")
        return
    kind = "translate" if mode == "translate" else "summarize"
    cost, free = charge(u, kind)
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, kind), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await typing(chat_id)
    try:
        out = await ai.summarize(text, kind)
    except Exception as e:
        log.warning("summarize failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذرت المعالجة الآن. لم تُخصم نقاط، حاول مرة أخرى.")
        return
    await safe_send(chat_id, f"{'🌍 ترجمة' if kind=='translate' else '📌 تلخيص'}:\n\n{out}\n\n<i>-{cost} نقطة</i>")

async def process_content(chat_id, u, text, kind):
    cost, free = charge(u, "content")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "content"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await typing(chat_id)
    try:
        out = await ai.content_post(text, kind)
    except Exception as e:
        log.warning("content failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر توليد المحتوى الآن. لم تُخصم نقاط.")
        return
    await safe_send(chat_id, out + f"\n\n<i>-{cost} نقطة</i>")

async def process_image(chat_id, u, prompt, mode):
    kind = "video" if mode == "video" else ("poster" if mode == "poster" else "image")
    cost, free = charge(u, kind)
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, kind), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await tg.send_message(chat_id, "🎨 جاري التوليد... قد يستغرق دقيقة.")
    await typing(chat_id)
    if mode == "poster":
        full = prompt + ". تصميم بوستر إعلاني احترافي عالي الجودة، ألوان متناسقة، مساحة للعنوان، بدون تشويه للنص العربي."
    elif mode == "video":
        full = prompt + ". مشهد سينمائي جميل عالي الجودة، إضاءة احترافية، تكوين مناسب لفيديو قصير."
    else:
        full = prompt + ". صورة عالية الجودة، تفاصيل واضحة، إضاءة جميلة."
    try:
        img, mime, prov = await ai.generate_image(full)
    except Exception as e:
        log.warning("generate_image failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر توليد الصورة حالياً (خدمة الصور غير متاحة). لم تُخصم نقاط، حاول لاحقاً أو تواصل مع الدعم.")
        return
    caption = f"✅ تم التوليد بواسطة {tg.esc(prov)} — خصم {cost} نقطة"
    if mode == "video":
        out_path = cfg.TMP_DIR / f"video_{uuid.uuid4().hex[:8]}.mp4"
        try:
            await asyncio.to_thread(ai.image_to_video, img, out_path, 6)
            await tg.send_video(chat_id, out_path, "munjiz_motion.mp4", caption)
            try: out_path.unlink()
            except Exception: pass
        except Exception as e:
            log.warning("video failed: %s", e)
            # give image as partial result and refund difference? Refund full video and send image free.
            refund(u, cost, free)
            await tg.send_photo(chat_id, img, f"⚠️ تعذر إنشاء الفيديو على الخادم ({tg.esc(str(e)[:80])})، وهذه الصورة الناتجة مجاناً ولم تُخصم نقاط.")
    else:
        await tg.send_photo(chat_id, img, caption)

async def process_audio(chat_id, u, msg):
    voice = msg.get("voice") or msg.get("audio")
    file_id = voice.get("file_id")
    fname = voice.get("file_name", "voice.ogg")
    cost, free = charge(u, "transcribe")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "transcribe"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await tg.send_message(chat_id, "🎧 جاري تفريغ التسجيل...")
    try:
        data = await tg.get_file_bytes(file_id)
        text = await ai.transcribe(data, fname)
    except Exception as e:
        log.warning("transcribe failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر تفريغ التسجيل. لم تُخصم نقاط.")
        return
    if not text:
        refund(u, cost, free)
        await tg.send_message(chat_id, "لم أتمكن من التقاط كلام واضح في التسجيل. لم تُخصم نقاط.")
        return
    await safe_send(chat_id, f"📝 <b>نص التفريغ:</b>\n\n{tg.esc(text)}\n\n<i>-{cost} نقطة</i>")

async def process_tts(chat_id, u, text):
    if len(text.strip()) < 2:
        await tg.send_message(chat_id, "أرسل النص الذي تريد تحويله إلى صوت.")
        return
    if len(text) > 2000:
        text = text[:2000]
    cost, free = charge(u, "tts")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "tts"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    await typing(chat_id)
    try:
        audio, mime = await ai.tts(text)
    except Exception as e:
        log.warning("tts failed: %s", e)
        refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر توليد الصوت حالياً. لم تُخصم نقاط.")
        return
    await tg.send_audio(chat_id, audio, "munjiz_tts.mp3", f"🔊 تم التحويل — خصم {cost} نقطة", "audio/mpeg", "رسالة صوتية من مُنجِز")

from features import *  # noqa
