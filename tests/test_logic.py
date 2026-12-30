import os
import sys
from pathlib import Path

os.environ.setdefault("TG_DRY", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import qdata
import bot


def test_quran_data():
    assert qdata.TOTAL == 6236
    assert len(qdata.SURAHS) == 114
    assert len(qdata.SURAHS[113]["ay"]) == 6
    assert qdata.BY_NUM[1]["s"] == 1 and qdata.BY_NUM[1]["i"] == 1
    assert "بِسْمِ" in qdata.BY_NUM[1]["t"]
    assert qdata.BY_NUM[6236]["s"] == 114
    assert not qdata.BY_NUM[1]["t"].startswith("\ufeff")


def test_refs_and_surahs():
    assert qdata.short_surah(1) == "الفاتحة"
    assert qdata.ref(1) == "الفاتحة 1"
    assert qdata.ref(255) == "البقرة 255"
    assert qdata.surah_start_by_name("الكهف") == 18
    assert qdata.surah_start_by_name("18") == 18
    assert qdata.surah_start_by_name("يس") == 36
    assert qdata.surah_start_by_name("سورة النور") == 24
    assert qdata.surah_start_by_name("ككك") is None
    assert qdata.first_ayah_of_surah(18) == qdata.SURAHS[17]["ay"][0]["n"]


def test_range():
    r = qdata.range_of(1, 5)
    assert r == [1, 2, 3, 4, 5]
    assert qdata.range_of(6235, 5) == [6235, 6236]
    assert qdata.range_of(6237, 5) == []


def test_khatma_pages():
    for days in (30, 60):
        prev_end = 0
        for i in range(days):
            a, b = qdata.khatma_pages(i, days)
            assert a == prev_end + 1
            assert b >= a
            prev_end = b
        assert prev_end == 604
        assert qdata.khatma_pages(days, days) is None
    a, b = qdata.khatma_pages(0, 30)
    assert (a, b) == (1, 20)
    a, b = qdata.khatma_pages(0, 60)
    assert (a, b) == (1, 10)
    assert qdata.juz_of_page(1) == 1 and qdata.juz_of_page(604) >= 30


def test_normalize_similarity():
    ayah = qdata.BY_NUM[1]["t"]
    assert bot.similarity("بسم الله الرحمن الرحيم", ayah) == 1.0
    assert bot.similarity("بسم الله الرحمن الرحيم", "الحمد لله رب العالمين") < 0.5
    assert bot.similarity(qdata.BY_NUM[255]["t"][:30], qdata.BY_NUM[255]["t"]) < 1.0
    w = qdata.words("ٱلْحَمْدُ لِلَّهِ")
    assert w == ["الحمد", "لله"]


def test_weak_list():
    w = bot.add_weak([1, 2, 3], 2)
    assert w == [1, 3, 2]
    assert bot.drop_weak(w, 3) == [1, 2]
    assert len(bot.add_weak(list(range(40)), 99)) == 30


def test_menus_build():
    k = bot.main_kb()
    assert len(k["inline_keyboard"]) == 4
    assert bot.day_kb([1, 2])["inline_keyboard"]
