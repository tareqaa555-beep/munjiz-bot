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
        # unknown command -> still chat welcome (chat-only bot)
        send(msg("/anything"))
        assert st.get_db()["users"][str(UID)]["state"] == "chat"
        # code generation still works via admin
        r = client.post("/api/admin/codes", json={"count": 1, "points": 50, "prefix": "TST"})
        assert r.status_code == 200, r.text
        code = r.json()["codes"][0]["code"]
        assert code.startswith("TST")
        # settings save incl training & prompt
        r = client.post("/api/admin/settings", json={"prices": {"image": 21}, "free_chat_daily": 5, "ai_prompt": "برومبت تجربة", "ai_training": "الرد دائماً بكلمة تم"})
        assert r.status_code == 200, r.text
        s = st.get_db()["settings"]
        assert s["prices"]["image"] == 21
        assert s["ai_training"] == "الرد دائماً بكلمة تم"
        assert client.get("/api/admin/settings").json()["settings"]["ai_prompt"] == "برومبت تجربة"
        import handlers as h
        sp = h.build_system_prompt()
        assert "برومبت تجربة" in sp and "الرد دائماً بكلمة تم" in sp
        assert "saveTraining" in client.get("/admin").text
        # chat message handled gracefully (no AI key in CI -> friendly error, no points lost)
        pts = st.get_db()["users"][str(UID)]["points"]
        send(msg("مرحبا"))
        u = st.get_db()["users"][str(UID)]
        assert u["points"] == pts, u["points"]
        assert u["state"] == "chat"
        # phone-less/other message types don't crash
        send({"update_id": 3, "message": {"chat": {"id": UID}, "from": {"id": UID, "first_name": "تجربة"}, "sticker": {"file_id": "x"}}})
        db = st.get_db(); assert str(UID) in db["users"]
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
