"""الذكاء: تصحيح التسميع الصوتي، معنى الكلمة، جلب التفسير الميسر."""
import base64
import json
import logging
import re

import httpx

import config as cfg
import db

log = logging.getLogger("rafiq.ai")

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def available():
    return bool(cfg.GEMINI_API_KEY)


def _extract_text(j):
    try:
        parts = j["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except Exception:
        return ""


async def generate(prompt, system=None, audio=None, mime="audio/ogg", json_mode=False,
                   temperature=0.4, timeout=90):
    if not available():
        return None
    parts = []
    if audio:
        parts.append({"inlineData": {"mimeType": mime or "audio/ogg",
                                     "data": base64.b64encode(audio).decode()}})
    parts.append({"text": prompt})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temperature}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    models = []
    for m in (cfg.GEMINI_MODEL, "gemini-2.5-flash"):
        if m and m not in models:
            models.append(m)
    for model in models:
        for attempt in range(1):
            try:
                async with httpx.AsyncClient(timeout=timeout) as c:
                    r = await c.post(API_URL.format(model=model),
                                     headers={"Content-Type": "application/json",
                                              "x-goog-api-key": cfg.GEMINI_API_KEY},
                                     json=body)
                if r.status_code == 200:
                    return _extract_text(r.json()) or None
                log.warning("gemini %s %s: %s", model, r.status_code, r.text[:300])
                if r.status_code in (400, 404):
                    break
            except Exception as e:
                log.warning("gemini %s call failed: %s", model, str(e)[:120])
        if models[-1] != model:
            continue
    return None


def _parse_json(txt):
    if not txt:
        return None
    t = txt.strip()
    t = re.sub(r"^```(json)?", "", t).strip().strip("```").strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    m = re.search(r"[\{\[].*[\}\]]", t, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


async def _post(body, timeout=90):
    if not available():
        return None
    models = []
    for m in (cfg.GEMINI_MODEL, "gemini-2.5-flash"):
        if m and m not in models:
            models.append(m)
    for model in models:
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.post(API_URL.format(model=model),
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": cfg.GEMINI_API_KEY},
                                 json=body)
            if r.status_code == 200:
                return _extract_text(r.json()) or None
            log.warning("gemini %s %s: %s", model, r.status_code, r.text[:300])
            if r.status_code in (400, 404):
                continue
        except Exception as e:
            log.warning("gemini %s call failed: %s", model, str(e)[:120])
    return None


async def chat(messages, system=None, audio=None, mime="audio/ogg", timeout=90):
    """محادثة: messages قائمة {role: user|assistant, text}. audio اختياري لرسالة صوتية."""
    if not available():
        return None
    contents = []
    for m in messages:
        role = "model" if m.get("role") == "assistant" else "user"
        t = (m.get("text") or "").strip()
        if not t:
            continue
        contents.append({"role": role, "parts": [{"text": t}]})
    if audio:
        contents.append({"role": "user", "parts": [
            {"inlineData": {"mimeType": mime or "audio/ogg",
                            "data": base64.b64encode(audio).decode()}},
            {"text": "استمع إلى رسالة المستخدم الصوتية هذه وأجب عليها مباشرةً."}]})
    if not contents:
        return None
    body = {"contents": contents,
            "generationConfig": {"temperature": 0.6, "maxOutputTokens": 1200}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return await _post(body, timeout=timeout)


MEM_SYSTEM = (
    "أنت تستخرج حقائق ثابتة عن المستخدم من محادثته مع «رفيق القرآن» لتتذكرها في المرات القادمة.\n"
    "قواعد صارمة:\n"
    "- احفظ فقط ما صرّح به المستخدم عن نفسه: حفظه، سور يحبها، قارئه المفضل، وقته المناسب، "
    "مرحلته الدراسية، من يراجع معه، هدفه، صعوبته في الحفظ، تفضيلات أسلوب المتابعة.\n"
    "- لا تحفظ الأسئلة العابرة ولا المعلومات العامة عن القرآن، ولا تخمّن.\n"
    "- لا تحفظ معلومات حساسة (ذنوب، أمراض، أموال، أرقام هواتف).\n"
    "- إن جاءت معلومة جديدة تخالف القديمة فاحفظ الجديدة بنفس المفتاح.\n"
    "- إن وُجد في المخزون مفتاح قريب من المعنى فاستخدم نفس المفتاح ولا تنشئ مفتاحاً جديداً.\n"
    "- استخدم مفاتيح قصيرة ثابتة بالعربية مثل: الاسم، الهدف، الحفظ، السور المحبوبة، القارئ المفضل، "
    "وقت الحفظ، المراجعة، الصعوبات، العائلة، العمل، تفضيلات.\n"
    "- إن طلب المستخدم نسيان معلومة فاذكر مفتاحها في forget.\n"
    "أعد JSON فقط بالشكل: {\"save\": [{\"k\": \"...\", \"v\": \"...\"}], \"forget\": []}\n"
    "إن لم يكن هناك ما يستحق الحفظ: {\"save\": [], \"forget\": []}"
)


async def extract_memories(user_text, reply_text, existing):
    if not available():
        return None
    ex = "؛ ".join(f"{m['k']}: {m['v']}" for m in (existing or [])[:30]) or "لا شيء"
    prompt = (f"المخزون حالياً: {ex}\n\n"
              f"رسالة المستخدم: {user_text}\n\n"
              f"رد المساعد: {reply_text[:800]}\n\n"
              "استخرج ما يستحق الحفظ أو النسيان من رسالة المستخدم.")
    txt = await generate(prompt, system=MEM_SYSTEM, json_mode=True, temperature=0.1, timeout=40)
    j = _parse_json(txt)
    return j if isinstance(j, dict) else None


async def check_recitation(ayah_text, audio_bytes, mime="audio/ogg"):
    """يقارن تلاوة صوتية بنص الآية. يرجع dict فيه score/wrong/note أو None."""
    if not available():
        return None
    sys = ("أنت مصحح تسميع قرآن كريم، دقيق ولطيف ومشجع. تستمع لمقطع صوتي لطالب يحفظ الآية، "
           "وتقارنها كلمةً بكلمة بالنص المطلوب. ركّز على الدقة في تحديد الكلمات: "
           "اذكر بالضبط الكلمات التي نسيها أو أبدلها أو قدّم/أخّر ترتيبها، بنصّها كما في الآية. "
           "تجاهل الفروق البسيطة غير المؤثرة: التشكيل والحركات، اختلاف الهمزة أو الألف "
           "(أ/إ/آ/ا)، التاء المربوطة والمفتوحة (ة/ه)، الياء والألف المقصورة (ي/ى)، "
           "والاختلاف اليسير في اللهجات ومخارج الحروف. أعد JSON فقط.")
    prompt = (
        "الآية المطلوبة (بالرسم العثماني):\n" + ayah_text + "\n\n"
        "استمع للمقطع الصوتي كلمةً كلمة وقارنه بالآية، ثم أعد JSON بهذا الشكل:\n"
        "{\"score\": رقم من 0 إلى 100, \"wrong\": [الكلمات التي أخطأ فيها أو نسيها بنصها الصحيح من الآية], "
        "\"missing\": true/false إن كان قد نسي كلمة أو أكثر, "
        "\"note\": \"جملة قصيرة مشجعة مع تصحيح محدد بالعربية\"}\n"
        "قواعد: إن كانت التلاوة صحيحة الكلمات فاجعل wrong=[] وmissing=false وscore من 90 إلى 100. "
        "إن أخطأ في كلمة فاذكرها وحدها في wrong ولا تكرر كلمات صحيحة. "
        "إن كان المقطع لا يحتوي تلاوة قرآنية أو غير مسموع، اجعل score=-1 وnote يوضح ذلك."
    )
    txt = await generate(prompt, system=sys, audio=audio_bytes, mime=mime, json_mode=True)
    j = _parse_json(txt)
    if not isinstance(j, dict):
        return None
    try:
        j["score"] = int(float(j.get("score", 0)))
    except Exception:
        j["score"] = 0
    w = j.get("wrong") or []
    if isinstance(w, str):
        w = [w]
    j["wrong"] = [str(x) for x in w][:12]
    j["note"] = str(j.get("note") or "")[:500]
    return j


async def word_meaning(word, ayah_text, surah_name):
    if not available():
        return None
    sys = ("أنت معلم قرآن ميسّر. تشرح معنى كلمة في آية شرحاً قصيراً واضحاً بالفصحى السهلة، "
           "من تفسير الميسر دون اختراع.")
    prompt = (f"في قوله تعالى: {ayah_text} (سورة {surah_name})\n"
              f"ما معنى كلمة «{word}» في هذه الآية؟ اشرح في سطرين أو ثلاثة، بلا مقدمات.")
    txt = await generate(prompt, system=sys, temperature=0.3)
    return txt.strip()[:1200] if txt else None


async def tafsir_of(n):
    """تفسير الميسر لآية رقم n عالمياً، مع تخزين مؤقت في القاعدة."""
    try:
        r = db.q("SELECT text FROM tafsir WHERE n=%s", (n,), fetch="one")
        if r:
            return r["text"]
    except Exception:
        log.exception("tafsir cache read failed")
    try:
        async with httpx.AsyncClient(timeout=25) as c:
            resp = await c.get(cfg.TAFSIR_URL.format(n=n))
        j = resp.json()
        text = ((j or {}).get("data") or {}).get("text") or ""
        if text:
            try:
                db.q("INSERT INTO tafsir(n, text) VALUES (%s,%s) ON CONFLICT (n) DO UPDATE SET text=EXCLUDED.text",
                     (n, text))
            except Exception:
                log.exception("tafsir cache write failed")
            return text
    except Exception as e:
        log.warning("tafsir fetch failed: %s", e)
    return None
