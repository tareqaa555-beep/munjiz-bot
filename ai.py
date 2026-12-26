import base64, io, json, logging, os, shutil, subprocess, tempfile, urllib.parse, uuid
from pathlib import Path
import httpx
import config as cfg

log = logging.getLogger("munjiz.ai")

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

async def gemini_parts(parts, system=None, model=None, max_tokens=2500, temperature=0.7, modalities=None, timeout=90):
    if not cfg.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY missing")
    model = model or cfg.GEMINI_MODEL
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if modalities:
        body["generationConfig"]["responseModalities"] = modalities
    url = f"{GEMINI_BASE}/{model}:generateContent?key={cfg.GEMINI_API_KEY}"
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(url, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Gemini {r.status_code}: {r.text[:300]}")
        j = r.json()
    cands = j.get("candidates") or []
    if not cands:
        raise RuntimeError("Gemini empty response")
    return cands[0].get("content", {}).get("parts", [])

async def gemini_text(prompt, system=None, image_bytes=None, mime="image/jpeg", model=None, max_tokens=2500, temperature=0.7):
    parts = [{"text": prompt}]
    if image_bytes:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(image_bytes).decode()}})
    out = await gemini_parts(parts, system=system, model=model, max_tokens=max_tokens, temperature=temperature)
    return "".join(p.get("text", "") for p in out if "text" in p).strip()

async def groq_chat(messages, model=None, max_tokens=2500, temperature=0.7, timeout=90):
    if not cfg.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY missing")
    model = model or cfg.GROQ_MODEL
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max(max_tokens, 300)}
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {cfg.GROQ_API_KEY}"}, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Groq {r.status_code}: {r.text[:300]}")
        j = r.json()
    return j["choices"][0]["message"]["content"].strip()

async def chat(prompt, system=None, history=None):
    """General assistant reply. Tries Gemini then Groq."""
    try:
        parts = []
        for m in (history or [])[-12:]:
            if m.get("role") == "user":
                parts.append({"text": m.get("text", "")})
                parts.append({"text": ""}) if False else None
        # Build proper multi-turn contents for Gemini
        contents = []
        for m in (history or [])[-12:]:
            role = "user" if m.get("role") == "user" else "model"
            contents.append({"role": role, "parts": [{"text": m.get("text", "")}]})
        contents.append({"role": "user", "parts": [{"text": prompt}]})
        body = {"contents": contents, "generationConfig": {"temperature": 0.8, "maxOutputTokens": 2500}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if cfg.GEMINI_API_KEY:
            async with httpx.AsyncClient(timeout=90) as c:
                r = await c.post(f"{GEMINI_BASE}/{cfg.GEMINI_MODEL}:generateContent?key={cfg.GEMINI_API_KEY}", json=body)
                if r.status_code == 200:
                    j = r.json()
                    cands = j.get("candidates") or []
                    txt = "".join(p.get("text", "") for p in (cands[0].get("content", {}).get("parts", []) if cands else []))
                    if txt.strip():
                        return txt.strip()
    except Exception as e:
        log.warning("Gemini chat failed: %s", e)
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    for m in (history or [])[-12:]:
        msgs.append({"role": "user" if m.get("role") == "user" else "assistant", "content": m.get("text", "")})
    msgs.append({"role": "user", "content": prompt})
    return await groq_chat(msgs)

async def summarize(text, mode="summarize"):
    if mode == "translate":
        prompt = "ترجم النص التالي ترجمة دقيقة إلى العربية إن كان بلغة أخرى، أو إلى الإنجليزية إن كان عربياً. حافظ على المعنى والأسماء. أعد الترجمة فقط:\n\n" + text
        system = "أنت مترجم محترف. أعد النص المترجم مباشرة دون مقدمات."
    else:
        prompt = "لخص النص التالي تلخيصاً واضحاً ومرتباً بالعربية مع النقاط الرئيسية والأفكار المهمة:\n\n" + text
        system = "أنت مساعد ذكي تلخص النصوص بدقة ووضوح بالعربية."
    try:
        return await gemini_text(prompt, system=system)
    except Exception as e:
        log.warning("summarize gemini failed: %s", e)
        return await groq_chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}])

async def content_post(topic, kind="منشور سوشيال ميديا"):
    system = "أنت كاتب محتوى تسويقي عربي محترف، تكتب بأسلوب جذاب ومناسب للسوق اليمني والخليجي، مع هاشتاقات مناسبة وإيموجي معتدلة."
    prompt = f"اكتب {kind} عن: {topic}\n\nاجعل النص جاهزاً للنشر، واضحاً ومنظماً، واذكر دعوة للتفاعل أو التواصل في النهاية."
    try:
        return await gemini_text(prompt, system=system, max_tokens=1800)
    except Exception as e:
        log.warning("content gemini failed: %s", e)
        return await groq_chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}])

async def ocr_image(image_bytes, mime="image/jpeg"):
    prompt = "استخرج كل النص الظاهر في الصورة بدقة كما هو، مع الحفاظ على ترتيب الأسطر والعناوين. إن كان النص عربياً فاكتبه عربياً. أعد النص فقط."
    return await gemini_text(prompt, image_bytes=image_bytes, mime=mime, max_tokens=3000)

async def transcribe(audio_bytes, filename="audio.ogg"):
    if not cfg.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY missing")
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {cfg.GROQ_API_KEY}"},
            files={"file": (filename, audio_bytes, "application/octet-stream")},
            data={"model": "whisper-large-v3-turbo", "language": "ar", "response_format": "json"},
        )
        if r.status_code != 200:
            raise RuntimeError(f"Whisper {r.status_code}: {r.text[:200]}")
        return r.json().get("text", "").strip()

async def tts(text, voice="ar-SA-HamedNeural"):
    out = cfg.TMP_DIR / f"tts_{uuid.uuid4().hex[:8]}.mp3"
    try:
        import edge_tts
        comm = edge_tts.Communicate(text[:3000], voice)
        await comm.save(str(out))
        if out.exists() and out.stat().st_size > 500:
            return out.read_bytes(), "audio/mpeg"
    except Exception as e:
        log.warning("edge-tts failed: %s", e)
    # Fallback: Google translate TTS chunks
    chunks = []
    txt = text[:1500]
    for i in range(0, len(txt), 180):
        part = txt[i:i+180]
        url = "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=ar&q=" + urllib.parse.quote(part)
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(url, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                raise RuntimeError("تعذر توليد الصوت حالياً")
            chunks.append(r.content)
    return b"".join(chunks), "audio/mpeg"

async def gemini_image(prompt, model):
    parts = await gemini_parts([{"text": prompt}], model=model, max_tokens=1024, temperature=1.0, modalities=["IMAGE"], timeout=120)
    for p in parts:
        inline = p.get("inlineData") or p.get("inline_data")
        if inline and inline.get("data"):
            mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
            return base64.b64decode(inline["data"]), mime, f"gemini:{model}"
    raise RuntimeError("no image in gemini response")

async def pollinations_image(prompt, width=1024, height=1024, seed=None):
    q = urllib.parse.quote(prompt[:1500])
    urls = [
        f"https://image.pollinations.ai/prompt/{q}?width={width}&height={height}&nologo=true&model=flux",
        f"https://pollinations.ai/p/{q}?width={width}&height={height}&nologo=true&model=flux",
    ]
    last = ""
    for url in urls:
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
                r = await c.get(url, headers={"User-Agent": "Mozilla/5.0"})
                ct = r.headers.get("content-type", "")
                if r.status_code == 200 and ct.startswith("image/"):
                    return r.content, ct.split(";")[0], "pollinations"
                last = f"{r.status_code} {r.text[:120]}"
        except Exception as e:
            last = str(e)
    raise RuntimeError("تعذر توليد الصورة: " + last)

async def generate_image(prompt):
    errors = []
    for m in cfg.IMAGE_MODELS:
        try:
            img, mime, prov = await gemini_image(prompt, m)
            if img and len(img) > 1000:
                return img, mime, prov
        except Exception as e:
            errors.append(f"{m}: {str(e)[:120]}")
    try:
        img, mime, prov = await pollinations_image(prompt)
        if img and len(img) > 1000:
            return img, mime, prov
    except Exception as e:
        errors.append(str(e)[:160])
    raise RuntimeError("؛ ".join(errors)[:500])

def _ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None

def image_to_video(image_bytes, out_path, seconds=6):
    from PIL import Image
    exe = _ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg غير متوفر على الخادم")
    inp = cfg.TMP_DIR / f"vidimg_{uuid.uuid4().hex[:8]}.png"
    im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    im.thumbnail((1280, 1280))
    # pad to 1280x720 canvas
    canvas = Image.new("RGB", (1280, 720), (10, 15, 30))
    canvas.paste(im, ((1280 - im.width)//2, (720 - im.height)//2))
    canvas.save(inp)
    frames = int(seconds * 25)
    vf = f"zoompan=z='min(zoom+0.0012,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25"
    cmd = [exe, "-y", "-loop", "1", "-i", str(inp), "-vf", vf, "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, timeout=180)
    if r.returncode != 0 or not Path(out_path).exists():
        raise RuntimeError("فشل إنشاء الفيديو: " + r.stderr.decode("utf-8", "ignore")[-200:])
    try:
        inp.unlink()
    except Exception:
        pass
    return out_path
