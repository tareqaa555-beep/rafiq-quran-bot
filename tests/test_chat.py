import os
import sys
from pathlib import Path

os.environ.setdefault("TG_DRY", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot
import ai


def test_find_ayah_refs():
    assert bot.find_ayah_refs("وش معنى آية الكرسي؟") == [262]
    assert bot.find_ayah_refs("فسر لي البقرة 255") == [262]
    assert bot.find_ayah_refs("سورة البقرة آية 255") == [262]
    assert bot.find_ayah_refs("2:255") == [262]
    assert bot.find_ayah_refs("الكهف 10") == [bot.qdata.surah_start_by_name("الكهف") and bot.qdata.SURAHS[17]["ay"][9]["n"]]
    assert bot.find_ayah_refs("سورة الناس 1") == [bot.qdata.SURAHS[113]["ay"][0]["n"]]
    assert bot.find_ayah_refs("مرحبا كيف حالك") == []
    assert bot.find_ayah_refs("البقرة 999") == []


def test_chat_prompt_built():
    assert "رفيق القرآن" in bot.CHAT_SYSTEM
    assert "فتوى" in bot.CHAT_SYSTEM
    assert "save" in ai.MEM_SYSTEM
    kb = bot.chat_kb()
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert "c:mem" in datas and "c:new" in datas


def test_user_context_has_memory_lines(monkeypatch):
    monkeypatch.setattr(bot.db, "mem_list", lambda uid: [{"k": "القارئ المفضل", "v": "الحصري"}])
    u = {"tg_id": 1, "name": "طارق", "streak": 4, "points": 30, "next_verse": 262, "per_day": 5,
         "weak": [262], "hifz_rem": "07:00"}
    ctx = bot._user_context(u)
    assert "القارئ المفضل: الحصري" in ctx
    assert "البقرة 255" in ctx
    assert "07:00" in ctx
