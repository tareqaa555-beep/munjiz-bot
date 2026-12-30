import base64, json, os, threading, time, uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
import httpx
import config as cfg

_lock = threading.RLock()
_db = None
_dirty = False
_last_push = 0.0
_gh_sha = None

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def new_id(prefix=""):
    return prefix + uuid.uuid4().hex[:8]

def default_db():
    return {
        "users": {},
        "codes": [],
        "orders": [],
        "appointments": [],
        "store": [],
        "providers": [],
        "ads": [],
        "tickets": [],
        "payments": [],
        "audit": [],
        "settings": {
            "prices": dict(cfg.DEFAULT_PRICES),
            "bundles": [dict(b) for b in cfg.DEFAULT_BUNDLES],
            "plans": json.loads(json.dumps(cfg.DEFAULT_PLANS)),
            "free_chat_daily": cfg.FREE_CHAT_DAILY,
            "store_title": "متجر مُنجِز",
            "admin_note": "",
            "ai_prompt": "",
            "ai_training": "",
        },
    }

def _merge_defaults(db):
    d = default_db()
    for k, v in d.items():
        if k not in db:
            db[k] = v
    if "settings" not in db:
        db["settings"] = d["settings"]
    for k, v in d["settings"].items():
        db["settings"].setdefault(k, v)
    return db

def _gh_headers():
    return {"Authorization": f"Bearer {cfg.GH_TOKEN}", "User-Agent": "ship-munjiz", "Accept": "application/vnd.github+json"}

def _gh_repo_ok():
    return bool(cfg.GH_TOKEN and cfg.DATA_REPO and "/" in cfg.DATA_REPO)

def pull_db():
    global _db, _gh_sha
    p = cfg.DATA_DIR / "db.json"
    if p.exists():
        try:
            with _lock:
                _db = _merge_defaults(json.loads(p.read_text(encoding="utf-8")))
            return _db
        except Exception:
            pass
    data = None
    if _gh_repo_ok():
        try:
            r = httpx.get(f"https://api.github.com/repos/{cfg.DATA_REPO}/contents/db.json", params={"ref": cfg.GH_BRANCH}, headers=_gh_headers(), timeout=20)
            if r.status_code == 200:
                j = r.json()
                _gh_sha = j.get("sha")
                data = json.loads(base64.b64decode(j["content"]).decode("utf-8"))
            elif r.status_code != 404:
                print("GH pull db failed", r.status_code, r.text[:200])
        except Exception as e:
            print("GH pull error", e)
    with _lock:
        _db = _merge_defaults(data or default_db())
    save_db()
    return _db

def get_db():
    global _db
    if _db is None:
        return pull_db()
    return _db

def save_db():
    global _dirty
    db = get_db()
    with _lock:
        tmp = cfg.DATA_DIR / "db.json.tmp"
        tmp.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, cfg.DATA_DIR / "db.json")
        _dirty = True

def push_db(force=False):
    global _dirty, _gh_sha, _last_push
    if not _gh_repo_ok():
        _dirty = False
        return True
    if not _dirty and not force:
        return True
    with _lock:
        content = json.dumps(get_db(), ensure_ascii=False, indent=1)
        _dirty = False
    try:
        client = httpx.Client(timeout=30, headers=_gh_headers())
        url = f"https://api.github.com/repos/{cfg.DATA_REPO}/contents/db.json"
        if not _gh_sha:
            r = client.get(url, params={"ref": cfg.GH_BRANCH})
            if r.status_code == 200:
                _gh_sha = r.json().get("sha")
        payload = {"message": "update db", "content": base64.b64encode(content.encode("utf-8")).decode(), "branch": cfg.GH_BRANCH}
        if _gh_sha:
            payload["sha"] = _gh_sha
        r = client.put(url, json=payload)
        if r.status_code in (200, 201):
            _gh_sha = r.json().get("content", {}).get("sha", _gh_sha)
            _last_push = time.time()
            return True
        print("GH push db failed", r.status_code, r.text[:200])
    except Exception as e:
        print("GH push error", e)
    with _lock:
        _dirty = True
    return False

def sync_loop_step():
    if _dirty and time.time() - _last_push > 4:
        push_db()

def gh_get_file(remote_path):
    if not _gh_repo_ok():
        return None
    try:
        r = httpx.get(f"https://api.github.com/repos/{cfg.DATA_REPO}/contents/{remote_path}", params={"ref": cfg.GH_BRANCH}, headers=_gh_headers(), timeout=30)
        if r.status_code == 200:
            return base64.b64decode(r.json()["content"])
    except Exception as e:
        print("gh_get_file", e)
    return None

def gh_put_file(remote_path, data: bytes, message="upload file"):
    if not _gh_repo_ok():
        return False
    try:
        client = httpx.Client(timeout=60, headers=_gh_headers())
        url = f"https://api.github.com/repos/{cfg.DATA_REPO}/contents/{remote_path}"
        sha = None
        r = client.get(url, params={"ref": cfg.GH_BRANCH})
        if r.status_code == 200:
            sha = r.json().get("sha")
        payload = {"message": message, "content": base64.b64encode(data).decode(), "branch": cfg.GH_BRANCH}
        if sha:
            payload["sha"] = sha
        r = client.put(url, json=payload)
        return r.status_code in (200, 201)
    except Exception as e:
        print("gh_put_file", e)
        return False

def save_upload(filename, data: bytes):
    safe = Path(filename).name.replace(" ", "_")
    name = f"{uuid.uuid4().hex[:8]}_{safe}"
    (cfg.UPLOAD_DIR / name).write_bytes(data)
    if len(data) <= 900_000:
        gh_put_file(f"uploads/{name}", data)
    return f"uploads/{name}", name

def load_upload(remote_path):
    name = Path(remote_path).name
    local = cfg.UPLOAD_DIR / name
    if local.exists():
        return local.read_bytes()
    data = gh_get_file(remote_path)
    if data is not None:
        local.write_bytes(data)
    return data

def get_user(uid, name="", username=""):
    db = get_db()
    uid = str(uid)
    u = db["users"].get(uid)
    if not u:
        ref = uuid.uuid4().hex[:6].upper()
        u = {
            "id": uid, "name": name or "مستخدم", "username": username or "", "points": cfg.WELCOME_POINTS,
            "created_at": now_iso(), "last_seen": now_iso(),
            "free_chat_date": "", "free_chat_used": 0,
            "plan": "", "plan_expiry": "", "state": "", "state_data": {},
            "chat_history": [], "referral_code": ref, "referred_by": "",
            "merchant": None, "welcome_bonus": cfg.WELCOME_POINTS, "kb_inline": True,
            "trial_points": cfg.TRIAL_POINTS, "trial_until": (datetime.now(timezone.utc) + timedelta(days=cfg.TRIAL_DAYS)).isoformat(),
        }
        db["users"][uid] = u
        save_db()
    else:
        u["last_seen"] = now_iso()
        if name:
            u["name"] = name
        if username is not None and username != "":
            u["username"] = username
        migrated = False
        if "trial_until" not in u:
            u["trial_points"] = cfg.TRIAL_POINTS
            u["trial_until"] = (datetime.now(timezone.utc) + timedelta(days=cfg.TRIAL_DAYS)).isoformat()
            migrated = True
        wb_old = int(u.get("welcome_bonus", 20) or 0)
        if wb_old < cfg.WELCOME_POINTS:
            u["points"] = int(u.get("points", 0)) + (cfg.WELCOME_POINTS - wb_old)
            u["welcome_bonus"] = cfg.WELCOME_POINTS
            migrated = True
        if migrated:
            save_db()
    return u

def free_chat_left(u, db=None):
    db = db or get_db()
    if u.get("free_chat_date") != today():
        u["free_chat_date"] = today()
        u["free_chat_used"] = 0
    return max(0, int(db["settings"].get("free_chat_daily", 5)) - int(u.get("free_chat_used", 0)))

def trial_active(u):
    exp = u.get("trial_until") or ""
    if not exp:
        return False
    try:
        return datetime.fromisoformat(exp) > datetime.now(timezone.utc)
    except Exception:
        return False

def trial_left(u):
    if not trial_active(u):
        return 0
    return max(0, int(u.get("trial_points", 0)))

def trial_days_left(u):
    exp = u.get("trial_until") or ""
    try:
        d = datetime.fromisoformat(exp) - datetime.now(timezone.utc)
        return max(0, (d.total_seconds() + 86399) // 86400)
    except Exception:
        return 0

def plan_active(u):
    if not u.get("plan"):
        return False
    exp = u.get("plan_expiry") or ""
    if not exp:
        return False
    try:
        return datetime.fromisoformat(exp) > datetime.now(timezone.utc)
    except Exception:
        return False

def user_discount(u, db=None):
    if plan_active(u) and u.get("plan") == "plus":
        return int((db or get_db())["settings"].get("plans", {}).get("plus", {}).get("discount", 20))
    return 0
