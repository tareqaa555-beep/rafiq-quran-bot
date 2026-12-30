"""بوت رفيق القرآن: الورد اليومي، التسميع الصوتي، التفسير، الختمة، النقاط، الحلقات."""
import difflib
import logging
import random
import secrets
from datetime import date, datetime, timedelta, timezone

import ai
import config as cfg
import db
import qdata
import tg

log = logging.getLogger("rafiq.bot")
ADEN = timezone(timedelta(hours=3))
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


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
        [tg.btn("💡 تفسير وتدبر", callback_data="f:day"), tg.btn("🕋 ختمة", callback_data="k:day")],
        [tg.btn("🏆 نقاطي", callback_data="p:me"), tg.btn("👥 حلقتي", callback_data="h:menu")],
        [tg.btn("⚙️ الإعدادات", callback_data="s:menu")],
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
        await send_welcome(chat_id, u)
        return
    if text in ("/menu", "/help", "/start@"):
        await tg.send_message(chat_id, main_text(u), main_kb())
        return
    if text == "/id":
        await tg.send_message(chat_id, f"معرّفك: <code>{uid}</code>")
        return

    state = u.get("state")
    sdata = u.get("sdata") or {}

    if voice:
        if state == "tasmi":
            await tasmi_voice(chat_id, u, voice, sdata)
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
    else:
        await tg.send_message(chat_id, main_text(u), main_kb())


async def send_welcome(chat_id, u):
    new = not (u.get("hifz_rem") or u.get("khatma_start"))
    txt = ("🕌 <b>رفيق القرآن</b>\n"
           "خويّك في حفظ كتاب الله وتلاوته.\n\n"
           "• 📖 <b>ورد اليوم</b>: آيات قليلة تحفظها كل يوم مع صوت القارئ.\n"
           "• 🎯 <b>تسميع</b>: أرسل تلاوتك صوتاً ونصححها لك.\n"
           "• 💡 <b>تفسير وتدبر</b>: معنى آية اليوم والتفسير الميسر.\n"
           "• 🕋 <b>ختمة</b>: جدول 30 أو 60 يوماً.\n"
           "• 🏆 <b>نقاط</b> وسلسلة أيام ولوحة صدارة.\n"
           "• 👥 <b>حلقة</b>: اجتمعوا معاً وتصلكم تقارير التقدم.\n")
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
        # --- الورد
        if data == "w:day":
            await ask_plan(chat_id, u, mid)
            return
        if data.startswith("w:pd:"):
            n = int(data.split(":")[2])
            db.upd_user(uid, per_day=n)
            u["per_day"] = n
            sdata = u.get("sdata") or {}
            if sdata.get("onboard"):
                await ask_reminder(chat_id, mid, "hifz")
            else:
                await tg.edit_message(chat_id, mid, day_text(u), day_kb(day_nums(u)))
            return
        if data.startswith("w:rem:"):
            val = data.split(":", 2)[2]
            db.upd_user(uid, hifz_rem=None if val == "off" else val)
            u["hifz_rem"] = None if val == "off" else val
            db.upd_user(uid, state=None, sdata={})
            await tg.edit_message(chat_id, mid, day_text(u), day_kb(day_nums(u)))
            return
        if data == "w:audio":
            nums = day_nums(u)
            await tg.send_chat_action(chat_id, "upload_audio")
            for n in nums[:10]:
                a = qdata.BY_NUM[n]
                await tg.send_audio(chat_id, cfg.AUDIO_URL.format(n=n),
                                    caption=f"سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']} • {cfg.RECITER_NAME}")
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
            await tg.send_audio(chat_id, cfg.AUDIO_URL.format(n=n),
                                caption=f"سورة {tg.esc(qdata.short_surah(a['s']))} — آية {a['i']} • {cfg.RECITER_NAME}")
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
        # --- الحلقة
        if data == "h:menu":
            await halaqa_menu(chat_id, uid, mid)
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
        # --- الإعدادات
        if data == "s:menu":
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
    txt = day_text(u)
    if mid:
        await tg.edit_message(chat_id, mid, txt, day_kb(day_nums(u)))
    else:
        await tg.send_message(chat_id, txt, day_kb(day_nums(u)))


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
    await tg.send_message(chat_id, day_text(u), day_kb(day_nums(u)))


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
    txt = (f"🎯 <b>تسميع</b> ({i + 1} من {len(q)})\n"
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
    db.upd_user(uid, state=None, sdata={})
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
    if mid:
        await tg.edit_message(chat_id, mid, txt, tg.kb([[tg.btn("🔄 تحديث", callback_data="p:me"), tg.btn("🏠 القائمة", callback_data="m:menu")]]))
    else:
        await tg.send_message(chat_id, txt, tg.kb([[tg.btn("🏠 القائمة", callback_data="m:menu")]]))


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
    rows = [[tg.btn("🔗 رابط الدعوة", callback_data="h:link")],
            [tg.btn("🔄 تحديث", callback_data="h:menu"), tg.btn("🚪 مغادرة", callback_data="h:leave")],
            [tg.btn("🏠 القائمة", callback_data="m:menu")]]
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
           f"⏰ تذكير الورد: {rem}\n"
           f"🕋 تذكير الختمة: {krem}\n"
           f"🗺️ تبدأ الورد من: {tg.esc(qdata.ref(min(u.get('next_verse') or 1, qdata.TOTAL)))}")
    rows = [[tg.btn("📖 عدد الآيات", callback_data="s:perday"), tg.btn("⏰ تذكير الورد", callback_data="s:rem")],
            [tg.btn("📿 أبدأ من سورة", callback_data="s:surah"), tg.btn("🕋 تذكير الختمة", callback_data="k:askrem")],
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
                txt = day_text(u, header="⏰ <b>حان وقت ورد اليوم</b>")
                await tg.send_message(u["tg_id"], txt, day_kb(day_nums(u)))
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
        for m in mem:
            try:
                await tg.send_message(m["tg_id"], txt)
                sent += 1
            except Exception:
                pass
    db.meta_set("last_halaqa_report", key)
    return sent
