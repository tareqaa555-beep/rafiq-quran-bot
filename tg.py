import json
import logging

import httpx

import config as cfg

log = logging.getLogger("rafiq.tg")
API = f"https://api.telegram.org/bot{cfg.BOT_TOKEN}"


def esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def api(method, data=None, files=None, timeout=60):
    data = data or {}
    if cfg.TG_DRY or not cfg.BOT_TOKEN:
        print("TG_DRY", method, str(data)[:500], "files" if files else "")
        if method in ("sendMessage", "editMessageText"):
            return {"ok": True, "result": {"message_id": 1, "chat": {"id": data.get("chat_id", 0)}}}
        if method == "getMe":
            return {"ok": True, "result": {"id": 1, "username": cfg.BOT_USERNAME or "rafiq_test_bot"}}
        return {"ok": True, "result": {}}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            if files:
                r = await c.post(f"{API}/{method}", data=data, files=files)
            else:
                r = await c.post(f"{API}/{method}", json=data)
            j = r.json()
            if not j.get("ok"):
                log.warning("TG %s failed: %s", method, str(j)[:400])
            return j
    except Exception as e:
        log.exception("TG %s error", method)
        return {"ok": False, "description": str(e)}


def _mk(markup):
    if not markup:
        return None
    if isinstance(markup, str):
        return markup
    return json.dumps(markup, ensure_ascii=False)


def btn(text, **kwargs):
    return {"text": text, **kwargs}


def kb(rows):
    return {"inline_keyboard": rows}


def rm(rows):
    return {"keyboard": [[{"text": t} for t in r] for r in rows], "resize_keyboard": True}


def remove_kb():
    return {"remove_keyboard": True}


async def send_message(chat_id, text, reply_markup=None, parse_mode="HTML", preview=False):
    data = {"chat_id": chat_id, "text": (text or "")[:4096], "parse_mode": parse_mode,
            "disable_web_page_preview": not preview}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    return await api("sendMessage", data)


async def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
    data = {"chat_id": chat_id, "message_id": message_id, "text": (text or "")[:4096],
            "parse_mode": parse_mode, "disable_web_page_preview": True}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    res = await api("editMessageText", data)
    if isinstance(res, dict) and not res.get("ok"):
        desc = str(res.get("description") or res.get("error") or "").lower()
        if "not modified" not in desc:
            # رسالة الصورة لا يمكن تحويل نصها إلى نص عادي: نرسل رسالة جديدة بدلاً منها
            return await send_message(chat_id, text, reply_markup, parse_mode)
    return res


async def delete_message(chat_id, message_id):
    return await api("deleteMessage", {"chat_id": chat_id, "message_id": message_id})


async def answer_cb(cb_id, text="", alert=False):
    return await api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:200], "show_alert": alert})


async def send_audio(chat_id, audio_url, caption="", reply_markup=None):
    data = {"chat_id": chat_id, "audio": audio_url, "caption": caption[:1024], "parse_mode": "HTML"}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    return await api("sendAudio", data, timeout=90)


async def send_photo(chat_id, photo_url, caption="", reply_markup=None):
    data = {"chat_id": chat_id, "photo": photo_url, "caption": (caption or "")[:1024],
            "parse_mode": "HTML"}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    return await api("sendPhoto", data, timeout=90)


async def send_photo_bytes(chat_id, png, caption="", reply_markup=None, filename="card.png"):
    data = {"chat_id": chat_id, "caption": (caption or "")[:1024], "parse_mode": "HTML"}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    files = {"photo": (filename, png, "image/png")}
    return await api("sendPhoto", data, files=files, timeout=120)


async def send_chat_action(chat_id, action="typing"):
    return await api("sendChatAction", {"chat_id": chat_id, "action": action})


async def get_me():
    return await api("getMe")


async def set_webhook(url, secret):
    return await api("setWebhook", {"url": url, "secret_token": secret,
                                    "allowed_updates": ["message", "callback_query"]})


async def delete_webhook():
    return await api("deleteWebhook", {"drop_pending_updates": False})


async def set_commands(cmds):
    return await api("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in cmds]})


async def download_file(file_id):
    """Download a Telegram file by id. Returns (bytes, mime) or (None, None)."""
    if cfg.TG_DRY or not cfg.BOT_TOKEN:
        return None, None
    try:
        r = await api("getFile", {"file_id": file_id})
        path = ((r or {}).get("result") or {}).get("file_path")
        if not path:
            return None, None
        async with httpx.AsyncClient(timeout=120) as c:
            resp = await c.get(f"https://api.telegram.org/file/bot{cfg.BOT_TOKEN}/{path}")
            if resp.status_code != 200:
                return None, None
            mime = "audio/ogg"
            low = path.lower()
            if low.endswith(".mp3"):
                mime = "audio/mpeg"
            elif low.endswith(".m4a"):
                mime = "audio/mp4"
            elif low.endswith(".wav"):
                mime = "audio/wav"
            return resp.content, mime
    except Exception:
        log.exception("download_file failed")
        return None, None
