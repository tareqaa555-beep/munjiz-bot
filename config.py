import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

def _load_env_file(p: Path):
    try:
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            os.environ.setdefault(k, v)
    except FileNotFoundError:
        pass

_load_env_file(BASE_DIR / ".env")

def env(k, default=""):
    return os.environ.get(k, default)

BOT_TOKEN = env("BOT_TOKEN")
GEMINI_API_KEY = env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.1-flash-lite")
GROQ_API_KEY = env("GROQ_API_KEY")
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b")
IMAGE_MODELS = [m.strip() for m in env("IMAGE_MODELS", "gemini-2.5-flash-image,gemini-3.1-flash-lite-image").split(",") if m.strip()]

ADMIN_PASSWORD = env("ADMIN_PASSWORD", "munjiz-admin-2026")
ADMIN_CHAT_ID = env("ADMIN_CHAT_ID", "")
SECRET_KEY = env("SECRET_KEY", "munjiz-secret-change-me-2026")
CRON_KEY = env("CRON_KEY", "munjiz-cron-2026")

DATA_DIR = Path(env("DATA_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = DATA_DIR / "uploads"
TMP_DIR = DATA_DIR / "tmp"
for d in (DATA_DIR, UPLOAD_DIR, TMP_DIR):
    d.mkdir(parents=True, exist_ok=True)

WEBHOOK_BASE = env("WEBHOOK_BASE", "").rstrip("/")
WEBHOOK_SECRET = env("WEBHOOK_SECRET", "mj-hook-2026")
MODE = env("MODE", "webhook" if WEBHOOK_BASE else "polling")
PORT = int(env("PORT", "8000"))
TG_DRY = env("TG_DRY", "0") == "1"

GH_TOKEN = env("GH_TOKEN", "")
DATA_REPO = env("DATA_REPO", "")
GH_BRANCH = env("GH_BRANCH", "main")

DEFAULT_PRICES = {
    "chat": 1, "summarize": 2, "translate": 2, "content": 5,
    "transcribe": 10, "tts": 10, "file": 3, "excel": 5,
    "qr": 1, "cv": 25, "image": 20, "poster": 30, "video": 250,
}
DEFAULT_BUNDLES = [
    {"id": "b100", "points": 100, "price": 800, "label": "100 نقطة"},
    {"id": "b300", "points": 300, "price": 2000, "label": "300 نقطة"},
    {"id": "b700", "points": 700, "price": 4000, "label": "700 نقطة"},
    {"id": "b1500", "points": 1500, "price": 7500, "label": "1500 نقطة"},
]
DEFAULT_PLANS = {
    "plus": {"name": "باقة بلس", "price": 2500, "points": 200, "discount": 20, "days": 30, "desc": "200 نقطة شهرياً + خصم 20% على الصور والملفات"},
    "merchant": {"name": "باقة التاجر", "price": 4000, "points": 100, "discount": 0, "days": 30, "desc": "صفحة نشاط تجاري + طلبات ومواعيد غير محدودة + 100 نقطة"},
}
FREE_CHAT_DAILY = 5
WELCOME_POINTS = int(env("WELCOME_POINTS", "100"))
TRIAL_DAYS = int(env("TRIAL_DAYS", "7"))
TRIAL_POINTS = int(env("TRIAL_POINTS", "30"))
