import json, logging
from pathlib import Path
import httpx
import config as cfg

log = logging.getLogger("munjiz.tg")
API = f"https://api.telegram.org/bot{cfg.BOT_TOKEN}"

def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

async def api(method, data=None, files=None, timeout=60):
    data = data or {}
    if cfg.TG_DRY or not cfg.BOT_TOKEN:
        print("TG_DRY", method, str(data)[:300], "files" if files else "")
        if method in ("sendMessage", "sendPhoto", "sendDocument", "sendAudio", "sendVideo", "editMessageText"):
            return {"ok": True, "result": {"message_id": 1, "chat": {"id": data.get("chat_id", 0)}}}
        if method == "getMe":
            return {"ok": True, "result": {"id": 1, "username": "munjiz_test_bot"}}
        return {"ok": True, "result": {}}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            if files:
                r = await c.post(f"{API}/{method}", data=data, files=files)
            else:
                r = await c.post(f"{API}/{method}", json=data)
            j = r.json()
            if not j.get("ok"):
                log.warning("TG %s failed: %s", method, str(j)[:400])
            return j
    except Exception as e:
        log.exception("TG %s error", method)
        return {"ok": False, "description": str(e)}

async def send_message(chat_id, text, reply_markup=None, parse_mode="HTML", preview=False):
    data = {"chat_id": chat_id, "text": text[:4096], "parse_mode": parse_mode, "disable_web_page_preview": not preview}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False) if not isinstance(reply_markup, str) else reply_markup
    return await api("sendMessage", data)

async def send_long(chat_id, text, reply_markup=None):
    if len(text) <= 4000:
        return await send_message(chat_id, text, reply_markup)
    parts = []
    while text:
        cut = text.rfind("\n", 0, 3900)
        if cut < 1000:
            cut = 3900
        parts.append(text[:cut])
        text = text[cut:]
    res = None
    for i, p in enumerate(parts):
        res = await send_message(chat_id, p, reply_markup if i == len(parts) - 1 else None)
    return res

async def edit_message(chat_id, message_id, text, reply_markup=None):
    data = {"chat_id": chat_id, "message_id": message_id, "text": text[:4096], "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False) if not isinstance(reply_markup, str) else reply_markup
    return await api("editMessageText", data)

async def answer_cb(cb_id, text="", alert=False):
    return await api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:200], "show_alert": alert})

async def send_photo(chat_id, photo, caption="", reply_markup=None):
    data = {"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False) if not isinstance(reply_markup, str) else reply_markup
    if isinstance(photo, (bytes, bytearray)):
        return await api("sendPhoto", data, files={"photo": ("image.png", bytes(photo), "image/png")})
    if isinstance(photo, str) and photo.startswith("http"):
        data["photo"] = photo
        return await api("sendPhoto", data)
    with open(photo, "rb") as f:
        return await api("sendPhoto", data, files={"photo": (Path(photo).name, f.read(), "image/png")})

async def send_document(chat_id, doc, filename="file.bin", caption="", reply_markup=None, mime="application/octet-stream"):
    data = {"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False) if not isinstance(reply_markup, str) else reply_markup
    if isinstance(doc, (bytes, bytearray)):
        return await api("sendDocument", data, files={"document": (filename, bytes(doc), mime)}, timeout=120)
    if isinstance(doc, str) and doc.startswith("http"):
        data["document"] = doc
        return await api("sendDocument", data)
    if isinstance(doc, str) and not Path(doc).exists():
        data["document"] = doc
        return await api("sendDocument", data)
    with open(doc, "rb") as f:
        return await api("sendDocument", data, files={"document": (filename, f.read(), mime)}, timeout=120)

async def send_audio(chat_id, audio, filename="audio.mp3", caption="", mime="audio/mpeg", title=None):
    data = {"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
    if title:
        data["title"] = title
    if isinstance(audio, (bytes, bytearray)):
        return await api("sendAudio", data, files={"audio": (filename, bytes(audio), mime)}, timeout=120)
    with open(audio, "rb") as f:
        return await api("sendAudio", data, files={"audio": (filename, f.read(), mime)}, timeout=120)

async def send_video(chat_id, video, filename="video.mp4", caption="", mime="video/mp4"):
    data = {"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
    if isinstance(video, (bytes, bytearray)):
        return await api("sendVideo", data, files={"video": (filename, bytes(video), mime)}, timeout=180)
    with open(video, "rb") as f:
        return await api("sendVideo", data, files={"video": (Path(video).name, f.read(), mime)}, timeout=180)

async def get_file_bytes(file_id, max_mb=20):
    j = await api("getFile", {"file_id": file_id})
    if not j.get("ok"):
        raise RuntimeError("تعذر تنزيل الملف من تلغرام")
    fp = j["result"].get("file_path")
    if not fp:
        raise RuntimeError("الملف غير متاح")
    url = f"https://api.telegram.org/file/bot{cfg.BOT_TOKEN}/{fp}"
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.get(url)
        if r.status_code != 200:
            raise RuntimeError("تعذر تنزيل الملف")
        return r.content

async def set_webhook(url, secret=""):
    data = {"url": url, "allowed_updates": ["message", "callback_query"]}
    if secret:
        data["secret_token"] = secret
    return await api("setWebhook", data)

async def delete_webhook():
    return await api("deleteWebhook")

async def get_me():
    return await api("getMe")
