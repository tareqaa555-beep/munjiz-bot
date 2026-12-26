from handlers import *

async def process_photo(chat_id, u, msg, state):
    photos = msg.get("photo") or []
    file_id = photos[-1]["file_id"]
    try:
        data = await tg.get_file_bytes(file_id)
    except Exception as e:
        log.warning("photo download: %s", e)
        await tg.send_message(chat_id, "⚠️ تعذر تنزيل الصورة.")
        return
    await process_image_bytes(chat_id, u, data, "image/jpeg", state, "image.jpg")

async def process_image_bytes(chat_id, u, data, mime, state, fname):
    if state == "files_compress":
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
            return
        try:
            out = await asyncio.to_thread(fl.compress_image, data)
        except Exception as e:
            log.warning("compress: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر ضغط الصورة. لم تُخصم نقاط."); return
        msg_txt = f"🗜️ تم الضغط: {len(data)//1024}KB ← {len(out)//1024}KB — خصم {cost} نقطة"
        await tg.send_document(chat_id, out, "compressed.jpg", msg_txt, mime="image/jpeg")
    elif state == "files_img2pdf":
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
            return
        try:
            out = await asyncio.to_thread(fl.image_to_pdf, data)
        except Exception as e:
            log.warning("img2pdf: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر تحويل الصورة إلى PDF. لم تُخصم نقاط."); return
        await tg.send_document(chat_id, out, "image.pdf", f"🖼️ تم التحويل إلى PDF — خصم {cost} نقطة", mime="application/pdf")
    elif state == "files_ocr":
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
            return
        await typing(chat_id)
        try:
            text = await ai.ocr_image(data, mime)
        except Exception as e:
            log.warning("ocr: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر قراءة الصورة. لم تُخصم نقاط."); return
        if not text:
            text = "لم يظهر نص واضح في الصورة."
        await safe_send(chat_id, f"🔎 <b>النص المستخرج:</b>\n\n{tg.esc(text)}\n\n<i>-{cost} نقطة</i>")
    reset_state(u)

async def process_document_state(chat_id, u, msg, state):
    doc = msg["document"]
    file_id = doc.get("file_id"); fname = doc.get("file_name", "file"); mime = doc.get("mime_type", "")
    data_dict = u.setdefault("state_data", {})
    if state == "summarize":
        if not (fname.lower().endswith((".pdf", ".docx", ".txt", ".md")) or mime.startswith("text/")):
            await tg.send_message(chat_id, "أرسل PDF أو Word أو نصاً.")
            return
        await typing(chat_id)
        try:
            raw = await tg.get_file_bytes(file_id)
            if fname.lower().endswith(".pdf"):
                text = await asyncio.to_thread(fl.pdf_extract_text, raw)
            elif fname.lower().endswith(".docx"):
                text = await asyncio.to_thread(fl.docx_extract_text, raw)
            else:
                text = raw.decode("utf-8", "ignore")
        except Exception as e:
            log.warning("summ doc: %s", e)
            await tg.send_message(chat_id, "⚠️ تعذر قراءة الملف.")
            return
        if not text.strip():
            await tg.send_message(chat_id, "الملف لا يحتوي نصاً قابلاً للاستخراج. جرّب خدمة OCR للصور.")
            return
        await process_summarize(chat_id, u, text, data_dict.get("mode", "summarize"))
        reset_state(u)
        return
    if state == "transcribe" and (mime.startswith("audio/") or fname.lower().endswith((".mp3", ".ogg", ".m4a", ".wav", ".opus"))):
        cost, free = charge(u, "transcribe")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "transcribe"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
        await tg.send_message(chat_id, "🎧 جاري تفريغ التسجيل...")
        try:
            raw = await tg.get_file_bytes(file_id)
            text = await ai.transcribe(raw, fname)
        except Exception as e:
            log.warning("transcribe doc: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر تفريغ التسجيل. لم تُخصم نقاط."); return
        if not text:
            refund(u, cost, free); await tg.send_message(chat_id, "لم يظهر كلام واضح. لم تُخصم نقاط."); return
        await safe_send(chat_id, f"📝 <b>نص التفريغ:</b>\n\n{tg.esc(text)}\n\n<i>-{cost} نقطة</i>")
        reset_state(u)
        return
    if state == "files_merge":
        if not fname.lower().endswith(".pdf") and mime != "application/pdf":
            await tg.send_message(chat_id, "أرسل ملفات PDF فقط.")
            return
        data_dict.setdefault("files", []).append({"file_id": file_id, "name": fname})
        st.save_db()
        n = len(data_dict["files"])
        await tg.send_message(chat_id, f"📎 تمت إضافة «{tg.esc(fname)}» ({n}). أرسل المزيد أو اضغط دمج الآن.", kb([[btn("✅ دمج الآن", "merge:done"), btn("❌ إلغاء", "end")]]))
        return
    if state == "files_ocr" and (mime.startswith("image/") or fname.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
        try:
            raw = await tg.get_file_bytes(file_id)
        except Exception as e:
            await tg.send_message(chat_id, "⚠️ تعذر تنزيل الملف."); return
        await process_image_bytes(chat_id, u, raw, mime or "image/jpeg", state, fname)
        return
    if state == "files_img2pdf" and (mime.startswith("image/") or fname.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
        try:
            raw = await tg.get_file_bytes(file_id)
        except Exception as e:
            await tg.send_message(chat_id, "⚠️ تعذر تنزيل الملف."); return
        await process_image_bytes(chat_id, u, raw, mime or "image/jpeg", state, fname)
        return
    if state == "files_compress" and (mime.startswith("image/") or fname.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
        try:
            raw = await tg.get_file_bytes(file_id)
        except Exception as e:
            await tg.send_message(chat_id, "⚠️ تعذر تنزيل الملف."); return
        await process_image_bytes(chat_id, u, raw, mime or "image/jpeg", state, fname)
        return
    if state == "files_pdftext":
        if not (fname.lower().endswith(".pdf") or mime == "application/pdf"):
            await tg.send_message(chat_id, "أرسل ملف PDF.")
            return
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
        await typing(chat_id)
        try:
            raw = await tg.get_file_bytes(file_id)
            text = await asyncio.to_thread(fl.pdf_extract_text, raw)
        except Exception as e:
            log.warning("pdf text: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر استخراج النص. لم تُخصم نقاط."); return
        if not text:
            refund(u, cost, free)
            await tg.send_message(chat_id, "الملف يبدو صوراً ممسوحة بلا نص قابل للاستخراج. استخدم «OCR قراءة صورة» للصفحات."); return
        try:
            docx = await asyncio.to_thread(fl.make_docx, "النص المستخرج", text)
            await tg.send_document(chat_id, docx, "extracted.docx", f"📄 تم استخراج النص ({len(text)} حرف) — Word — خصم {cost} نقطة", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        except Exception as e:
            log.warning("make docx: %s", e)
            await safe_send(chat_id, f"📄 <b>النص المستخرج:</b>\n\n{tg.esc(text[:3800])}\n\n<i>-{cost} نقطة</i>")
        reset_state(u)
        return
    if state == "files_docx":
        if not fname.lower().endswith(".docx"):
            await tg.send_message(chat_id, "أرسل ملف Word بصيغة docx.")
            return
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
        try:
            raw = await tg.get_file_bytes(file_id)
            text = await asyncio.to_thread(fl.docx_extract_text, raw)
        except Exception as e:
            log.warning("docx text: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر قراءة الملف. لم تُخصم نقاط."); return
        if not text:
            refund(u, cost, free); await tg.send_message(chat_id, "الملف فارغ. لم تُخصم نقاط."); return
        await safe_send(chat_id, f"📝 <b>نص الملف:</b>\n\n{tg.esc(text[:3800])}\n\n<i>-{cost} نقطة</i>")
        reset_state(u)
        return
    if state == "files_excel":
        if not fname.lower().endswith((".xlsx", ".xlsm")):
            await tg.send_message(chat_id, "أرسل ملف Excel بصيغة xlsx (إن كان xls قديماً حوّله إلى xlsx).")
            return
        cost, free = charge(u, "excel")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "excel"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
        await typing(chat_id)
        try:
            raw = await tg.get_file_bytes(file_id)
            report = await asyncio.to_thread(fl.xlsx_analyze, raw)
        except Exception as e:
            log.warning("excel: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر تحليل الملف. لم تُخصم نقاط."); return
        await safe_send(chat_id, report + f"\n\n<i>-{cost} نقطة</i>")
        reset_state(u)
        return
    await tg.send_message(chat_id, "أرسل الملف المطلوب للخدمة الحالية أو ابدأ من القائمة.")

async def process_qr(chat_id, u, text):
    if not text.strip():
        await tg.send_message(chat_id, "أرسل رابطاً أو نصاً.")
        return
    cost, free = charge(u, "qr")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "qr"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
    try:
        png = await asyncio.to_thread(fl.qr_png, text)
    except Exception as e:
        log.warning("qr: %s", e); refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر إنشاء الرمز."); return
    await tg.send_document(chat_id, png, "qr.png", f"🔳 رمز QR جاهز — خصم {cost} نقطة", mime="image/png")
    reset_state(u)

CV_FIELDS = [
    ("name", "الاسم الكامل (إلزامي)"),
    ("title", "المسمى الوظيفي (مثال: محاسب / مصمم جرافيك)"),
    ("phone", "رقم الهاتف"),
    ("email", "البريد الإلكتروني (اكتب - للتخطي)"),
    ("city", "المدينة"),
    ("summary", "الملخص المهني (نبذة قصيرة)"),
    ("experience", "الخبرات العملية (كل خبرة في سطر)"),
    ("education", "التعليم والمؤهلات"),
    ("skills", "المهارات (مفصولة بفاصلة)"),
    ("languages", "اللغات (اكتب - للتخطي)"),
]

async def ask_cv_field(chat_id, u):
    data = u.setdefault("state_data", {})
    idx = int(data.get("cv_idx", 0))
    if idx >= len(CV_FIELDS):
        await finish_cv(chat_id, u); return
    key, label = CV_FIELDS[idx]
    await tg.send_message(chat_id, f"🧾 <b>السيرة الذاتية ({idx+1}/{len(CV_FIELDS)})</b>\n{label}:", kb([[btn("إلغاء", "end")]]))

async def process_cv_step(chat_id, u, text):
    data = u.setdefault("state_data", {})
    idx = int(data.get("cv_idx", 0))
    if idx >= len(CV_FIELDS):
        await finish_cv(chat_id, u); return
    key, label = CV_FIELDS[idx]
    if text.strip() == "-":
        text = ""
    if key == "name" and not text.strip():
        await tg.send_message(chat_id, "الاسم مطلوب، أرسله من فضلك.")
        return
    data.setdefault("cv", {})[key] = text.strip()
    data["cv_idx"] = idx + 1
    st.save_db()
    await ask_cv_field(chat_id, u)

async def finish_cv(chat_id, u):
    data = u.get("state_data", {})
    cv = data.get("cv", {})
    cost, free = charge(u, "cv")
    if cost is None:
        await tg.send_message(chat_id, insufficient_text(u, "cv"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    try:
        docx = await asyncio.to_thread(fl.make_cv_docx, cv)
    except Exception as e:
        log.warning("cv docx: %s", e); refund(u, cost, free)
        await tg.send_message(chat_id, "⚠️ تعذر إنشاء السيرة الذاتية. لم تُخصم نقاط."); return
    await tg.send_document(chat_id, docx, "CV.docx", f"🧾 سيرتك الذاتية جاهزة بصيغة Word — خصم {cost} نقطة", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    reset_state(u)

ORDER_FIELDS = [("service", "ما الخدمة أو المنتج المطلوب؟"), ("details", "اشرح التفاصيل المطلوبة (المدينة، الوقت، المواصفات...)"), ("phone", "رقم هاتفك للتواصل")]

async def process_order_step(chat_id, u, text):
    data = u.setdefault("state_data", {})
    idx = int(data.get("order_idx", 0))
    if idx >= len(ORDER_FIELDS):
        await finish_order(chat_id, u); return
    key, label = ORDER_FIELDS[idx]
    data.setdefault("order", {})[key] = text.strip()
    data["order_idx"] = idx + 1
    st.save_db()
    if idx + 1 < len(ORDER_FIELDS):
        await tg.send_message(chat_id, f"💼 ({idx+2}/{len(ORDER_FIELDS)}) {ORDER_FIELDS[idx+1][1]}", kb([[btn("إلغاء", "end")]]))
    else:
        await finish_order(chat_id, u)

async def finish_order(chat_id, u):
    data = u.get("state_data", {})
    o = data.get("order", {})
    db = st.get_db()
    order = {"id": st.new_id("ord"), "user_id": str(u["id"]), "name": u.get("name", ""), "service": o.get("service", ""), "details": o.get("details", ""), "phone": o.get("phone", ""), "status": "new", "provider_id": None, "created_at": st.now_iso()}
    db["orders"].append(order)
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, f"✅ تم إرسال طلبك <code>{order['id']}</code> وسيتواصل معك الفريق قريباً.")
    await notify_admin(f"🛒 <b>طلب خدمة جديد</b>\nالطلب: <code>{order['id']}</code>\nالمستخدم: {tg.esc(u.get('name',''))} (<code>{u['id']}</code>)\nالخدمة: {tg.esc(order['service'])}\nالتفاصيل: {tg.esc(order['details'])}\nالهاتف: {tg.esc(order['phone'])}")

PROV_FIELDS = [("name", "اسم النشاط التجاري"), ("category", "التصنيف (مطعم، متجر، صيانة، تصميم...)"), ("desc", "وصف مختصر لخدماتك"), ("phone", "رقم التواصل"), ("city", "المدينة")]

async def process_provider_step(chat_id, u, text):
    data = u.setdefault("state_data", {})
    idx = int(data.get("prov_idx", 0))
    if idx >= len(PROV_FIELDS):
        await finish_provider(chat_id, u); return
    key, label = PROV_FIELDS[idx]
    data.setdefault("provider", {})[key] = text.strip()
    data["prov_idx"] = idx + 1
    st.save_db()
    if idx + 1 < len(PROV_FIELDS):
        await tg.send_message(chat_id, f"🏪 ({idx+2}/{len(PROV_FIELDS)}) {PROV_FIELDS[idx+1][1]}", kb([[btn("إلغاء", "end")]]))
    else:
        await finish_provider(chat_id, u)

async def finish_provider(chat_id, u):
    data = u.get("state_data", {})
    p = data.get("provider", {})
    db = st.get_db()
    item = {"id": st.new_id("prov"), "owner_id": str(u["id"]), "name": p.get("name", ""), "category": p.get("category", ""), "desc": p.get("desc", ""), "phone": p.get("phone", ""), "city": p.get("city", ""), "active": False, "created_at": st.now_iso()}
    db["providers"].append(item)
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, "✅ تم إرسال نشاطك للمراجعة، وسيظهر في مزودي الخدمات بعد الموافقة.")
    await notify_admin(f"🏪 <b>طلب إضافة نشاط تجاري</b>\nالاسم: {tg.esc(item['name'])}\nالتصنيف: {tg.esc(item['category'])}\nالهاتف: {tg.esc(item['phone'])}\nالمدينة: {tg.esc(item['city'])}\nالوصف: {tg.esc(item['desc'])}\nالمالك: <code>{u['id']}</code>")

MERCHANT_FIELDS = {"name": "اسم النشاط", "category": "التصنيف", "desc": "وصف النشاط", "phone": "رقم التواصل", "city": "المدينة"}

async def process_merchant_edit(chat_id, u, text):
    data = u.get("state_data", {})
    field = data.get("field", "name")
    if not u.get("merchant"):
        u["merchant"] = {}
    u["merchant"][field] = text.strip()
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, "✅ تم تحديث بيانات الصفحة.")
    await show_merchant(chat_id, u)

async def process_appt_step(chat_id, u, text):
    state = u.get("state", "")
    data = u.setdefault("state_data", {})
    if state == "appt_title":
        data["title"] = text.strip()[:100]
        u["state"] = "appt_when"; st.save_db()
        await tg.send_message(chat_id, "📅 أرسل تاريخ ووقت الموعد بهذا الشكل:\n<code>2026-12-27 18:00</code>\nأو <code>27/12/2026 18:00</code>", kb([[btn("إلغاء", "end")]]))
        return
    if state == "appt_when":
        dt = parse_dt(text)
        if not dt:
            await tg.send_message(chat_id, "لم أفهم التاريخ. أرسله بهذا الشكل: <code>2026-12-27 18:00</code>")
            return
        if dt <= now():
            await tg.send_message(chat_id, "الوقت في الماضي. أرسل موعداً قادماً.")
            return
        data["when"] = dt.isoformat()
        u["state"] = "appt_remind"; st.save_db()
        await tg.send_message(chat_id, f"⏰ الموعد: {fmt_time(data['when'])}\nمتى تريد التذكير؟", kb([[btn("عند الموعد", "appt:rem:0"), btn("قبل 10 دقائق", "appt:rem:10")], [btn("قبل 30 دقيقة", "appt:rem:30"), btn("قبل ساعة", "appt:rem:60")]]))

def parse_dt(text):
    s = text.translate(AR_DIGITS).strip().replace("،", " ").replace("الساعة", " ")
    s = re.sub(r"\s+", " ", s)
    fmts = ["%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M", "%Y-%m-%d %H", "%Y/%m/%d %H"]
    for fmt in fmts:
        try:
            d = datetime.strptime(s, fmt).replace(tzinfo=ADEN)
            return d.astimezone(timezone.utc)
        except ValueError:
            continue
    for fmt in ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y"]:
        try:
            d = datetime.strptime(s, fmt).replace(hour=9, minute=0, tzinfo=ADEN)
            return d.astimezone(timezone.utc)
        except ValueError:
            continue
    return None

async def finish_appt(chat_id, u, remind_min):
    data = u.get("state_data", {})
    title = data.get("title", "موعد")
    when = data.get("when")
    if not when:
        reset_state(u); await tg.send_message(chat_id, "انتهت صلاحية إضافة الموعد، أعد المحاولة."); return
    dt = datetime.fromisoformat(when)
    remind_at = dt - timedelta(minutes=int(remind_min))
    if remind_at <= now():
        remind_at = now() + timedelta(seconds=5)
    db = st.get_db()
    a = {"id": st.new_id("apt"), "user_id": str(u["id"]), "provider_id": None, "title": title, "when": when, "remind_at": remind_at.isoformat(), "remind_min": int(remind_min), "reminded": False, "done": False, "created_at": st.now_iso()}
    db["appointments"].append(a)
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, f"✅ تم حفظ الموعد: <b>{tg.esc(title)}</b>\nالوقت: {fmt_time(when)}\nالتذكير: {'عند الموعد' if int(remind_min)==0 else 'قبل '+str(remind_min)+' دقيقة'}")

async def process_support(chat_id, u, text):
    db = st.get_db()
    t = {"id": st.new_id("tkt"), "user_id": str(u["id"]), "name": u.get("name", ""), "text": text.strip(), "status": "open", "created_at": st.now_iso()}
    db["tickets"].append(t)
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, f"✅ تم إرسال رسالتك للإدارة برقم <code>{t['id']}</code>، وسنرد عليك هنا.")
    await notify_admin(f"☎️ <b>رسالة دعم جديدة</b> <code>{t['id']}</code>\nمن: {tg.esc(u.get('name',''))} (<code>{u['id']}</code>)\n{tg.esc(t['text'])}")

async def process_redeem(chat_id, u, text):
    code = text.strip().upper().replace(" ", "")
    db = st.get_db()
    c = next((x for x in db["codes"] if str(x.get("code", "")).upper() == code), None)
    if not c:
        await tg.send_message(chat_id, "❌ الكود غير صحيح. تأكد منه وحاول مرة أخرى.", kb([[btn("إلغاء", "end")]]))
        return
    if c.get("used_by"):
        await tg.send_message(chat_id, "⚠️ هذا الكود مستخدم من قبل.", kb([[btn("إلغاء", "end")]]))
        return
    c["used_by"] = str(u["id"]); c["used_at"] = st.now_iso(); c["used_name"] = u.get("name", "")
    pts = int(c.get("points", 0))
    u["points"] = int(u.get("points", 0)) + pts
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, f"🎉 تم شحن <b>{pts}</b> نقطة إلى رصيدك. رصيدك الآن: {u['points']} نقطة.")
    await notify_admin(f"🎟️ استُخدم كود الشحن <code>{code}</code> ({pts} نقطة) من {tg.esc(u.get('name',''))} (<code>{u['id']}</code>)")

async def process_ad_request(chat_id, u, text):
    db = st.get_db()
    t = {"id": st.new_id("ad"), "user_id": str(u["id"]), "name": u.get("name", ""), "text": text.strip(), "status": "open", "kind": "ad_request", "created_at": st.now_iso()}
    db["tickets"].append(t)
    st.save_db()
    reset_state(u)
    await tg.send_message(chat_id, f"✅ تم إرسال طلب الإعلان <code>{t['id']}</code> للإدارة، وسنتواصل معك.")
    await notify_admin(f"📢 <b>طلب إعلان جديد</b> <code>{t['id']}</code>\nمن: {tg.esc(u.get('name',''))} (<code>{u['id']}</code>)\n{tg.esc(t['text'])}")

async def handle_callback(cq):
    cb_id = cq.get("id")
    frm = cq.get("from", {})
    msg = cq.get("message", {})
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id or not frm:
        return
    uid = frm["id"]
    name = (frm.get("first_name", "") + " " + frm.get("last_name", "")).strip() or frm.get("username", "") or "مستخدم"
    u = st.get_user(uid, name, frm.get("username", ""))
    data = cq.get("data", "")
    await tg.answer_cb(cb_id)
    if data == "noop":
        return
    if data == "end":
        reset_state(u)
        await send_menu(chat_id, u)
        return
    if data == "menu:open":
        await send_menu(chat_id, u)
        return
    if data.startswith("menu:"):
        reset_state(u)
        await route_main(chat_id, u, data.split(":", 1)[1])
        return
    if data == "chat:clear":
        u["chat_history"] = []; st.save_db()
        await tg.send_message(chat_id, "🧹 تم مسح المحادثة. اكتب سؤالك الجديد.")
        return
    if data.startswith("sum:"):
        mode = data.split(":", 1)[1]
        db = st.get_db(); kind = "translate" if mode == "translate" else "summarize"
        u["state"] = "summarize"; u["state_data"] = {"mode": mode}; st.save_db()
        await tg.send_message(chat_id, f"📝 أرسل النص المطلوب {'ترجمته' if mode=='translate' else 'تلخيصه'} (أو ملف PDF/Word).\nالتكلفة: {price_of(kind, db, u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data.startswith("content:"):
        kind = data.split(":", 1)[1]
        u["state"] = "content"; u["state_data"] = {"kind": kind}; st.save_db()
        await tg.send_message(chat_id, f"✍️ أرسل الموضوع أو الفكرة لكتابة «{tg.esc(kind)}».\nالتكلفة: {price_of('content', st.get_db(), u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data.startswith("img:"):
        mode = data.split(":", 1)[1]
        kind = "video" if mode == "video" else ("poster" if mode == "poster" else "image")
        u["state"] = "image"; u["state_data"] = {"mode": mode}; st.save_db()
        if mode == "poster":
            prompt = "🎨 صف البوستر/الشعار المطلوب: اسم النشاط، الفكرة، الألوان، وأي نص تريده."
        elif mode == "video":
            prompt = "🎬 صف المشهد المطلوب للفيديو الموشن القصير (6 ثوانٍ): الفكرة والأجواء."
        else:
            prompt = "🖼️ صف الصورة المطلوبة بالتفصيل: الموضوع، الأسلوب، الألوان."
        db = st.get_db()
        await tg.send_message(chat_id, f"{prompt}\nالتكلفة: {price_of(kind, db, u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data == "aud:tr":
        u["state"] = "transcribe"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, f"🎧 أرسل تسجيلاً صوتياً (رسالة صوتية أو ملف صوتي) وسأفرغه إلى نص.\nالتكلفة: {price_of('transcribe', st.get_db(), u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data == "aud:tts":
        u["state"] = "tts"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, f"🔊 أرسل النص المطلوب تحويله إلى صوت.\nالتكلفة: {price_of('tts', st.get_db(), u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data.startswith("file:"):
        what = data.split(":", 1)[1]
        prompts = {
            "compress": ("files_compress", "🗜️ أرسل الصورة المطلوب ضغطها."),
            "img2pdf": ("files_img2pdf", "🖼️ أرسل الصورة المطلوب تحويلها إلى PDF."),
            "merge": ("files_merge", "📎 أرسل ملفات PDF المطلوب دمجها (ملفاً بعد ملف) ثم اضغط «✅ دمج الآن»."),
            "pdftext": ("files_pdftext", "📄 أرسل ملف PDF لاستخراج نصه."),
            "ocr": ("files_ocr", "🔎 أرسل صورة لقراءة النص الظاهر فيها."),
            "docx": ("files_docx", "📝 أرسل ملف Word (docx) لقراءة نصه."),
            "qr": ("files_qr", "🔳 أرسل الرابط أو النص المطلوب تحويله إلى رمز QR."),
            "excel": ("files_excel", "📑 أرسل ملف Excel (xlsx) لتحليله وتلخيص بياناته."),
            "cv": ("files_cv", "🧾 سننشئ لك سيرة ذاتية بصيغة Word. أجب عن الخطوات."),
        }
        if what not in prompts:
            return
        state, prompt = prompts[what]
        u["state"] = state; u["state_data"] = {}
        if what == "merge":
            u["state_data"] = {"files": []}
        if what == "cv":
            u["state_data"] = {"cv_idx": 0, "cv": {}}
        st.save_db()
        if what == "cv":
            await ask_cv_field(chat_id, u)
        else:
            db = st.get_db()
            kind = "excel" if what == "excel" else ("qr" if what == "qr" else ("cv" if what == "cv" else "file"))
            await tg.send_message(chat_id, f"{prompt}\nالتكلفة: {price_of(kind, db, u)} نقطة.", kb([[btn("إلغاء", "end")]]))
        return
    if data == "merge:done":
        files_list = (u.get("state_data") or {}).get("files", [])
        if len(files_list) < 2:
            await tg.send_message(chat_id, "أرسل ملفين PDF على الأقل ثم اضغط دمج الآن.")
            return
        cost, free = charge(u, "file")
        if cost is None:
            await tg.send_message(chat_id, insufficient_text(u, "file"), kb([[btn("🛍️ شراء نقاط", "acc:buy")]])); return
        await tg.send_message(chat_id, "📎 جاري دمج الملفات...")
        try:
            datas = []
            for f in files_list:
                datas.append(await tg.get_file_bytes(f["file_id"]))
            out = await asyncio.to_thread(fl.merge_pdfs, datas)
        except Exception as e:
            log.warning("merge: %s", e); refund(u, cost, free)
            await tg.send_message(chat_id, "⚠️ تعذر دمج الملفات. لم تُخصم نقاط."); return
        reset_state(u)
        await tg.send_document(chat_id, out, "merged.pdf", f"✅ تم دمج {len(files_list)} ملفات PDF — خصم {cost} نقطة", mime="application/pdf")
        return
    if data == "ord:new":
        u["state"] = "order_service"; u["state_data"] = {"order_idx": 0, "order": {}}; st.save_db()
        await tg.send_message(chat_id, f"💼 (1/{len(ORDER_FIELDS)}) {ORDER_FIELDS[0][1]}", kb([[btn("إلغاء", "end")]]))
        return
    if data == "ord:list":
        await show_orders(chat_id, u); return
    if data.startswith("prov:list") or data.startswith("prov:page:"):
        page = int(data.split(":")[-1]) if data.startswith("prov:page:") else 0
        await show_providers(chat_id, u, page); return
    if data == "prov:add":
        u["state"] = "provider_apply"; u["state_data"] = {"prov_idx": 0, "provider": {}}; st.save_db()
        await tg.send_message(chat_id, f"🏪 (1/{len(PROV_FIELDS)}) {PROV_FIELDS[0][1]}", kb([[btn("إلغاء", "end")]]))
        return
    if data == "mer:edit":
        rows = [[btn(label, f"mer:set:{key}")] for key, label in MERCHANT_FIELDS.items()]
        await tg.send_message(chat_id, "✏️ اختر البيان الذي تريد تعديله:", kb(rows)); return
    if data.startswith("mer:set:"):
        field = data.split(":", 2)[2]
        label = MERCHANT_FIELDS.get(field)
        if not label:
            return
        u["state"] = "merchant_edit"; u["state_data"] = {"field": field}; st.save_db()
        await tg.send_message(chat_id, f"أرسل القيمة الجديدة لـ «{label}»:", kb([[btn("إلغاء", "end")]])); return
    if data == "mer:orders":
        await show_merchant_orders(chat_id, u); return
    if data == "appt:new":
        u["state"] = "appt_title"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, "📅 ما عنوان الموعد؟ (مثال: اجتماع مع العميل)", kb([[btn("إلغاء", "end")]])); return
    if data == "appt:list":
        await show_appts(chat_id, u); return
    if data.startswith("appt:del:"):
        aid = data.split(":", 2)[2]
        db = st.get_db()
        for a in db["appointments"]:
            if a["id"] == aid and str(a.get("user_id")) == str(u["id"]):
                a["done"] = True; a["cancelled"] = True
        st.save_db()
        await show_appts(chat_id, u); return
    if data.startswith("appt:rem:"):
        try: mins = int(data.split(":", 2)[2])
        except Exception: mins = 30
        await finish_appt(chat_id, u, mins); return
    if data == "ad:req":
        u["state"] = "ad_request"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, "📢 اكتب تفاصيل الإعلان المطلوب (النص، المدة، الرابط إن وجد):", kb([[btn("إلغاء", "end")]])); return
    if data == "acc:menu":
        await show_account(chat_id, u); return
    if data == "acc:buy":
        await show_buy(chat_id, u); return
    if data == "acc:plans":
        await show_plans(chat_id, u); return
    if data == "acc:code":
        u["state"] = "redeem"; u["state_data"] = {}; st.save_db()
        await tg.send_message(chat_id, "🎟️ أرسل كود الشحن:", kb([[btn("إلغاء", "end")]])); return
    if data == "acc:ref":
        uname = await bot_username()
        txt = f"🎁 <b>دعوة صديق</b>\n\nشارك كودك <code>{u.get('referral_code','')}</code> أو رابطك:\nhttps://t.me/{uname}?start=ref_{u.get('referral_code','')}\n\nعند انضمام صديق عبر رابطك تحصل أنت وهو على 10 نقاط إضافية."
        await tg.send_message(chat_id, txt); return
    if data == "acc:payments":
        await show_payments(chat_id, u); return
    if data.startswith("buy:"):
        await create_payment(u, chat_id, "bundle", data.split(":", 1)[1]); return
    if data.startswith("plan:"):
        await create_payment(u, chat_id, "plan", data.split(":", 1)[1]); return
    if data.startswith("store:page:"):
        await show_store(chat_id, u, int(data.split(":")[-1])); return
    if data.startswith("store:buy:"):
        await buy_store_file(chat_id, u, data.split(":", 2)[2]); return

def reminder_tick():
    db = st.get_db()
    changed = False
    current = now()
    for a in db.get("appointments", []):
        if a.get("done") or a.get("reminded"):
            continue
        try:
            ra = datetime.fromisoformat(a.get("remind_at") or a.get("when"))
            if ra.tzinfo is None:
                ra = ra.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if ra <= current:
            changed = True
            a["reminded"] = True
            try:
                asyncio.create_task(tg.send_message(int(a["user_id"]), f"⏰ <b>تذكير بموعدك</b>\n{tg.esc(a.get('title','موعد'))}\nالوقت: {fmt_time(a.get('when',''))}"))
            except Exception as e:
                log.warning("reminder send: %s", e)
    if changed:
        st.save_db()

def activate_plan(user, plan_id, db=None):
    db = db or st.get_db()
    p = db["settings"]["plans"].get(plan_id)
    if not p:
        return False
    base = now()
    if st.plan_active(user) and user.get("plan") == plan_id and user.get("plan_expiry"):
        try:
            ex = datetime.fromisoformat(user["plan_expiry"])
            if ex > base: base = ex
        except Exception:
            pass
    user["plan"] = plan_id
    user["plan_expiry"] = (base + timedelta(days=int(p.get("days", 30)))).isoformat()
    user["points"] = int(user.get("points", 0)) + int(p.get("points", 0))
    if plan_id == "merchant" and not user.get("merchant"):
        user["merchant"] = {"name": user.get("name", ""), "category": "", "desc": "", "phone": "", "city": ""}
    return True

async def on_payment_paid(payment, db=None):
    db = db or st.get_db()
    u = db["users"].get(str(payment.get("user_id")))
    if not u:
        return
    if payment.get("kind") == "bundle":
        u["points"] = int(u.get("points", 0)) + int(payment.get("points", 0))
    else:
        activate_plan(u, payment.get("item_id"), db)
    payment["status"] = "paid"; payment["paid_at"] = st.now_iso()
    st.save_db()
    try:
        await tg.send_message(int(u["id"]), f"✅ تم تأكيد دفعتك <code>{payment['id']}</code> ({tg.esc(payment.get('label',''))}).\nتم تحديث حسابك: رصيدك {u.get('points',0)} نقطة.")
    except Exception:
        pass


async def show_store(chat_id, u, page=0):
    db = st.get_db()
    items = list(db.get("store", []))
    title = db["settings"].get("store_title", "متجر مُنجِز")
    if not items:
        await tg.send_message(chat_id, f"🛒 <b>{tg.esc(title)}</b>\n\nلا توجد ملفات معروضة حالياً. تابعنا قريباً.")
        return
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    chunk = items[page*5:(page+1)*5]
    txt = f"🛒 <b>{tg.esc(title)}</b>\n\n"
    rows = []
    for it in chunk:
        txt += f"🔹 <b>{tg.esc(it.get('title',''))}</b> — {it.get('price_points',0)} نقطة\n{tg.esc(it.get('desc',''))}\n\n"
        rows.append([btn(f"⬇️ شراء: {it.get('title','')[:30]} ({it.get('price_points',0)} نقطة)", f"store:buy:{it['id']}")])
    nav = []
    if page > 0:
        nav.append(btn("◀️ السابق", f"store:page:{page-1}"))
    if (page+1)*5 < len(items):
        nav.append(btn("التالي ▶️", f"store:page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔙 رجوع", "end")])
    await tg.send_message(chat_id, txt, kb(rows))

async def buy_store_file(chat_id, u, item_id):
    db = st.get_db()
    it = next((x for x in db.get("store", []) if x["id"] == item_id), None)
    if not it:
        await tg.send_message(chat_id, "الملف غير متوفر.")
        return
    cost = int(it.get("price_points", 0))
    if int(u.get("points", 0)) < cost:
        await tg.send_message(chat_id, f"⚠️ تحتاج {cost} نقطة لشراء هذا الملف، ورصيدك {u.get('points',0)} نقطة.", kb([[btn("🛍️ شراء نقاط", "acc:buy")]]))
        return
    u["points"] = int(u.get("points", 0)) - cost
    it["downloads"] = int(it.get("downloads", 0)) + 1
    st.save_db()
    caption = f"✅ {tg.esc(it.get('title',''))} — خصم {cost} نقطة"
    try:
        if it.get("file_id"):
            await tg.send_document(chat_id, it["file_id"], it.get("filename", "file.bin"), caption)
        elif it.get("url"):
            await tg.send_document(chat_id, it["url"], it.get("filename", "file.bin"), caption)
        elif it.get("upload_path"):
            data = await asyncio.to_thread(st.load_upload, it["upload_path"])
            if not data:
                raise RuntimeError("الملف غير موجود على التخزين")
            await tg.send_document(chat_id, data, it.get("filename", "file.bin"), caption)
        else:
            raise RuntimeError("لا يوجد ملف مرتبط")
    except Exception as e:
        log.warning("store send: %s", e)
        u["points"] = int(u.get("points", 0)) + cost
        it["downloads"] = max(0, int(it.get("downloads", 1)) - 1)
        st.save_db()
        await tg.send_message(chat_id, "⚠️ تعذر إرسال الملف الآن. لم تُخصم نقاط.")
