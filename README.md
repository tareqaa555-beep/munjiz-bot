# مُنجِز — بوت الخدمات الذكي

بوت تلغرام عربي شامل + لوحة تحكم ويب (FastAPI).

## التشغيل المحلي
1. انسخ .env.example إلى .env واملأ القيم.
2. pip install -r requirements.txt
3. python app.py  (وضع polling إن لم يوجد WEBHOOK_BASE، أو webhook إن وُجد)

## متغيرات البيئة
- BOT_TOKEN: توكن البوت من @BotFather
- GEMINI_API_KEY, GEMINI_MODEL (افتراضي gemini-3.1-flash-lite)
- GROQ_API_KEY, GROQ_MODEL (افتراضي openai/gpt-oss-120b)
- IMAGE_MODELS: قائمة نماذج صور Gemini مفصولة بفاصلة
- ADMIN_PASSWORD: كلمة مرور لوحة /admin
- ADMIN_CHAT_ID: معرف تلغرام المدير للإشعارات (اختياري)
- SECRET_KEY: توقيع جلسة المدير
- CRON_KEY: مفتاح /cron?key=
- WEBHOOK_BASE: رابط الخدمة العام (مثل https://munjiz-bot.onrender.com)
- WEBHOOK_SECRET: سر webhook
- GH_TOKEN + DATA_REPO=owner/repo (خاص): لمزامنة قاعدة البيانات والملفات
- DATA_DIR: مجلد البيانات (افتراضي ./data)

## النشر
- Render: استخدم Dockerfile أو render.yaml (خدمة web مجانية).
- بعد النشر افتح /admin بكلمة المرور، وتأكد من ضبط WEBHOOK_BASE ثم أعد التشغيل.
- ping دوري لـ /cron?key=CRON_KEY كل دقيقة لضمان التذكيرات على الخطة المجانية.
