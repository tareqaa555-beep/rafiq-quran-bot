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
