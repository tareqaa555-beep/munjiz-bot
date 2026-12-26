import io, os, sys, json, tempfile, base64
os.environ.setdefault("TG_DRY", "1")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="munjiz-test-"))
os.environ.setdefault("ADMIN_PASSWORD", "testpass")
os.environ.setdefault("SECRET_KEY", "testsecret")
os.environ.setdefault("CRON_KEY", "testcron")
os.environ.setdefault("MODE", "polling")
os.environ.setdefault("BOT_TOKEN", "")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
import config as cfg
import storage as st
import files as fl
import app as appmod

client = TestClient(appmod.app)
UID = 555001

def msg(text):
    return {"update_id": 1, "message": {"chat": {"id": UID}, "from": {"id": UID, "first_name": "تجربة", "last_name": "اختبار"}, "text": text}}

def cb(data):
    return {"update_id": 2, "callback_query": {"id": "cb1", "from": {"id": UID, "first_name": "تجربة"}, "message": {"chat": {"id": UID}}, "data": data}}

def send(upd):
    r = client.post("/telegram/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": cfg.WEBHOOK_SECRET})
    assert r.status_code == 200 and r.json().get("ok"), r.text

def test_files():
    from PIL import Image
    im = Image.new("RGB", (400, 300), (20, 40, 80))
    buf = io.BytesIO(); im.save(buf, format="PNG"); png = buf.getvalue()
    assert len(fl.compress_image(png)) > 100
    pdf = fl.image_to_pdf(png)
    assert pdf[:4] == b"%PDF"
    merged = fl.merge_pdfs([pdf, pdf])
    assert len(merged) > len(pdf)
    assert fl.qr_png("https://example.com")[:4] == b"\x89PNG"
    docx = fl.make_cv_docx({"name": "أحمد", "title": "محاسب", "phone": "777", "skills": "Excel"})
    assert "أحمد" in fl.docx_extract_text(docx)
    d2 = fl.make_docx("عنوان", "سطر أول\nسطر ثان")
    assert "سطر أول" in fl.docx_extract_text(d2)
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.append(["الاسم", "المبلغ"]); ws.append(["أ", 100]); ws.append(["ب", 250])
    b = io.BytesIO(); wb.save(b)
    rep = fl.xlsx_analyze(b.getvalue())
    assert "مجموع" in rep and "350" in rep

def test_app_flow():
    with client:
        r = client.get("/health"); assert r.status_code == 200 and r.json()["ok"]
        r = client.post("/admin/login", json={"password": "wrong"}); assert r.status_code == 401
        r = client.post("/admin/login", json={"password": "testpass"}); assert r.status_code == 200
        assert client.get("/admin").status_code == 200
        ov = client.get("/api/admin/overview"); assert ov.status_code == 200 and ov.json()["ok"]
        # new user start
        send(msg("/start"))
        db = st.get_db()
        assert str(UID) in db["users"]
        u = db["users"][str(UID)]
        assert u["points"] == 100
        assert u.get("trial_points") == 30 and st.trial_active(u)
        # code generation + redeem
        r = client.post("/api/admin/codes", json={"count": 1, "points": 50, "prefix": "TST"})
        assert r.status_code == 200, r.text
        code = r.json()["codes"][0]["code"]
        send(cb("acc:code"))
        send(msg(code))
        db = st.get_db(); u = db["users"][str(UID)]
        assert u["points"] == 150, u["points"]
        # order flow
        send(cb("ord:new")); send(msg("تصميم شعار")); send(msg("شعار لمقهى ألوان ذهبية")); send(msg("777000111"))
        db = st.get_db(); assert len(db["orders"]) == 1
        # appointment flow
        send(cb("appt:new")); send(msg("اجتماع عميل")); send(msg("2030-01-01 18:00")); send(cb("appt:rem:30"))
        db = st.get_db(); assert len(db["appointments"]) == 1
        # qr flow (uses trial points first)
        u = st.get_db()["users"][str(UID)]
        pts_before, trial_before = u["points"], u["trial_points"]
        send(cb("file:qr")); send(msg("https://example.com"))
        db = st.get_db(); u2 = db["users"][str(UID)]
        assert u2["trial_points"] == trial_before - 1 and u2["points"] == pts_before
        # store add + buy
        png = fl.qr_png("test-store")
        r = client.post("/api/admin/store", json={"title": "ملف تجربة", "desc": "وصف", "price_points": 5, "filename": "qr.png", "data_base64": base64.b64encode(png).decode()})
        assert r.status_code == 200, r.text
        sid = r.json()["item"]["id"]
        pts_before = db["users"][str(UID)]["points"] if False else st.get_db()["users"][str(UID)]["points"]
        send(cb("store:buy:" + sid))
        assert st.get_db()["users"][str(UID)]["points"] == pts_before - 5
        # payment request + admin paid
        send(cb("buy:b100"))
        db = st.get_db(); pay = db["payments"][-1]
        pts_before = db["users"][str(UID)]["points"]
        r = client.post("/api/admin/payments/%s" % pay["id"], json={"status": "paid"})
        assert r.status_code == 200, r.text
        assert st.get_db()["users"][str(UID)]["points"] == pts_before + 100
        # settings save
        r = client.post("/api/admin/settings", json={"prices": {"image": 21}, "free_chat_daily": 5})
        assert r.status_code == 200
        assert st.get_db()["settings"]["prices"]["image"] == 21
        # payment cancellation no points
        send(cb("buy:b300")); pay = st.get_db()["payments"][-1]
        r = client.post("/api/admin/payments/%s" % pay["id"], json={"status": "cancelled"})
        assert r.status_code == 200 and st.get_db()["payments"][-1]["status"] == "cancelled"
        # provider flow
        send(cb("prov:add")); [send(msg(x)) for x in ["مقهى النور", "مطعم", "قهوة مختصة", "777", "صنعاء"]]
        db = st.get_db(); assert db["providers"][-1]["active"] is False
        # cron endpoint
        assert client.get("/cron?key=testcron").status_code == 200
        assert client.get("/cron?key=bad").status_code == 403
        # admin broadcast (dry)
        r = client.post("/api/admin/broadcast", json={"text": "مرحباً"})
        assert r.status_code == 200

if __name__ == "__main__":
    test_files()
    test_app_flow()
    print("ALL TESTS PASSED")
