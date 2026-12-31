"""رفيق القرآن — FastAPI + webhook تلغرام + مهام دورية."""
import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

import bot
import config as cfg
import db
import tg

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("rafiq.app")

COMMANDS = [
    ("start", "ابدأ"),
    ("menu", "القائمة الرئيسية"),
    ("help", "المساعدة"),
    ("id", "معرّف حسابك"),
    ("chat", "💬 اسأل رفيق"),
    ("memory", "🧠 ذاكرتي"),
]

_poll_task = None
_cron_task = None


async def polling_loop():
    offset = 0
    await tg.delete_webhook()
    while True:
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.get(f"{tg.API}/getUpdates", params={"offset": offset, "timeout": 25})
                j = r.json()
            for upd in j.get("result") or []:
                offset = max(offset, int(upd.get("update_id", 0)) + 1)
                asyncio.create_task(bot.handle_update(upd))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("polling error: %s", e)
            await asyncio.sleep(3)


async def cron_loop():
    last_report_day = None
    while True:
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                c  # noqa
            await bot.cron_minute()
            if last_report_day != bot.today().isoformat():
                sent = await bot.weekly_halaqa_reports()
                if sent:
                    log.info("weekly halaqa reports sent: %s", sent)
                    last_report_day = bot.today().isoformat()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("cron loop failed")
        await asyncio.sleep(45)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _poll_task, _cron_task
    try:
        db.init()
        log.info("db ready; quran ayahs=%s", bot.qdata.TOTAL)
    except Exception:
        log.exception("db.init failed")
    try:
        if cfg.TG_DRY or not cfg.BOT_TOKEN:
            log.info("TG_DRY / no BOT_TOKEN; skipping Telegram setup")
        else:
            me = await tg.get_me()
            uname = ((me or {}).get("result") or {}).get("username")
            if uname:
                cfg.BOT_USERNAME = uname
                log.info("bot username: %s", uname)
            await tg.set_commands(COMMANDS)
            if cfg.MODE == "webhook" and cfg.WEBHOOK_BASE:
                r = await tg.set_webhook(f"{cfg.WEBHOOK_BASE}/telegram/webhook", cfg.WEBHOOK_SECRET)
                log.info("setWebhook: %s", str(r)[:200])
            else:
                _poll_task = asyncio.create_task(polling_loop())
                log.info("polling started")
    except Exception:
        log.exception("telegram setup failed")
    _cron_task = asyncio.create_task(cron_loop())
    yield
    for t in (_poll_task, _cron_task):
        if t:
            t.cancel()


app = FastAPI(title="رفيق القرآن", lifespan=lifespan)


@app.get("/")
async def root():
    return HTMLResponse(
        "<html dir='rtl'><head><meta charset='utf-8'><title>رفيق القرآن</title></head>"
        "<body style='font-family:sans-serif;text-align:center;padding:40px'>"
        "<h1>رفيق القرآن</h1><p>بوت تلغرام للحفظ والمراجعة.</p>"
        f"<p><a href='https://t.me/{cfg.BOT_USERNAME}'>افتح البوت في تلغرام</a></p></body></html>")


@app.get("/health")
async def health():
    return {"ok": True, "ayahs": bot.qdata.TOTAL, "bot": cfg.BOT_USERNAME}


@app.get("/cron")
async def cron(key: str = "", what: str = "minute"):
    if cfg.CRON_KEY and key != cfg.CRON_KEY:
        return JSONResponse({"ok": False}, status_code=403)
    if what == "weekly":
        n = await bot.weekly_halaqa_reports(force=True)
        return {"ok": True, "sent": n}
    await bot.cron_minute()
    return {"ok": True}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if cfg.WEBHOOK_SECRET:
        got = request.headers.get("x-telegram-bot-api-secret-token", "")
        if got != cfg.WEBHOOK_SECRET:
            return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    try:
        upd = await request.json()
    except Exception:
        return JSONResponse({"ok": False}, status_code=400)
    asyncio.create_task(bot.handle_update(upd))
    return {"ok": True}
