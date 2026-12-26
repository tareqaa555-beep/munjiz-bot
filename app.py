import asyncio, contextlib, logging, os
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
import config as cfg
import storage as st
import tg
import handlers as h
import features as ft
import admin as adm

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("munjiz.app")

async def background_loop():
    while True:
        try:
            ft.reminder_tick()
            await asyncio.to_thread(st.sync_loop_step)
        except Exception as e:
            log.warning("background loop: %s", e)
        await asyncio.sleep(15)

async def poll_loop():
    offset = 0
    while True:
        try:
            j = await tg.api("getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]}, timeout=40)
            if j.get("ok"):
                for upd in j.get("result", []):
                    offset = max(offset, int(upd.get("update_id", 0)) + 1)
                    await h.handle_update(upd)
            else:
                await asyncio.sleep(3)
        except Exception as e:
            log.warning("poll loop: %s", e)
            await asyncio.sleep(3)

@contextlib.asynccontextmanager
async def lifespan(app):
    st.pull_db()
    log.info("DB loaded: users=%d", len(st.get_db().get("users", {})))
    tasks = [asyncio.create_task(background_loop())]
    if cfg.BOT_TOKEN:
        try:
            me = await tg.get_me()
            log.info("Bot: %s", (me.get("result") or {}).get("username"))
        except Exception as e:
            log.warning("getMe: %s", e)
        if cfg.MODE == "webhook" and cfg.WEBHOOK_BASE:
            url = f"{cfg.WEBHOOK_BASE}/telegram/webhook"
            res = await tg.set_webhook(url, cfg.WEBHOOK_SECRET)
            log.info("setWebhook %s -> %s", url, str(res)[:200])
        else:
            try:
                await tg.delete_webhook()
            except Exception:
                pass
            tasks.append(asyncio.create_task(poll_loop()))
            log.info("Polling mode started")
    else:
        log.warning("BOT_TOKEN missing: bot endpoints idle")
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        try:
            st.push_db(force=True)
        except Exception as e:
            log.warning("final push: %s", e)

app = FastAPI(title="Munjiz Bot", version="1.0.0", lifespan=lifespan)
app.include_router(adm.router)

@app.get("/")
async def root():
    return JSONResponse({"service": "munjiz", "ok": True, "bot_configured": bool(cfg.BOT_TOKEN), "mode": cfg.MODE})

@app.get("/health")
async def health():
    db = st.get_db()
    return {"ok": True, "users": len(db.get("users", {})), "time": st.now_iso()}

@app.get("/admin")
async def admin_redirect():
    return RedirectResponse("/admin/")

@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if cfg.WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if got != cfg.WEBHOOK_SECRET:
            raise HTTPException(status_code=403, detail="forbidden")
    try:
        update = await request.json()
    except Exception:
        return {"ok": False}
    try:
        await h.handle_update(update)
    except Exception as e:
        log.exception("webhook handle: %s", e)
    return {"ok": True}

@app.post("/webhook/{secret}")
async def telegram_webhook_alt(secret: str, request: Request):
    if secret != cfg.WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="forbidden")
    try:
        update = await request.json()
    except Exception:
        return {"ok": False}
    await h.handle_update(update)
    return {"ok": True}

@app.get("/cron")
async def cron(key: str = ""):
    if key != cfg.CRON_KEY:
        raise HTTPException(status_code=403, detail="forbidden")
    before = sum(1 for a in st.get_db().get("appointments", []) if a.get("reminded"))
    ft.reminder_tick()
    after = sum(1 for a in st.get_db().get("appointments", []) if a.get("reminded"))
    await asyncio.to_thread(st.push_db)
    return {"ok": True, "reminded": after - before}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=cfg.PORT, reload=False)
