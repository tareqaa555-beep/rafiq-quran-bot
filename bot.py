"""بوت رفيق القرآن: الورد اليومي، التسميع الصوتي، التفسير، الختمة، النقاط، الحلقات."""
import asyncio
import difflib
import logging
import random
import re
import secrets
from datetime import date, datetime, timedelta, timezone

import ai
import config as cfg
import db
import qdata
import tg

try:
    import card as cardmod
except Exception:  # pragma: no cover
    cardmod = None

log = logging.getLogger("rafiq.bot")
ADEN = timezone(timedelta(hours=3))
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def reciter_key(u):
    r = (u or {}).get("reciter") or cfg.DEFAULT_RECITER
    return r if r in cfg.RECITERS else cfg.DEFAULT_RECITER


def reciter_name(u):
    return cfg.RECITERS.get(reciter_key(u), "")


def audio_url(u, n):
    return cfg.AUDIO_URL.format(reciter=reciter_key(u), n=n)


def now_ad():
    return datetime.now(ADEN)


def today():
    return now_ad().date()


def hm():
    return now_ad().strftime("%H:%M")


# ---------- نصوص وواجهة ----------

def main_text(u):
    streak = u.get("streak") or 0
    line = f"🕌 <b>رفيق القرآن</b>\n\nأهلاً {tg.esc(u.get('name') or '')} 👋\n"
    if streak:
        line += f"🔥 سلسلتك: {streak} يوم\n"
    line += "\nاختر من القائمة:"
    return line


def main_kb():
    return tg.kb([
        [tg.btn("📖 ورد اليوم", callback_data="w:day"), tg.btn("🎯 تسميع", callback_data="t:0")],
        [tg.btn("🔁 مراجعة", callback_data="r:now"), tg.btn("💡 تفسير وتدبر", callback_data="f:day")],
        [tg.btn("🕋 ختمة", callback_data="k:day"), tg.btn("👥 حلقتي", callback_data="h:menu")],
        [tg.btn("🤝 رفيق الحفظ", callback_data="p:pair"), tg.btn("🏆 نقاطي", callback_data="p:me")],
        [tg.btn("💬 اسأل رفيق", callback_data="c:start"), tg.btn("⚙️ الإعدادات", callback_data="s:menu")],
    ])


def verses_html(nums):
    lines, prev = [], None
    for n in nums:
        a = qdata.BY_NUM.get(n)
        if not a:
            continue
        if a["s"] != prev:
            lines.append(f"\n<b>سورة {tg.esc(qdata.short_surah(a['s']))}</b>")
            prev = a["s"]
        lines.append(f"<b>{a['i']}.</b> {tg.esc(a['t'])}")
    return "\n".join(lines).strip()


def day_nums(u):
    return qdata.range_of(u["next_verse"], u["per_day"] or 5)


def day_text(u, header="📖 <b>ورد اليوم</b>"):
    nums = day_nums(u)
    if not nums:
        return "🎉 <b>ما بقي شيء من ورد الحفظ!</b>\nأنت وصلت آخر آية في المصحف. شكراً لك، وبارك الله في حفظك."
    body = verses_html(nums)
    if len(body) > 3600:
        body = body[:3600] + "…"
    return f"{header}\n{body}"


def day_kb(nums):
    rows = []
    if nums:
        rows.append([tg.btn("🎧 استمع للورد", callback_data="w:audio"),
                     tg.btn("🎯 تسميع", callback_data="t:0")])
        rows.append([tg.btn("✅ قرأت وردي اليوم", callback_data="w:done")])
    rows.append([tg.btn("🏠 القائمة", callback_data="m:menu")])
    return tg.kb(rows)


def day_caption(u, header, nums):
    """نص مختصر تحت صورة صفحة المصحف."""
    if not nums:
        return header
    a0, a1 = qdata.BY_NUM[nums[0]], qdata.BY_NUM[nums[-1]]
    if a0["s"] == a1["s"]:
        if a0["i"] == a1["i"]:
            ref_txt = f"سورة {qdata.short_surah(a0['s'])} — الآية {a0['i']}"
        else:
            ref_txt = f"سورة {qdata.short_surah(a0['s'])} — الآيات {a0['i']}–{a1['i']}"
    else:
        ref_txt = (f"من سورة {qdata.short_surah(a0['s'])} ({a0['i']}) "
                   f"إلى سورة {qdata.short_surah(a1['s'])} ({a1['i']})")
    pages = qdata.pages_of(nums)
    ptxt = ""
    if len(pages) == 1:
        ptxt = f" • صفحة {pages[0]}"
    elif pages:
        ptxt = f" • صفحات {pages[0]}–{pages[-1]}"
    cap = (f"{header}\n📖 {tg.esc(ref_txt)}{ptxt}\n"
           "من المصحف المدني بالرسم العثماني")
    return cap[:1000]


def page_urls(p):
    return (cfg.MUSHAF_PAGE_URL.format(theme=cfg.MUSHAF_THEME, page=p),
            cfg.MUSHAF_PAGE_FALLBACK.format(theme=cfg.MUSHAF_THEME, page=p))


async def send_day(chat_id, u, header="📖 <b>ورد اليوم</b>", mid=None):
    """يرسل ورد اليوم صور صفحات من المصحف (بالرسم العثماني)، وإلا نصاً."""
    nums = day_nums(u)
    kb = day_kb(nums)
    if not nums:
        txt = ("🎉 <b>ما بقي شيء من ورد الحفظ!</b>\n"
               "أنت وصلت آخر آية في المصحف. شكراً لك، وبارك الله في حفظك.")
        if mid:
            await tg.edit_message(chat_id, mid, txt, main_kb())
        else:
            await tg.send_message(chat_id, txt, main_kb())
        return
    caption = day_caption(u, header, nums)
    pages = qdata.pages_of(nums)
    cap_left = True
    if mid:
        await tg.edit_message(chat_id, mid, caption)
        cap_left = False
    sent = 0
    for i, pg in enumerate(pages):
        last = i == len(pages) - 1
        cap = caption if (cap_left and sent == 0) else ""
        res = None
        for url in page_urls(pg):
            res = await tg.send_photo(chat_id, url, cap, kb if last else None)
            if isinstance(res, dict) and res.get("ok"):
                break
        if isinstance(res, dict) and res.get("ok"):
            sent += 1
    if not sent:
        await tg.send_message(chat_id, day_text(u, header=header), kb)


def week_start(d=None):
    d = d or today()
    return d - timedelta(days=d.weekday())


def touch_done(u, pts, verses=0, khatma=0):
    """تسجيل إنجاز اليوم: نقاط + سلسلة. يرجع (streak, added_points)."""
    t = today()
    streak = u.get("streak") or 0
    last = u.get("last_done")
    if last == t:
        pass
    elif last == t - timedelta(days=1):
        streak = streak + 1
    else:
        streak = 1
    best = max(u.get("best") or 0, streak)
    db.upd_user(u["tg_id"], points=(u.get("points") or 0) + pts, streak=streak, best=best, last_done=t)
    db.add_event(u["tg_id"], t, points=pts, verses=verses, khatma=khatma)
    return streak, pts


def add_weak(weak, n):
    weak = [x for x in (weak or []) if x != n]
    weak.append(n)
    return weak[-30:]


def drop_weak(weak, n):
    return [x for x in (weak or []) if x != n]


def similarity(a, b):
    wa, wb = qdata.words(a), qdata.words(b)
    if not wb:
        return 0.0
    return difflib.SequenceMatcher(None, wa, wb).ratio()


# ---------- المعالجات ----------

async def handle_update(upd):
    try:
        if "callback_query" in upd:
            await on_cb(upd["callback_query"])
        elif "message" in upd:
            await on_msg(upd["message"])
    except Exception:
        log.exception("handle_update failed")


async def on_msg(msg):
    chat_id = msg["chat"]["id"]
    frm = msg.get("from") or {}
    uid = frm.get("id") or chat_id
    name = " ".join(x for x in [frm.get("first_name"), frm.get("last_name")] if x).strip()
    u = db.get_user(uid, name)
    text = (msg.get("text") or "").strip()
    voice = msg.get("voice") or msg.get("audio")

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else ""
        if payload.startswith("h_"):
            await halaqa_join(chat_id, uid, payload[2:])
        elif payload.startswith("p_"):
            await pair_accept(chat_id, uid, payload[2:])
        await send_welcome(chat_id, u)
        return
    if text in ("/menu", "/help", "/start@"):
        await tg.send_message(chat_id, main_text(u), main_kb())
        return
    if text == "/id":
        await tg.send_message(chat_id, f"معرّفك: <code>{uid}</code>")
        return
    if text.startswith("/chat") or text.startswith("/ask"):
        await chats_start(chat_id, u)
        return
    if text.startswith("/memory") or text.startswith("/mem"):
        await memory_menu(chat_id, uid, None)
        return

    state = u.get("state")
    sdata = u.get("sdata") or {}

    if voice:
        if state == "tasmi":
            await tasmi_voice(chat_id, u, voice, sdata)
        elif ai.available():
            await chat_voice_answer(chat_id, u, voice)
        else:
            await tg.send_message(chat_id, "🎙️ للاستماع والتسميع اضغط 🎯 تسميع من القائمة.", main_kb())
        return

    if not text:
        return

    if state == "tasmi":
        await tasmi_text(chat_id, u, text, sdata)
    elif state == "fill":
        await fill_answer(chat_id, u, text, sdata)
    elif state == "word":
        await word_answer(chat_id, u, text, sdata)
    elif state == "halaqa_name":
        await halaqa_create(chat_id, u, text)
    elif state == "halaqa_code":
        await halaqa_join(chat_id, uid, text)
    elif state == "surah":
        await surah_chosen(chat_id, u, text)
    elif state == "pair_code":
        await pair_accept(chat_id, uid, text)
    elif ai.available():
        await chat_answer(chat_id, u, text)
    else:
        await tg.send_message(chat_id, main_text(u), main_kb())


async def send_welcome(chat_id, u):
    new = not (u.get("hifz_rem") or u.get("khatma_start"))
    txt = ("🕌 <b>رفيق القرآن</b>\n"
           "خويّك في حفظ كتاب الله وتلاوته.\n\n"
           "• 📖 <b>ورد اليوم</b>: صفحة من المصحف بالرسم العثماني كل يوم مع صوت القارئ.\n"
           "• 🎯 <b>تسميع</b>: أرسل تلاوتك صوتاً ونصححها لك.\n"
           "• 🔁 <b>مراجعة</b>: جدول ذكي يراجع معك ما حفظته.\n"
           "• 💡 <b>تفسير وتدبر</b>: معنى آية اليوم والتفسير الميسر.\n"
           "• 🕋 <b>ختمة</b>: جدول 30 أو 60 يوماً.\n"
           "• 🏆 <b>نقاط</b> وسلسلة أيام ولوحة صدارة وبطاقة إنجاز تشاركها.\n"
           "• 👥 <b>حلقة</b>: اجتمعوا معاً وتصلكم تقارير التقدم.\n"
           "• 🤝 <b>رفيق الحفظ</b>: اربط نفسك بصديق وشدوا بعض.\n"
           "• 💬 <b>اسأل رفيق</b>: اكتب أو أرسل صوتك بأي سؤال، ويتذكر ما تحبه عنك.\n")
    if new:
        txt += "\nابدأ بوردك اليومي من 📖 <b>ورد اليوم</b>."
    await tg.send_message(chat_id, txt, main_kb())


async def on_cb(cb):
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    mid = msg.get("message_id")
    frm = cb.get("from") or {}
    uid = frm.get("id")
    name = " ".join(x for x in [frm.get("first_name"), frm.get("last_name")] if x).strip()
    u = db.get_user(uid, name)
    await tg.answer_cb(cb.get("id"))

    try:
        if data == "m:menu":
            await tg.edit_message(chat_id, mid, main_text(u), main_kb())
            return
        # --- المراجعة
        if data == "r:now":
            await review_start(chat_id, uid, mid)
            return
        # --- الورد
        if data == "w:day":
            await ask_plan(chat_id, u, mid)
            return
        if data.startswith("w:light:"):
            try:
                n = int(data.split(":")[2])
            except Exception:
                n = 3
            db.upd_user(uid, per_day=n, nudged=today())
            u["per_day"] = n
            await send_day(chat_id, u, header="📖 <b>ورد خفيف اليوم</b>", mid=mid)
            return
        if data.startswith("w:pd:"):
            n = int(data.split(":")[2])
            db.upd_user(uid, per_day=n)
            u["per_day"] = n
            sdata = u.get("sdata") or {}
            if sdata.get("onboard"):
                await ask_reminder(chat_id, mid, "hifz")
            else:
                await send_day(chat_id, u, mid=mid)
            return
        if data.startswith("w:rem:"):
            val = data.split(":", 2)[2]
            db.upd_user(uid, hifz_rem=None if val == "off" else val)
            u["hifz_rem"] = None if val == "off" else val
            db.upd_user(uid, state=None, sdata={})
            await send_day(chat_id, u, mid=mid)
            return
        if data == "w:audio":
            nums = day_nums(u)
            await tg.send_chat_action(chat_id, "upload_audio")
            rn = reciter_name(u)
            for n in nums[:10]:
                a = qdata.BY_NUM[n]
                await tg.send_audio(chat_id, audio_url(u, n),
                                    caption=f"سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']} • {rn}")
            return
        if data == "w:done":
            await w_done(chat_id, uid)
            return
        if data == "w:askrem":
            await ask_reminder(chat_id, mid, "hifz")
            return
        if data == "w:surah":
            db.upd_user(uid, state="surah")
            await tg.edit_message(chat_id, mid, "📿 اكتب اسم السورة أو رقمها لتبدأ الورد منها (مثلاً: الكهف أو 18):",
                                  tg.kb([[tg.btn("🏠 إلغاء", callback_data="m:menu")]]))
            return
        # --- التسميع
        if data == "t:0" or data.startswith("t:go:"):
            if data == "t:0":
                nums = day_nums(u)
                if not nums:
                    nums = list(reversed(u.get("weak") or []))[:5] or qdata.range_of(u["next_verse"] - 10, 5)
                else:
                    nums = nums[:5]
                if not nums:
                    await tg.send_message(chat_id, "ابدأ وردك أولاً من 📖 ورد اليوم.")
                    return
                sdata = {"q": nums, "i": 0, "pass": 0}
            else:
                sdata = u.get("sdata") or {}
                sdata["i"] = int(data.split(":")[2])
            await t_show(chat_id, uid, sdata, mid)
            return
        if data == "t:show":
            sdata = u.get("sdata") or {}
            n = (sdata.get("q") or [0])[sdata.get("i", 0)]
            a = qdata.BY_NUM[n]
            await tg.send_message(chat_id, f"<b>سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']}</b>\n﴿{tg.esc(a['t'])}﴾")
            return
        if data == "t:fill":
            sdata = u.get("sdata") or {}
            q = sdata.get("q") or []
            i = sdata.get("i", 0)
            if not q:
                return
            n = q[i]
            a = qdata.BY_NUM[n]
            ws = a["t"].split()
            keep = max(1, int(len(ws) * 0.45))
            prefix = " ".join(ws[:keep])
            rest = " ".join(ws[keep:])
            db.upd_user(uid, state="fill", sdata={"n": n, "rest": rest, "i": i, "q": q, "pass": sdata.get("pass", 0)})
            await tg.send_message(chat_id, f"✍️ <b>أكمل الآية</b> (سورة {tg.esc(qdata.short_surah(a['s']))} — {a['i']})\n\n﴿{tg.esc(prefix)} … ﴾\n\nاكتب بقية الآية:")
            return
        if data == "t:next":
            sdata = u.get("sdata") or {}
            q = sdata.get("q") or []
            i = sdata.get("i", 0) + 1
            if i >= len(q):
                await t_finish(chat_id, uid, sdata)
                return
            sdata["i"] = i
            await t_show(chat_id, uid, sdata, None)
            return
        if data == "t:retry":
            sdata = u.get("sdata") or {}
            await t_show(chat_id, uid, sdata, None)
            return
        if data == "t:end":
            await t_finish(chat_id, uid, u.get("sdata") or {})
            return
        # --- التفسير
        if data == "f:day":
            await send_tafsir(chat_id, qdata.ayah_of_day(), None)
            return
        if data == "f:rand":
            await send_tafsir(chat_id, random.randint(1, qdata.TOTAL), None)
            return
        if data.startswith("f:audio:"):
            n = int(data.split(":")[2])
            a = qdata.BY_NUM[n]
            await tg.send_audio(chat_id, audio_url(u, n),
                                caption=f"سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']} • {reciter_name(u)}")
            return
        if data == "f:word":
            sdata = u.get("sdata") or {}
            if not sdata.get("fasl"):
                n = qdata.ayah_of_day()
                db.upd_user(uid, state="word", sdata={"n": n})
                await tg.send_message(chat_id, f"🔤 اكتب الكلمة التي تريد معناها في آية اليوم (سورة {tg.esc(qdata.short_surah(qdata.surah_of(n)))} — {qdata.BY_NUM[n]['i']}):")
            return
        # --- الختمة
        if data == "k:day":
            await khatma_show(chat_id, u, mid)
            return
        if data.startswith("k:set:"):
            days = int(data.split(":")[2])
            db.upd_user(uid, khatma_start=today(), khatma_days=days, khatma_last=None)
            u.update({"khatma_start": today(), "khatma_days": days, "khatma_last": None})
            await ask_reminder(chat_id, mid, "khatma")
            return
        if data.startswith("k:rem:"):
            val = data.split(":", 2)[2]
            db.upd_user(uid, khatma_rem=None if val == "off" else val)
            u["khatma_rem"] = None if val == "off" else val
            await khatma_show(chat_id, u, mid)
            return
        if data == "k:done":
            await k_done(chat_id, u)
            return
        if data == "k:plan":
            await khatma_plan(chat_id, u)
            return
        if data == "k:askrem":
            await ask_reminder(chat_id, mid, "khatma")
            return
        # --- النقاط
        if data == "p:me":
            await points_show(chat_id, uid, mid)
            return
        if data == "p:card":
            await send_card(chat_id, uid)
            return
        # --- رفيق الحفظ
        if data == "p:pair":
            await pair_menu(chat_id, uid, mid)
            return
        if data == "p:invite":
            await pair_invite(chat_id, u, mid)
            return
        if data == "p:code":
            db.upd_user(uid, state="pair_code")
            await tg.edit_message(chat_id, mid, "⌨️ اكتب رمز رفيقك (6 أحرف/أرقام) كما وصلك منه:",
                                  tg.kb([[tg.btn("🏠 إلغاء", callback_data="m:menu")]]))
            return
        if data == "p:cheer":
            await pair_cheer(chat_id, u)
            return
        if data == "p:unpair":
            await pair_unpair(chat_id, u, mid)
            return
        # --- الحلقة
        if data == "h:menu":
            await halaqa_menu(chat_id, uid, mid)
            return
        if data == "h:comp":
            await halaqa_comp(chat_id, uid, mid)
            return
        if data == "h:rank":
            await halaqa_rank(chat_id, uid, mid)
            return
        if data == "h:new":
            db.upd_user(uid, state="halaqa_name")
            await tg.edit_message(chat_id, mid, "👥 اكتب اسماً لحلقتك (مثلاً: حلقة العائلة):",
                                  tg.kb([[tg.btn("🏠 إلغاء", callback_data="m:menu")]]))
            return
        if data == "h:join":
            db.upd_user(uid, state="halaqa_code")
            await tg.edit_message(chat_id, mid, "🔗 اكتب رمز الحلقة (6 أحرف/أرقام):",
                                  tg.kb([[tg.btn("🏠 إلغاء", callback_data="m:menu")]]))
            return
        if data == "h:link":
            h = db.q("SELECT * FROM halaqas WHERE id=%s", (u.get("halaqa"),), fetch="one")
            if h:
                link = f"https://t.me/{cfg.BOT_USERNAME}?start=h_{h['code']}"
                await tg.send_message(chat_id, f"🔗 رابط الدعوة لحلقة «{tg.esc(h['name'])}»:\n{link}\n\nالرمز: <code>{h['code']}</code>")
            return
        if data == "h:leave":
            db.q("DELETE FROM halaqa_members WHERE halaqa=%s AND tg_id=%s", (u.get("halaqa"), uid))
            db.upd_user(uid, halaqa=None)
            await halaqa_menu(chat_id, uid, mid)
            return
        # --- الدردشة والذاكرة
        if data == "c:start":
            await chats_start(chat_id, u, mid)
            return
        if data == "c:mem":
            await memory_menu(chat_id, uid, mid)
            return
        if data == "c:forget":
            db.mem_del(uid)
            await memory_menu(chat_id, uid, mid)
            return
        if data == "c:new":
            db.chat_clear(uid)
            await tg.send_message(chat_id, "🔄 بدأنا محادثة جديدة. اسأل ما تحب.", chat_kb())
            return
        # --- الإعدادات
        if data == "s:menu":
            await settings_menu(chat_id, uid, mid)
            return
        if data == "s:rec":
            await reciter_menu(chat_id, u, mid)
            return
        if data.startswith("s:rec:"):
            key = data.split(":", 2)[2]
            if key in cfg.RECITERS:
                db.upd_user(uid, reciter=key)
                u["reciter"] = key
            await settings_menu(chat_id, uid, mid)
            return
        if data == "s:perday":
            await tg.edit_message(chat_id, mid, "📖 كم آية تحفظ في اليوم؟",
                                  tg.kb([[tg.btn("3 آيات", callback_data="w:pd:3"), tg.btn("5 آيات", callback_data="w:pd:5")],
                                         [tg.btn("10 آيات", callback_data="w:pd:10"), tg.btn("15 آية", callback_data="w:pd:15")],
                                         [tg.btn("🏠 رجوع", callback_data="s:menu")]]))
            return
        if data == "s:rem":
            await ask_reminder(chat_id, mid, "hifz")
            return
        if data == "s:surah":
            db.upd_user(uid, state="surah")
            await tg.edit_message(chat_id, mid, "📿 اكتب اسم السورة أو رقمها لتبدأ الورد منها:", tg.kb([[tg.btn("🏠 إلغاء", callback_data="m:menu")]]))
            return
    except Exception:
        log.exception("callback failed: %s", data)


# ---------- الورد ----------

async def ask_plan(chat_id, u, mid):
    sdata = u.get("sdata") or {}
    fresh = not sdata.get("onboard_done") and not u.get("hifz_rem") and not u.get("hifz_last")
    if fresh:
        db.upd_user(u["tg_id"], sdata={"onboard": True, "onboard_done": True})
        txt = ("📖 <b>وردك اليومي</b>\nكم آية تحفظ في اليوم؟\n"
               "(تقدر تغيّرها وقت ما تشاء من ⚙️ الإعدادات)")
        rows = [[tg.btn("3 آيات", callback_data="w:pd:3"), tg.btn("5 آيات", callback_data="w:pd:5")],
                [tg.btn("10 آيات", callback_data="w:pd:10"), tg.btn("15 آية", callback_data="w:pd:15")]]
        if mid:
            await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
        else:
            await tg.send_message(chat_id, txt, tg.kb(rows))
        return
    await send_day(chat_id, u, mid=mid)


async def ask_reminder(chat_id, mid, kind):
    title = "⏰ متى يذكّرك البوت بورد الحفظ؟" if kind == "hifz" else "⏰ متى يذكّرك البوت بورد الختمة؟"
    p = "w:rem:" if kind == "hifz" else "k:rem:"
    rows = [[tg.btn("🌅 6:00 صباحاً", callback_data=p + "06:00"), tg.btn("🕛 12:00 ظهراً", callback_data=p + "12:00")],
            [tg.btn("🌇 6:00 مساءً", callback_data=p + "18:00"), tg.btn("🌙 9:00 مساءً", callback_data=p + "21:00")],
            [tg.btn("🔇 بدون تذكير", callback_data=p + "off")]]
    if mid:
        await tg.edit_message(chat_id, mid, title, tg.kb(rows))
    else:
        await tg.send_message(chat_id, title, tg.kb(rows))


async def w_done(chat_id, uid):
    u = db.get_user(uid)
    t = today()
    if u.get("hifz_last") == t:
        await tg.send_message(chat_id, "✅ سبق سجّلت وردك اليوم. ورد جديد يوصلك بكرة بإذن الله 🌿", main_kb())
        return
    nums = day_nums(u)
    if not nums:
        await tg.send_message(chat_id, "🎉 ختمت ورد الحفظ كله!", main_kb())
        return
    nxt = min(qdata.TOTAL, u["next_verse"] + len(nums))
    if nxt >= qdata.TOTAL:
        nxt = qdata.TOTAL + 1
    db.upd_user(uid, next_verse=nxt, hifz_last=t)
    streak, pts = touch_done(u, 10, verses=len(nums))
    txt = (f"✅ <b>بارك الله فيك!</b>\nحفظت اليوم {len(nums)} آية.\n"
           f"🔥 سلسلتك: {streak} يوم  •  +{pts} نقطة\n"
           f"🗺️ وصلت إلى: {tg.esc(qdata.ref(min(nxt, qdata.TOTAL)))}\n\n"
           "🎯 جرّب تسميعها الآن بصوتك، أو ارجع بكرة للورد الجديد.")
    await tg.send_message(chat_id, txt, tg.kb([[tg.btn("🎯 تسميع ورد اليوم", callback_data="t:0"), tg.btn("🏠 القائمة", callback_data="m:menu")]]))
    if u.get("partner"):
        try:
            await tg.send_message(u["partner"],
                                  f"✅ رفيقك {tg.esc(u.get('name') or 'حافظ')} أنهى ورد اليوم!\nشجّعه 👇",
                                  tg.kb([[tg.btn("👏 شجّعه", callback_data="p:cheer"),
                                          tg.btn("🤝 رفيقي", callback_data="p:pair")]]))
        except Exception:
            log.exception("partner notify failed")


async def surah_chosen(chat_id, u, text):
    sn = qdata.surah_start_by_name(text)
    if not sn:
        await tg.send_message(chat_id, "ما لقيت السورة. اكتب اسمها أو رقمها مرة ثانية (مثلاً: يس أو 36).")
        return
    first = qdata.first_ayah_of_surah(sn)
    db.upd_user(u["tg_id"], next_verse=first, state=None)
    if u.get("hifz_last") == today():
        db.upd_user(u["tg_id"], hifz_last=None)
    u["next_verse"] = first
    u["hifz_last"] = None
    if not u.get("hifz_rem"):
        await ask_reminder(chat_id, None, "hifz")
        return
    await tg.send_message(chat_id, f"📿 تمام، وردك يبدأ من سورة {tg.esc(qdata.short_surah(sn))}.", main_kb())
    await send_day(chat_id, u)


# ---------- التسميع ----------

async def t_show(chat_id, uid, sdata, mid):
    q = sdata.get("q") or []
    i = sdata.get("i", 0)
    if not q or i >= len(q):
        await t_finish(chat_id, uid, sdata)
        return
    n = q[i]
    a = qdata.BY_NUM[n]
    ws = a["t"].split()
    hint = " ".join(ws[:max(1, min(4, len(ws)))])
    db.upd_user(uid, state="tasmi", sdata=sdata)
    head = "🔁 <b>مراجعة</b>" if sdata.get("rev") else "🎯 <b>تسميع</b>"
    txt = (f"{head} ({i + 1} من {len(q)})\n"
           f"سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']}\n\n"
           f"أول الكلمات: ﴿{tg.esc(hint)} …﴾\n\n"
           "🎙️ أرسل تلاوتك رسالة صوتية، أو اكتب الآية كتابةً.\n"
           "لا تحفظها الآن؟ اضغط أظهر الآية ثم اقرأها، وراجعها.")
    rows = [[tg.btn("👁 أظهر الآية", callback_data="t:show"), tg.btn("✍️ أكمل الآية", callback_data="t:fill")],
            [tg.btn("⏹ إنهاء التسميع", callback_data="t:end")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def send_tafsir(chat_id, n, mid):
    a = qdata.BY_NUM[n]
    await tg.send_chat_action(chat_id, "typing")
    tafsir = await ai.tafsir_of(n) or "التفسير غير متوفر الآن."
    txt = (f"💡 <b>آية وتدبر</b>\n"
           f"﴿{tg.esc(a['t'])}﴾\n"
           f"<b>سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']} • الجزء {a['j']}</b>\n\n"
           f"<b>التفسير الميسر:</b>\n{tg.esc(tafsir[:2500])}")
    rows = [[tg.btn("💡 آية أخرى", callback_data="f:rand"), tg.btn("🔤 معنى كلمة", callback_data="f:word")],
            [tg.btn("🎧 تلاوة الآية", callback_data=f"f:audio:{n}"), tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def word_answer(chat_id, u, text, sdata):
    n = sdata.get("n") or qdata.ayah_of_day()
    a = qdata.BY_NUM[n]
    db.upd_user(u["tg_id"], state=None, sdata={})
    await tg.send_chat_action(chat_id, "typing")
    m = await ai.word_meaning(text, a["t"], qdata.short_surah(a["s"]))
    if not m:
        await tg.send_message(chat_id, "ما قدرت أجيب المعنى الآن، جرّب بعد شوي.", main_kb())
        return
    await tg.send_message(chat_id, f"🔤 <b>معنى «{tg.esc(text)}»</b>\nفي: ﴿{tg.esc(a['t'])}﴾\n\n{tg.esc(m)}",
                          tg.kb([[tg.btn("💡 آية أخرى", callback_data="f:rand"), tg.btn("🏠 القائمة", callback_data="m:menu")]]))


async def tasmi_text(chat_id, u, text, sdata):
    q = sdata.get("q") or []
    i = sdata.get("i", 0)
    if not q or i >= len(q):
        return
    n = q[i]
    a = qdata.BY_NUM[n]
    sim = similarity(text, a["t"])
    await tasmi_result(chat_id, u["tg_id"], n, sdata, passed=(sim >= 0.85), score=int(round(sim * 100)),
                       wrong=[], note="")


async def tasmi_voice(chat_id, u, voice, sdata):
    q = sdata.get("q") or []
    i = sdata.get("i", 0)
    if not q or i >= len(q):
        return
    n = q[i]
    a = qdata.BY_NUM[n]
    await tg.send_chat_action(chat_id, "typing")
    audio, mime = await tg.download_file(voice.get("file_id"))
    if not audio:
        await tg.send_message(chat_id, "ما وصلني التسجيل، أعد إرساله.")
        return
    res = await ai.check_recitation(a["t"], audio, mime)
    if not res:
        await tg.send_message(chat_id, "🎙️ وصل الصوت، لكن ما قدرت أسمعه الآن. جرّب مرة ثانية بعد شوي أو اكتب الآية.")
        return
    score = res.get("score", 0)
    if score < 0:
        await tg.send_message(chat_id, f"🤔 ما سمعت تلاوة قرآنية واضحة في التسجيل.\n{tg.esc(res.get('note') or '')}\nأعد إرسال تلاوة الآية.")
        return
    await tasmi_result(chat_id, u["tg_id"], n, sdata, passed=(score >= 85), score=score,
                       wrong=res.get("wrong") or [], note=res.get("note") or "")


async def tasmi_result(chat_id, uid, n, sdata, passed, score, wrong, note):
    a = qdata.BY_NUM[n]
    u = db.get_user(uid)
    weak = u.get("weak") or []
    if passed:
        weak = drop_weak(weak, n)
        db.upd_user(uid, weak=weak)
        sdata["pass"] = (sdata.get("pass") or 0) + 1
        head = f"✅ <b>أحسنت!</b> تسميعك صحيح ({score} من 100)"
        if note:
            head += f"\n{tg.esc(note)}"
    else:
        weak = add_weak(weak, n)
        db.upd_user(uid, weak=weak)
        wl = "، ".join(f"«{tg.esc(w)}»" for w in wrong[:8]) if wrong else ""
        head = f"🔁 <b>أعد المحاولة</b> (النتيجة {score} من 100)"
        if wl:
            head += f"\nأخطأت في: {wl}"
        if note:
            head += f"\n{tg.esc(note)}"
    try:
        if passed:
            review_on_pass(uid, n)
            mistake_on(uid, n, True)
        else:
            review_on_fail(uid, n)
            mistake_on(uid, n, False)
    except Exception:
        log.exception("review bookkeeping failed")
    full = f"<b>سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']}</b>\n﴿{tg.esc(a['t'])}﴾"
    db.upd_user(uid, sdata=sdata)
    q = sdata.get("q") or []
    i = sdata.get("i", 0)
    more = i + 1 < len(q)
    if passed:
        rows = [[tg.btn("➡️ الآية التالية" if more else "🏁 إنهاء التسميع", callback_data="t:next")]] if more else \
               [[tg.btn("🏁 إنهاء التسميع", callback_data="t:end")]]
        await tg.send_message(chat_id, f"{head}\n\n{full}", tg.kb(rows))
    else:
        rows = [[tg.btn("🔄 أعد التسميع", callback_data="t:retry"), tg.btn("➡️ تخطَّ الآية", callback_data="t:next")]]
        await tg.send_message(chat_id, f"{head}\n\n{full}", tg.kb(rows))


async def t_finish(chat_id, uid, sdata):
    passed = sdata.get("pass") or 0
    q = sdata.get("q") or []
    rev = bool(sdata.get("rev"))
    db.upd_user(uid, state=None, sdata={})
    if rev:
        if passed:
            u = db.get_user(uid)
            streak, pts = touch_done(u, 5 * passed)
            await tg.send_message(chat_id,
                                  f"🔁 <b>انتهت المراجعة</b>\nأتقنت {passed} من {len(q)} آية.\n"
                                  f"🔥 سلسلتك: {streak} يوم  •  +{pts} نقطة\n\n"
                                  "بارك الله في حفظك، ونراك في مراجعة الغد.",
                                  main_kb())
        else:
            await tg.send_message(chat_id,
                                  "انتهت المراجعة. لا بأس، الآيات التي تعثرت فيها تعود لك بعد ٣ أيام 🌿",
                                  main_kb())
        return
    if passed:
        u = db.get_user(uid)
        pts = 15 * passed + (10 if passed >= len(q) and q else 0)
        streak, pts = touch_done(u, pts)
        await tg.send_message(chat_id,
                              f"🏁 <b>انتهى التسميع</b>\nصحّ تسميعك {passed} من {len(q)} آية.\n🔥 سلسلتك: {streak} يوم  •  +{pts} نقطة\n\nجزاك الله خيراً، وتقبّل منك.",
                              main_kb())
    else:
        await tg.send_message(chat_id, "انتهى التسميع. لا بأس، المهم المحاولة 🌿\nجرّب آية وحدة بكرة وأرسلها صوتاً.", main_kb())


async def fill_answer(chat_id, u, text, sdata):
    n = sdata.get("n")
    rest = sdata.get("rest") or ""
    a = qdata.BY_NUM[n]
    sim = similarity(text, rest)
    passed = sim >= 0.8
    if passed:
        weak = drop_weak(u.get("weak") or [], n)
        db.upd_user(u["tg_id"], weak=weak, state="tasmi", sdata={"q": sdata.get("q") or [n], "i": sdata.get("i", 0),
                                                               "pass": (sdata.get("pass") or 0) + 1})
        rows = [[tg.btn("➡️ التالية", callback_data="t:next")]]
        await tg.send_message(chat_id, f"✅ <b>صح!</b> ﴿{tg.esc(a['t'])}﴾", tg.kb(rows))
    else:
        weak = add_weak(u.get("weak") or [], n)
        db.upd_user(u["tg_id"], weak=weak, state="tasmi", sdata={"q": sdata.get("q") or [n], "i": sdata.get("i", 0), "pass": sdata.get("pass") or 0})
        await tg.send_message(chat_id, f"❌ ليست هي. الصحيح: ﴿{tg.esc(a['t'])}﴾\n\nاقرأها مرة ثانية وجرّب تسميعها بصوتك 🎙️",
                              tg.kb([[tg.btn("🎯 سمّعها بصوتك", callback_data="t:retry")]]))


# ---------- الختمة ----------

async def khatma_show(chat_id, u, mid):
    start = u.get("khatma_start")
    if not start:
        txt = ("🕋 <b>الختمة</b>\nخطة يومية تقرأ بها القرآن كاملاً.\nاختر المدة:\n"
               "• 30 يوماً ≈ 20 صفحة يومياً\n• 60 يوماً ≈ 10 صفحات يومياً")
        rows = [[tg.btn("📚 30 يوماً", callback_data="k:set:30"), tg.btn("📚 60 يوماً", callback_data="k:set:60")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]]
        if mid:
            await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
        else:
            await tg.send_message(chat_id, txt, tg.kb(rows))
        return
    days = u.get("khatma_days") or 30
    d_idx = (today() - start).days
    if d_idx >= days:
        txt = f"🎉 <b>أتممت الختمة!</b> بارك الله فيك.\nهل تبدأ ختمة جديدة؟"
        rows = [[tg.btn("📚 30 يوماً", callback_data="k:set:30"), tg.btn("📚 60 يوماً", callback_data="k:set:60")]]
        if mid:
            await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
        else:
            await tg.send_message(chat_id, txt, tg.kb(rows))
        return
    if d_idx < 0:
        d_idx = 0
    a, b = qdata.khatma_pages(d_idx, days)
    j = qdata.juz_of_page(a)
    done_today = u.get("khatma_last") == today()
    txt = (f"🕋 <b>ختمتك — اليوم {d_idx + 1} من {days}</b>\n"
           f"📖 صفحات اليوم: <b>{a}–{b}</b> (الجزء {j})\n\n"
           + ("✅ سجّلت قراءة اليوم." if done_today else "اقرأها على راحتك، وسجّل عند الانتهاء."))
    rows = [[tg.btn("✅ قرأت اليوم", callback_data="k:done")],
            [tg.btn("📋 برنامجي", callback_data="k:plan"), tg.btn("⏰ تذكير", callback_data="k:askrem")],
            [tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def khatma_plan(chat_id, u):
    start = u.get("khatma_start")
    days = u.get("khatma_days") or 30
    lines = [f"📋 <b>برنامج الختمة ({days} يوماً)</b>"]
    for i in range(days):
        a, b = qdata.khatma_pages(i, days)
        d = start + timedelta(days=i)
        mark = " ← اليوم" if d == today() else (" ✅" if d < today() else "")
        lines.append(f"يوم {i + 1} ({d.strftime('%m/%d')}): {a}–{b}{mark}")
    txt = "\n".join(lines)
    if len(txt) > 4000:
        txt = "\n".join(lines[:days // 2]) + "\n…"
    await tg.send_message(chat_id, txt)


async def k_done(chat_id, u):
    if u.get("khatma_last") == today():
        await tg.send_message(chat_id, "✅ سبق سجّلت قراءة اليوم.")
        return
    db.upd_user(u["tg_id"], khatma_last=today())
    streak, pts = touch_done(u, 15, khatma=1)
    days = u.get("khatma_days") or 30
    d_idx = (today() - u["khatma_start"]).days + 1
    await tg.send_message(chat_id, f"✅ <b>تقبّل الله!</b> أنجزت قراءة اليوم {d_idx} من {days}.\n🔥 سلسلتك: {streak} يوم  •  +{pts} نقطة",
                          tg.kb([[tg.btn("🕋 الختمة", callback_data="k:day"), tg.btn("🏠 القائمة", callback_data="m:menu")]]))


# ---------- النقاط ----------

async def points_show(chat_id, uid, mid):
    u = db.get_user(uid)
    s = week_start()
    rows = db.q("""SELECT e.tg_id, u.name, e.points FROM (
                     SELECT tg_id, SUM(points) AS points FROM events WHERE day >= %s GROUP BY tg_id
                   ) e JOIN users u ON u.tg_id=e.tg_id ORDER BY e.points DESC LIMIT 10""", (s,), fetch="all") or []
    lines = []
    for i, r in enumerate(rows, 1):
        nm = "أنت" if r["tg_id"] == uid else tg.esc(r["name"] or "حافظ")
        medal = ["🥇", "🥈", "🥉"][i - 1] if i <= 3 else f"{i}."
        lines.append(f"{medal} {nm} — {r['points']} نقطة")
    if not lines:
        lines = ["لا نقاط بعد هذا الأسبوع."]
    memorized = max(0, (u.get("next_verse") or 1) - 1)
    kline = "لم تبدأ ختمة"
    if u.get("khatma_start"):
        dd = (today() - u["khatma_start"]).days
        kline = f"يوم {max(0, dd) + 1} من {u.get('khatma_days') or 30}"
    txt = (f"🏆 <b>نقاطك</b>\n"
           f"⭐ النقاط: {u.get('points') or 0}\n"
           f"🔥 السلسلة: {u.get('streak') or 0} يوم (أفضل: {u.get('best') or 0})\n"
           f"📖 حفظت: {memorized} آية من 6236\n"
           f"🎯 للمراجعة: {len(u.get('weak') or [])} آية\n"
           f"🕋 الختمة: {kline}\n\n"
           f"<b>لوحة الصدارة — هذا الأسبوع</b>\n" + "\n".join(lines))
    rows = [[tg.btn("🖼️ بطاقة إنجاز", callback_data="p:card")],
            [tg.btn("🔄 تحديث", callback_data="p:me"), tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


# ---------- الحلقات ----------

def gen_code():
    for _ in range(20):
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        if not db.q("SELECT 1 FROM halaqas WHERE code=%s", (code,), fetch="one"):
            return code
    return secrets.token_hex(3).upper()


async def halaqa_create(chat_id, u, text):
    uid = u["tg_id"]
    if u.get("halaqa"):
        await tg.send_message(chat_id, "أنت في حلقة بالفعل. غادرها أولاً إذا أردت إنشاء غيرها.", main_kb())
        return
    name = text.strip()[:60]
    code = gen_code()
    row = db.q("INSERT INTO halaqas(code, name, owner) VALUES (%s,%s,%s) RETURNING id", (code, name, uid), fetch="one")
    hid = row["id"]
    db.q("INSERT INTO halaqa_members(halaqa, tg_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (hid, uid))
    db.upd_user(uid, halaqa=hid, state=None)
    link = f"https://t.me/{cfg.BOT_USERNAME}?start=h_{code}"
    await tg.send_message(chat_id,
                          f"👥 <b>أنشأت حلقة «{tg.esc(name)}»</b>\n"
                          f"الرمز: <code>{code}</code>\n"
                          f"رابط الدعوة:\n{link}\n\n"
                          f"شارك الرابط مع أهلك وأصدقائك (حتى {cfg.MAX_HALAQA} أعضاء)، ويصلكم تقرير كل خميس بتقدم كل واحد.",
                          main_kb())


async def halaqa_menu(chat_id, uid, mid):
    u = db.get_user(uid)
    hid = u.get("halaqa")
    if not hid:
        txt = ("👥 <b>حلقتي</b>\nاجتمع مع أهلك أو أصدقائك على الحفظ.\n"
               f"حتى {cfg.MAX_HALAQA} أعضاء، ويصلكم تقرير كل خميس بتقدم كل واحد.")
        rows = [[tg.btn("➕ إنشاء حلقة", callback_data="h:new"), tg.btn("🔗 انضم برمز", callback_data="h:join")],
                [tg.btn("📊 ترتيب الحلقات", callback_data="h:rank")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]]
        if mid:
            await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
        else:
            await tg.send_message(chat_id, txt, tg.kb(rows))
        return
    h = db.q("SELECT * FROM halaqas WHERE id=%s", (hid,), fetch="one")
    if not h:
        db.upd_user(uid, halaqa=None)
        await halaqa_menu(chat_id, uid, mid)
        return
    mem = db.q("SELECT m.tg_id, u.name FROM halaqa_members m JOIN users u ON u.tg_id=m.tg_id WHERE m.halaqa=%s ORDER BY m.joined", (hid,), fetch="all") or []
    s = week_start()
    lines = []
    for m in mem:
        ev = db.q("SELECT COALESCE(SUM(points),0) p, COALESCE(SUM(verses),0) v, COUNT(*) d FROM events WHERE tg_id=%s AND day>=%s",
                  (m["tg_id"], s), fetch="one") or {"p": 0, "v": 0, "d": 0}
        nm = "أنت" if m["tg_id"] == uid else tg.esc(m["name"] or "عضو")
        lines.append(f"• {nm}: {ev['p']} نقطة • {ev['v']} آية • {ev['d']} يوم")
    txt = (f"👥 <b>{tg.esc(h['name'])}</b> ({len(mem)}/{cfg.MAX_HALAQA})\n"
           f"الرمز: <code>{h['code']}</code>\n\n"
           f"<b>تقدم هذا الأسبوع</b>\n" + "\n".join(lines))
    rows = [[tg.btn("🏅 تقييم الأعضاء", callback_data="h:comp"), tg.btn("📊 ترتيب الحلقات", callback_data="h:rank")],
            [tg.btn("🔗 رابط الدعوة", callback_data="h:link"), tg.btn("🔄 تحديث", callback_data="h:menu")],
            [tg.btn("🚪 مغادرة", callback_data="h:leave"), tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def halaqa_join(chat_id, uid, code):
    code = (code or "").strip().upper()
    h = db.q("SELECT * FROM halaqas WHERE code=%s", (code,), fetch="one")
    if not h:
        await tg.send_message(chat_id, "❌ ما فيه حلقة بهذا الرمز. تأكد من الرمز وجرّب مرة ثانية.", main_kb())
        return
    u = db.get_user(uid)
    if u.get("halaqa") == h["id"]:
        db.upd_user(uid, state=None)
        await tg.send_message(chat_id, f"أنت عضو في حلقة «{tg.esc(h['name'])}».", main_kb())
        return
    if u.get("halaqa"):
        await tg.send_message(chat_id, "أنت في حلقة أخرى. غادرها أولاً من 👥 حلقتي ثم انضم.", main_kb())
        return
    cnt = db.q("SELECT COUNT(*) AS c FROM halaqa_members WHERE halaqa=%s", (h["id"],), fetch="one")["c"]
    if cnt >= cfg.MAX_HALAQA:
        await tg.send_message(chat_id, "الحلقة مكتملة (10 أعضاء). اطلب من صاحبها يوسّعها أو ينشئ غيرها.", main_kb())
        return
    db.q("INSERT INTO halaqa_members(halaqa, tg_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (h["id"], uid))
    db.upd_user(uid, halaqa=h["id"], state=None)
    await tg.send_message(chat_id, f"✅ انضممت إلى حلقة «{tg.esc(h['name'])}».\nشوف أعضاءها وتقدمهم من 👥 حلقتي.", main_kb())
    if h.get("owner") and h["owner"] != uid:
        try:
            await tg.send_message(h["owner"], f"👥 عضو جديد انضم لحلقتك «{tg.esc(h['name'])}»: {tg.esc(u.get('name') or '')}")
        except Exception:
            pass


# ---------- الإعدادات ----------

async def settings_menu(chat_id, uid, mid):
    u = db.get_user(uid)
    rem = u.get("hifz_rem") or "بدون"
    krem = u.get("khatma_rem") or "بدون"
    txt = (f"⚙️ <b>إعداداتك</b>\n"
           f"📖 ورد الحفظ اليومي: {u.get('per_day') or 5} آيات\n"
           f"🎙️ القارئ: {reciter_name(u)}\n"
           f"⏰ تذكير الورد: {rem}\n"
           f"🕋 تذكير الختمة: {krem}\n"
           f"🗺️ تبدأ الورد من: {tg.esc(qdata.ref(min(u.get('next_verse') or 1, qdata.TOTAL)))}")
    rows = [[tg.btn("📖 عدد الآيات", callback_data="s:perday"), tg.btn("🎙️ القارئ", callback_data="s:rec")],
            [tg.btn("⏰ تذكير الورد", callback_data="s:rem"), tg.btn("📿 أبدأ من سورة", callback_data="s:surah")],
            [tg.btn("🕋 تذكير الختمة", callback_data="k:askrem")],
            [tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


# ---------- المهام الدورية ----------

async def cron_minute():
    """ينادى كل دقيقة: تذكيرات الورد والختمة."""
    hm_now = hm()
    users = db.q("SELECT * FROM users WHERE hifz_rem=%s OR khatma_rem=%s", (hm_now, hm_now), fetch="all") or []
    t = today()
    for u in users:
        try:
            if u.get("hifz_rem") == hm_now and u.get("hifz_last") != t and (u.get("next_verse") or 1) <= qdata.TOTAL:
                await send_day(u["tg_id"], u, header="⏰ <b>حان وقت ورد اليوم</b>")
            if u.get("khatma_rem") == hm_now and u.get("khatma_start") and u.get("khatma_last") != t:
                days = u.get("khatma_days") or 30
                d_idx = (t - u["khatma_start"]).days
                if 0 <= d_idx < days:
                    a, b = qdata.khatma_pages(d_idx, days)
                    await tg.send_message(u["tg_id"],
                                          f"⏰ <b>تذكير الختمة</b>\nاليوم {d_idx + 1} من {days}: صفحات {a}–{b} (الجزء {qdata.juz_of_page(a)}).",
                                          tg.kb([[tg.btn("✅ قرأت اليوم", callback_data="k:done")]]))
        except Exception:
            log.exception("reminder failed for %s", u.get("tg_id"))
    now = now_ad()
    await review_nudge_cron(t, now)
    await gentle_nudge_cron(t, now)


async def review_nudge_cron(t, now):
    """تنبيه مراجعة مرة واحدة يومياً بعد 9 صباحاً لمن عنده آيات مستحقة."""
    try:
        if now.hour < 9:
            return
        key = t.isoformat()
        if db.meta_get("last_review_nudge") == key:
            return
        db.meta_set("last_review_nudge", key)
        rows = db.q("SELECT tg_id, COUNT(*) AS c FROM reviews WHERE due <= %s GROUP BY tg_id",
                    (t,), fetch="all") or []
        for r in rows:
            try:
                await tg.send_message(r["tg_id"],
                                      f"🔁 <b>مراجعة اليوم</b>\nعندك {r['c']} آية مستحقة للمراجعة.\n"
                                      "مراجعة ٥ دقائق تثبّت الحفظ بإذن الله.",
                                      tg.kb([[tg.btn("🔁 ابدأ المراجعة", callback_data="r:now")],
                                             [tg.btn("🏠 القائمة", callback_data="m:menu")]]))
            except Exception:
                log.exception("review nudge failed for %s", r.get("tg_id"))
    except Exception:
        log.exception("review nudge cron failed")


async def gentle_nudge_cron(t, now):
    """رسالة لطيفة عند الساعة 10 صباحاً لمن غاب عن ورده يومين أو أكثر."""
    try:
        if now.hour != 10:
            return
        rows = db.q("SELECT * FROM users WHERE hifz_last IS NOT NULL AND hifz_last <= %s "
                    "AND (nudged IS NULL OR nudged <> %s)",
                    (t - timedelta(days=2), t), fetch="all") or []
        for u in rows:
            try:
                db.upd_user(u["tg_id"], nudged=t)
                days = (t - u["hifz_last"]).days
                nm = tg.esc(u.get("name") or "")
                txt = (f"🌿 <b>مرحباً {nm}</b>\nصار {days} يوم من آخر ورد حفظ.\n"
                       "ما فيها مشكلة، نبدأ خفيف: ٣ آيات بس اليوم تكسر الغيبة.")
                await tg.send_message(u["tg_id"], txt,
                                      tg.kb([[tg.btn("📖 ورد خفيف (٣ آيات)", callback_data="w:light:3")],
                                             [tg.btn("🏠 القائمة", callback_data="m:menu")]]))
            except Exception:
                log.exception("gentle nudge failed for %s", u.get("tg_id"))
    except Exception:
        log.exception("gentle nudge cron failed")


async def weekly_halaqa_reports(force=False):
    """تقرير أسبوعي لكل حلقة كل خميس 20:00."""
    t = today()
    key = t.isoformat()
    if not force:
        if now_ad().weekday() != 3 or now_ad().hour != 20:
            return 0
        if db.meta_get("last_halaqa_report") == key:
            return 0
    halaqas = db.q("SELECT * FROM halaqas", fetch="all") or []
    s = week_start(t)
    sent = 0
    for h in halaqas:
        mem = db.q("SELECT m.tg_id, u.name FROM halaqa_members m JOIN users u ON u.tg_id=m.tg_id WHERE m.halaqa=%s", (h["id"],), fetch="all") or []
        if len(mem) < 2:
            continue
        stats, lines = [], []
        for m in mem:
            ev = db.q("SELECT COALESCE(SUM(points),0) p, COALESCE(SUM(verses),0) v, COALESCE(SUM(khatma),0) k, COUNT(*) d FROM events WHERE tg_id=%s AND day>=%s",
                      (m["tg_id"], s), fetch="one") or {}
            stats.append((ev.get("p", 0), m["tg_id"]))
            lines.append(f"• {tg.esc(m['name'] or 'عضو')}: {ev.get('v', 0)} آية • {ev.get('p', 0)} نقطة • {ev.get('d', 0)} يوم")
        stats.sort(reverse=True)
        top = next((m["name"] for p, i in stats if i == stats[0][1] and p > 0 for m in mem if m["tg_id"] == i), None)
        txt = f"📊 <b>تقرير حلقة «{tg.esc(h['name'])}» الأسبوعي</b>\n" + "\n".join(lines)
        if top:
            txt += f"\n\n🌟 الأكثر اجتهاداً: <b>{tg.esc(top)}</b>"
        mrows = db.q("""SELECT mk.ayah, SUM(mk.cnt) AS total
                        FROM mistakes mk JOIN halaqa_members m ON m.tg_id=mk.tg_id
                        WHERE m.halaqa=%s AND mk.last>=%s AND mk.cnt>0
                        GROUP BY mk.ayah ORDER BY total DESC LIMIT 4""",
                     (h["id"], s), fetch="all") or []
        if mrows:
            txt += "\n\n🔁 <b>أكثر الأخطاء تكراراً</b>\n" + "\n".join(
                f"• {tg.esc(qdata.ref(r['ayah']))} — {int(r['total'])} مرة" for r in mrows)
        for m in mem:
            try:
                await tg.send_message(m["tg_id"], txt)
                sent += 1
            except Exception:
                pass
    db.meta_set("last_halaqa_report", key)
    return sent

# ---------- المراجعة الذكية ----------

def review_on_pass(uid, n):
    r = db.q("SELECT stage FROM reviews WHERE tg_id=%s AND ayah=%s", (uid, n), fetch="one")
    if not r:
        return
    if int(r.get("stage") or 1) >= 2:
        db.q("DELETE FROM reviews WHERE tg_id=%s AND ayah=%s", (uid, n))
    else:
        db.q("UPDATE reviews SET stage=2, due=%s WHERE tg_id=%s AND ayah=%s",
             (today() + timedelta(days=7), uid, n))


def review_on_fail(uid, n):
    db.q("""INSERT INTO reviews(tg_id, ayah, stage, due) VALUES (%s,%s,1,%s)
            ON CONFLICT (tg_id, ayah) DO UPDATE SET stage=1, due=EXCLUDED.due""",
         (uid, n, today() + timedelta(days=3)))


def mistake_on(uid, n, passed):
    if passed:
        db.q("UPDATE mistakes SET cnt=GREATEST(cnt-1, 0) WHERE tg_id=%s AND ayah=%s", (uid, n))
    else:
        db.q("""INSERT INTO mistakes(tg_id, ayah, cnt, last) VALUES (%s,%s,1,%s)
                ON CONFLICT (tg_id, ayah) DO UPDATE SET cnt=mistakes.cnt+1, last=EXCLUDED.last""",
             (uid, n, today()))


async def review_start(chat_id, uid, mid):
    t = today()
    rows = db.q("SELECT ayah FROM reviews WHERE tg_id=%s AND due <= %s ORDER BY due, ayah LIMIT 5",
                (uid, t), fetch="all") or []
    if not rows:
        txt = ("✅ <b>ما عليك مراجعة اليوم</b>\n"
               "ما عندك آيات مستحقة للمراجعة. كل ما يتعثر فيه تسميعك يرجع لك هنا تلقائياً.")
        kb = tg.kb([[tg.btn("🎯 تسميع", callback_data="t:0")], [tg.btn("🏠 القائمة", callback_data="m:menu")]])
        if mid:
            await tg.edit_message(chat_id, mid, txt, kb)
        else:
            await tg.send_message(chat_id, txt, kb)
        return
    q = [r["ayah"] for r in rows]
    sdata = {"q": q, "i": 0, "pass": 0, "rev": True}
    await t_show(chat_id, uid, sdata, mid)


def week_stats(uid):
    s = week_start()
    ev = db.q("SELECT COALESCE(SUM(points),0) AS p, COALESCE(SUM(verses),0) AS v, COUNT(*) AS d "
              "FROM events WHERE tg_id=%s AND day>=%s", (uid, s), fetch="one") or {}
    return int(ev.get("p") or 0), int(ev.get("v") or 0), int(ev.get("d") or 0)


# ---------- رفيق الحفظ ----------

def gen_pair_code():
    for _ in range(20):
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        if not db.q("SELECT 1 FROM pair_codes WHERE code=%s", (code,), fetch="one"):
            return code
    return secrets.token_hex(3).upper()


async def pair_menu(chat_id, uid, mid):
    u = db.get_user(uid)
    pid = u.get("partner")
    if pid:
        p = db.get_user(pid)
        mp, mv, md = week_stats(uid)
        pp, pv, pd_ = week_stats(pid)
        pn = tg.esc((p or {}).get("name") or "رفيقك")
        if mp > pp:
            verdict = "🌟 أنت متقدم هذا الأسبوع — استمر!"
        elif pp > mp:
            verdict = f"💪 {pn} متقدم عليك — سبقه بالخير!"
        else:
            verdict = "🤝 متعادلون! شدوا بعض."
        txt = (f"🤝 <b>رفيق الحفظ</b>\n"
               f"رفيقك: <b>{pn}</b>\n\n"
               f"<b>تقدمكم هذا الأسبوع</b>\n"
               f"• أنت: {mp} نقطة • {mv} آية • {md} يوم\n"
               f"• {pn}: {pp} نقطة • {pv} آية • {pd_} يوم\n\n"
               f"{verdict}")
        rows = [[tg.btn("👏 شجّعه", callback_data="p:cheer")],
                [tg.btn("🔄 تحديث", callback_data="p:pair"), tg.btn("❌ فك الارتباط", callback_data="p:unpair")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]]
    else:
        txt = ("🤝 <b>رفيق الحفظ</b>\n"
               "اربط نفسك بصديق أو أخ أو زوجة، وتشوفون تقدم بعض كل أسبوع، وتشجعون بعض.\n\n"
               "• 🔗 أرسل رابط دعوة لرفيقك\n"
               "• ⌨️ أو أدخل رمز رفيقك")
        rows = [[tg.btn("🔗 رابط دعوة رفيق", callback_data="p:invite"),
                 tg.btn("⌨️ أدخل رمز رفيق", callback_data="p:code")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def pair_invite(chat_id, u, mid):
    uid = u["tg_id"]
    if u.get("partner"):
        await pair_menu(chat_id, uid, mid)
        return
    code = gen_pair_code()
    db.q("DELETE FROM pair_codes WHERE tg_id=%s", (uid,))
    db.q("INSERT INTO pair_codes(code, tg_id) VALUES (%s,%s)", (code, uid))
    link = f"https://t.me/{cfg.BOT_USERNAME}?start=p_{code}"
    txt = (f"🔗 <b>دعوة رفيق الحفظ</b>\n"
           f"أرسل هذا الرابط لصديقك:\n{link}\n\n"
           f"أو أرسل له الرمز: <code>{code}</code>\n"
           "فإذا فتحه أو أدخله، صرتما رفيقين تلقائياً.")
    rows = [[tg.btn("🔄 رمز جديد", callback_data="p:invite"), tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def pair_accept(chat_id, uid, code):
    code = (code or "").strip().upper()
    row = db.q("SELECT tg_id FROM pair_codes WHERE code=%s", (code,), fetch="one")
    if not row:
        db.upd_user(uid, state=None)
        await tg.send_message(chat_id, "❌ ما لقيت رمز رفيق بهذا الرمز. تأكد منه وجرّب مرة ثانية.", main_kb())
        return
    owner = row["tg_id"]
    u = db.get_user(uid)
    db.upd_user(uid, state=None)
    if owner == uid:
        await tg.send_message(chat_id, "هذا رمزك أنت! أرسله لرفيقك وهو يدخله عند نفسه.", main_kb())
        return
    other = db.get_user(owner)
    if u.get("partner") == owner:
        await tg.send_message(chat_id, "أنتما رفيقان بالفعل 🤝", main_kb())
        return
    if u.get("partner"):
        await tg.send_message(chat_id, "أنت مرتبط برفيق حالياً. افك الارتباط أولاً من 🤝 رفيق الحفظ.", main_kb())
        return
    if other.get("partner"):
        await tg.send_message(chat_id, "صاحب الرمز مرتبط برفيق حالياً، ما نقدر نربطك به.", main_kb())
        return
    db.upd_user(uid, partner=owner)
    db.upd_user(owner, partner=uid)
    db.q("DELETE FROM pair_codes WHERE code=%s OR tg_id IN (%s, %s)", (code, uid, owner))
    my = u.get("name") or "رفيقك"
    oth = other.get("name") or "رفيقك"
    await tg.send_message(chat_id,
                          f"🤝 <b>تم!</b> صرت أنت و{tg.esc(oth)} رفيقَي حفظ.\n"
                          "تابعوا تقدمكم من 🤝 رفيق الحفظ وشجعوا بعض.",
                          tg.kb([[tg.btn("🤝 رفيقي", callback_data="p:pair")],
                                 [tg.btn("🏠 القائمة", callback_data="m:menu")]]))
    try:
        await tg.send_message(owner,
                              f"🤝 <b>{tg.esc(my)}</b> قبل دعوتك وصار رفيق الحفظ معك!\n"
                              "تابعوا تقدمكم وشجعوا بعض.",
                              tg.kb([[tg.btn("🤝 رفيقي", callback_data="p:pair")]]))
    except Exception:
        log.exception("pair notify failed")


async def pair_cheer(chat_id, u):
    pid = u.get("partner")
    if not pid:
        await tg.send_message(chat_id, "ما عندك رفيق حفظ بعد. اربط واحد من 🤝 رفيق الحفظ.",
                              tg.kb([[tg.btn("🤝 رفيق الحفظ", callback_data="p:pair")]]))
        return
    p = db.get_user(pid)
    pname = (p or {}).get("name") or ""
    try:
        await tg.send_message(pid,
                              f"👏 <b>تشجيع من رفيقك</b>\n{tg.esc(u.get('name') or 'رفيقك')} يقول لك: أحسنت! استمر على وردك 🌿",
                              tg.kb([[tg.btn("👏 شجّعه بالمثل", callback_data="p:cheer")]]))
    except Exception:
        log.exception("pair cheer failed")
    to_txt = f" إلى {tg.esc(pname)}" if pname else ""
    await tg.send_message(chat_id, f"✅ وصّلنا تشجيعك{to_txt}.", main_kb())


async def pair_unpair(chat_id, u, mid):
    uid = u["tg_id"]
    pid = u.get("partner")
    db.upd_user(uid, partner=None)
    if pid:
        db.upd_user(pid, partner=None)
        try:
            await tg.send_message(pid,
                                  f"فك {tg.esc(u.get('name') or 'رفيقك')} ارتباط رفيق الحفظ. "
                                  "تقدر تربط رفيقاً جديداً من 🤝 رفيق الحفظ.",
                                  tg.kb([[tg.btn("🤝 رفيق الحفظ", callback_data="p:pair")]]))
        except Exception:
            log.exception("unpair notify failed")
    await pair_menu(chat_id, uid, mid)


# ---------- بطاقة الإنجاز والقارئ ----------

async def send_card(chat_id, uid):
    u = db.get_user(uid)
    if cardmod is None:
        await tg.send_message(chat_id, "ما قدرت أجهز البطاقة الآن، جرّب بعد شوي.", main_kb())
        return
    try:
        png = cardmod.make_card(u)
    except Exception:
        log.exception("card build failed")
        await tg.send_message(chat_id, "ما قدرت أجهز البطاقة الآن، جرّب بعد شوي.", main_kb())
        return
    await tg.send_chat_action(chat_id, "upload_photo")
    await tg.send_photo_bytes(chat_id, png,
                              caption=f"🖼️ بطاقة إنجاز {tg.esc(u.get('name') or '')}\nشاركها مع أهلك وأصدقائك 🌿",
                              reply_markup=main_kb())


async def reciter_menu(chat_id, u, mid):
    cur = reciter_key(u)
    rows = []
    for k, n in cfg.RECITERS.items():
        mark = "✅ " if k == cur else ""
        rows.append([tg.btn(f"{mark}🎙️ {n}", callback_data=f"s:rec:{k}")])
    rows.append([tg.btn("🏠 رجوع", callback_data="s:menu")])
    txt = "🎙️ <b>اختر القارئ</b>\nيُستخدم في تلاوة الورد والآيات."
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


# ---------- تقييم الحلقة وترتيب الحلقات ----------

async def halaqa_comp(chat_id, uid, mid):
    u = db.get_user(uid)
    hid = u.get("halaqa")
    if not hid:
        await halaqa_menu(chat_id, uid, mid)
        return
    h = db.q("SELECT * FROM halaqas WHERE id=%s", (hid,), fetch="one")
    if not h:
        db.upd_user(uid, halaqa=None)
        await halaqa_menu(chat_id, uid, mid)
        return
    mem = db.q("SELECT m.tg_id, u.name FROM halaqa_members m JOIN users u ON u.tg_id=m.tg_id WHERE m.halaqa=%s",
               (hid,), fetch="all") or []
    stats = []
    for m in mem:
        p, v, d = week_stats(m["tg_id"])
        stats.append((p, v, d, m))
    stats.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    lines = []
    for i, (p, v, d, m) in enumerate(stats, 1):
        nm = "أنت" if m["tg_id"] == uid else tg.esc(m["name"] or "عضو")
        medal = ["🥇", "🥈", "🥉"][i - 1] if i <= 3 else f"{i}."
        lines.append(f"{medal} {nm} — {p} نقطة • {v} آية • {d} يوم")
    txt = f"🏅 <b>تقييم أعضاء «{tg.esc(h['name'])}» — هذا الأسبوع</b>\n" + "\n".join(lines)
    if stats and stats[0][0] > 0:
        top = stats[0][3]
        tn = "أنت" if top["tg_id"] == uid else tg.esc(top["name"] or "عضو")
        txt += f"\n\n🌟 نجم الأسبوع: <b>{tn}</b>"
    rows = [[tg.btn("🔄 تحديث", callback_data="h:comp"), tg.btn("👥 الحلقة", callback_data="h:menu")],
            [tg.btn("🏠 القائمة", callback_data="m:menu")]]
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt, tg.kb(rows))


async def halaqa_rank(chat_id, uid, mid):
    u = db.get_user(uid)
    s = week_start()
    rows = db.q("""SELECT h.id, h.name, COALESCE(SUM(e.points),0) AS pts, COUNT(DISTINCT m.tg_id) AS mem
                   FROM halaqas h JOIN halaqa_members m ON m.halaqa=h.id
                   LEFT JOIN events e ON e.tg_id=m.tg_id AND e.day>=%s
                   GROUP BY h.id, h.name ORDER BY pts DESC, mem DESC""", (s,), fetch="all") or []
    if not rows:
        txt = ("📊 <b>ترتيب الحلقات</b>\n"
               "ما فيه حلقات بعد هذا الأسبوع. أنشئ حلقة وادعُ أهلك وأصدقاءك!")
    else:
        lines = []
        for i, r in enumerate(rows[:10], 1):
            medal = ["🥇", "🥈", "🥉"][i - 1] if i <= 3 else f"{i}."
            lines.append(f"{medal} {tg.esc(r['name'] or 'حلقة')} — {int(r['pts'])} نقطة • {int(r['mem'])} أعضاء")
        txt = "📊 <b>ترتيب الحلقات هذا الأسبوع</b>\n" + "\n".join(lines)
        own = next((i for i, r in enumerate(rows, 1) if r["id"] == u.get("halaqa")), None)
        if own:
            if own > 10:
                r = rows[own - 1]
                txt += f"\n\n👥 حلقتك: {tg.esc(r['name'] or '')} — المرتبة {own} ({int(r['pts'])} نقطة)"
            else:
                txt += f"\n\n👥 حلقتك في المرتبة {own}"
        txt += f"\nمن أصل {len(rows)} حلقة"
    kb = tg.kb([[tg.btn("🔄 تحديث", callback_data="h:rank"), tg.btn("👥 حلقتي", callback_data="h:menu")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]])
    if mid:
        await tg.edit_message(chat_id, mid, txt, kb)
    else:
        await tg.send_message(chat_id, txt, kb)

# ---------- الدردشة والذاكرة ----------

CHAT_SYSTEM = (
    "أنت «رفيق القرآن»، رفيق لطيف في بوت «رفيق القرآن» (من Creative Media) يساعد الناس على حفظ القرآن وتلاوته وفهمه.\n"
    "أجب بالعربية الفصحى المبسطة، بلطف واختصار (عادة ٢-٥ أسطر، وأكثر إن طلب شرحاً). خاطبه باسمه إن عرفته.\n"
    "استعن ببيانات صاحبه أدناه لتكون إجابتك شخصية (ورده، سلسلته، ذاكرتك عنه).\n"
    "قواعد:\n"
    "١) لا تخترع نص آية ولا حديثاً؛ اعتمد النص المرفق إن وُجد، وإن لم تكن متأكداً فقل ذلك واسأله عن السورة ورقم الآية.\n"
    "٢) في المسائل الفقهية الدقيقة أو الخلافية لا تصدر فتوى؛ اشرح ما تيسر وانصحه بسؤال أهل العلم.\n"
    "٣) شجّعه ولا توبّخه، ولا تستخدم Markdown ولا رموز تنسيق كثيرة.\n"
    "٤) لا تقل إنك ذكاء اصطناعي ولا تذكر Google؛ أنت رفيق القرآن.\n"
    "٥) إن خرج الحديث عن القرآن والتدبر والتطبيق أجب باختصار وأعده بلطف إلى القرآن."
)


def chat_kb():
    return tg.kb([
        [tg.btn("🧠 ذاكرتي", callback_data="c:mem"), tg.btn("🔄 محادثة جديدة", callback_data="c:new")],
        [tg.btn("🏠 القائمة", callback_data="m:menu")],
    ])


_AYAH_KURSI = 262


def _ayah_by(sn, idx):
    if not (1 <= sn <= 114) or idx < 1:
        return None
    ay = qdata.SURAHS[sn - 1]["ay"]
    if idx <= len(ay):
        return ay[idx - 1]["n"]
    return None


def find_ayah_refs(text):
    """أرقام آيات عالمية مذكورة في النص (سورة + رقم، أو سورة:آية، أو آية الكرسي)."""
    out = []
    t = text or ""
    tn = qdata.normalize(t)
    if "ايه الكرسي" in tn or "اية الكرسي" in tn:
        out.append(_AYAH_KURSI)
    for m in re.finditer(r"(\d{1,3})\s*[:：]\s*(\d{1,3})", t):
        n = _ayah_by(int(m.group(1)), int(m.group(2)))
        if n and n not in out:
            out.append(n)
    words = tn.split()
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
    for i in range(len(words)):
        found = False
        for wlen in (2, 1):
            if i + wlen > len(words):
                continue
            sn = qdata.surah_start_by_name(" ".join(words[i:i + wlen]))
            if not sn:
                continue
            idx = None
            for w in words[i + wlen:i + wlen + 3]:
                wd = w.translate(trans)
                if wd.isdigit():
                    idx = int(wd)
                    break
            if idx:
                n = _ayah_by(sn, idx)
                if n and n not in out:
                    out.append(n)
            found = True
            break
        if found:
            continue
    return out[:6]


def _user_context(u):
    lines = []
    if u.get("name"):
        lines.append(f"اسمه في تلغرام: {u['name']}")
    lines.append(f"سلسلة أيامه: {u.get('streak') or 0}، نقاطه: {u.get('points') or 0}")
    nv = u.get("next_verse") or 1
    if nv <= qdata.TOTAL:
        nums = day_nums(u)
        if nums:
            refs = "، ".join(qdata.ref(n) for n in nums[:5])
            lines.append(f"ورده اليوم ({len(nums)} آيات): {refs}")
    weak = [n for n in (u.get("weak") or [])[-5:] if n in qdata.BY_NUM]
    if weak:
        lines.append("آياته الضعيفة: " + "، ".join(qdata.ref(n) for n in weak))
    if u.get("per_day"):
        lines.append(f"عدد آيات ورده اليومي: {u['per_day']}")
    if u.get("hifz_rem"):
        lines.append(f"وقت تذكير الورد: {u['hifz_rem']}")
    if u.get("khatma_start") and u.get("khatma_days"):
        d = (today() - u["khatma_start"]).days
        if 0 <= d < u["khatma_days"]:
            lines.append(f"ختمته: اليوم {d + 1} من {u['khatma_days']}")
    if u.get("halaqa"):
        h = db.q("SELECT name FROM halaqas WHERE id=%s", (u["halaqa"],), fetch="one")
        if h:
            lines.append("في حلقة: " + (h.get("name") or ""))
    mem = db.mem_list(u["tg_id"])
    if mem:
        lines.append("ما تعرفه عنه من الذاكرة:")
        for m in mem[:25]:
            lines.append(f"- {m['k']}: {m['v']}")
    return "\n".join(lines)


async def _chat_system(u, text):
    parts = [_user_context(u)]
    refs = find_ayah_refs(text)
    if refs:
        lines = ["آيات وردت في سؤال المستخدم (بالرسم العثماني، اعتمد نصها):"]
        for n in refs[:6]:
            a = qdata.BY_NUM[n]
            lines.append(f"﴿سورة {qdata.short_surah(a['s'])} — آية {a['i']}﴾ {a['t']}")
        for n in refs[:2]:
            try:
                tf = await ai.tafsir_of(n)
            except Exception:
                tf = None
            if tf:
                lines.append(f"التفسير الميسر ({qdata.ref(n)}): {tf[:700]}")
        parts.append("\n".join(lines))
    return CHAT_SYSTEM + "\n\nبيانات صاحبه:\n" + "\n".join(parts)


async def chat_answer(chat_id, u, text):
    uid = u["tg_id"]
    sys = await _chat_system(u, text)
    history = db.chat_recent(uid, 12)
    msgs = [{"role": m["role"], "text": m["text"]} for m in history]
    msgs.append({"role": "user", "text": text})
    await tg.send_chat_action(chat_id, "typing")
    reply = await ai.chat(msgs, sys)
    if not reply:
        await tg.send_message(chat_id, "🤲 ما قدرت أجاوبك الحين، جرّب مرة ثانية بعد شوي.", chat_kb())
        return
    reply = reply.strip()[:3500]
    db.chat_add(uid, "user", text[:2000])
    db.chat_add(uid, "assistant", reply)
    await tg.send_message(chat_id, tg.esc(reply), chat_kb())
    asyncio.create_task(memory_update(uid, text, reply))


async def chat_voice_answer(chat_id, u, voice):
    uid = u["tg_id"]
    await tg.send_chat_action(chat_id, "typing")
    audio, mime = await tg.download_file(voice.get("file_id"))
    if not audio:
        await tg.send_message(chat_id, "ما وصلني الصوت، أعد إرساله.")
        return
    sys = await _chat_system(u, "")
    history = db.chat_recent(uid, 12)
    msgs = [{"role": m["role"], "text": m["text"]} for m in history]
    reply = await ai.chat(msgs, sys, audio=audio, mime=mime)
    if not reply:
        await tg.send_message(chat_id, "🎙️ وصلني الصوت لكن ما قدرت أرد الحين، جرّب مرة ثانية أو اكتب سؤالك.", chat_kb())
        return
    reply = reply.strip()[:3500]
    db.chat_add(uid, "user", "🎙️ (رسالة صوتية)")
    db.chat_add(uid, "assistant", reply)
    await tg.send_message(chat_id, tg.esc(reply), chat_kb())


async def memory_update(uid, user_text, reply):
    try:
        existing = db.mem_list(uid)
        res = await ai.extract_memories(user_text[:800], reply, existing)
        if not isinstance(res, dict):
            return
        for it in (res.get("save") or [])[:3]:
            if isinstance(it, dict):
                k = str(it.get("k") or "").strip()
                v = str(it.get("v") or "").strip()
                if k and len(v) >= 2:
                    db.mem_set(uid, k, v)
        for k in (res.get("forget") or [])[:5]:
            if isinstance(k, str) and k.strip():
                db.mem_del(uid, k.strip())
    except Exception:
        log.exception("memory_update failed")


async def chats_start(chat_id, u, mid=None):
    txt = ("💬 <b>اسأل رفيق</b>\n\n"
           "اكتب أي سؤال وأجاوبك: معنى آية، تدبر، كيف أحفظ، خطتي اليوم، أو أي شيء يخص وردك.\n"
           "وتقدر ترسل صوتك وأفهمك وأجاوبك.\n\n"
           "وأنا أتذكر ما تحبه عنك (قارئك المفضل، وقت حفظك، هدفك) وأستعمله في متابعتك.")
    kb = tg.kb([[tg.btn("🧠 ذاكرتي", callback_data="c:mem"),
                 tg.btn("🔄 محادثة جديدة", callback_data="c:new")],
                [tg.btn("🏠 القائمة", callback_data="m:menu")]])
    if mid:
        await tg.edit_message(chat_id, mid, txt, kb)
    else:
        await tg.send_message(chat_id, txt, kb)


async def memory_menu(chat_id, uid, mid):
    mem = db.mem_list(uid)
    if mem:
        lines = ["🧠 <b>ذاكرتي عنك</b>", ""]
        for m in mem[:30]:
            lines.append(f"• <b>{tg.esc(m['k'])}</b>: {tg.esc(m['v'])}")
        lines.append("")
        lines.append("تقدر تقول لي في الدردشة «انسى كذا» أو تمسحها كلها.")
        txt = "\n".join(lines)
    else:
        txt = ("🧠 <b>ذاكرتي عنك</b>\n\n"
               "لسه ما أعرف شيء عنك. قول لي في الدردشة: اسمك، قارئك المفضل، وقت تحب تحفظ فيه.")
    rows = []
    if mem:
        rows.append([tg.btn("🧹 امسح كل ذاكرتي", callback_data="c:forget")])
    rows.append([tg.btn("💬 اسأل رفيق", callback_data="c:start"), tg.btn("🏠 القائمة", callback_data="m:menu")])
    if mid:
        await tg.edit_message(chat_id, mid, txt[:4000], tg.kb(rows))
    else:
        await tg.send_message(chat_id, txt[:4000], tg.kb(rows))
