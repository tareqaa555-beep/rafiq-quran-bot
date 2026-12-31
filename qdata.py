"""بيانات القرآن: النص، أرقام الآيات، السور، الصفحات، والتطبيع للمقارنة."""
import datetime
import gzip
import json
import re
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data"
if (_DATA / "quran.json").exists():
    _D = json.loads((_DATA / "quran.json").read_text(encoding="utf-8"))
else:
    _D = json.loads(gzip.open(_DATA / "quran.json.gz", "rt", encoding="utf-8").read())
SURAHS = _D
BY_NUM = {}
AYAT = []
for _s in _D:
    for _a in _s["ay"]:
        _a["s"] = _s["n"]
        _a["sn"] = _s["name"]
        _a["t"] = _a["t"].replace("\ufeff", "").strip()
        BY_NUM[_a["n"]] = _a
        AYAT.append(_a)
TOTAL = len(AYAT)  # 6236
TOTAL_PAGES = 604

_AR_DIAC = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_NORM_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def short_surah(num):
    """اسم السورة بدون كلمة سُورَةُ."""
    s = next((x for x in SURAHS if x["n"] == num), None)
    name = s["name"] if s else str(num)
    name = re.sub("^سُورَةُ\s*", "", name).strip()
    name = _AR_DIAC.sub("", name).replace("ٱ", "ا").strip()
    return name or str(num)


def ref(n):
    a = BY_NUM[n]
    return f"{short_surah(a['s'])} {a['i']}"


def normalize(t):
    t = (t or "").replace("\ufeff", "")
    t = _AR_DIAC.sub("", t)
    t = t.translate(_NORM_MAP)
    t = re.sub("[^\w\s]", " ", t)
    return re.sub("\s+", " ", t).strip()


def words(t):
    return normalize(t).split()


def verses_text(nums):
    """نص آيات مع أرقامها واسم السورة عند بداية سورة جديدة."""
    lines = []
    prev_s = None
    for n in nums:
        a = BY_NUM.get(n)
        if not a:
            continue
        if a["s"] != prev_s:
            lines.append(f"\n📖 *{short_surah(a['s'])}*")
            prev_s = a["s"]
        lines.append(f"﴿{a['i']}﴾ {a['t']}")
    return "\n".join(lines).strip()


def verses_plain(nums, clean=False):
    out = []
    prev_s = None
    for n in nums:
        a = BY_NUM.get(n)
        if a["s"] != prev_s:
            out.append(f"\n[سورة {short_surah(a['s'])}]")
            prev_s = a["s"]
        t = _AR_DIAC.sub("", a["t"]) if clean else a["t"]
        out.append(f"({a['i']}) {t}")
    return "\n".join(out).strip()


def range_of(start, count):
    return list(range(max(1, start), min(TOTAL, start + count - 1) + 1))


def khatma_pages(day_index, days):
    """صفحات اليوم في خطة الختمة (1..604) بالتوزيع المتساوي."""
    if day_index < 0 or day_index >= days:
        return None
    a = int(day_index * TOTAL_PAGES / days) + 1
    b = int((day_index + 1) * TOTAL_PAGES / days)
    if b < a:
        b = a
    return a, b


def pages_of(nums):
    """أرقام صفحات المصحف (1..604) التي تقع فيها الآيات، بلا تكرار وبالترتيب."""
    out = []
    for n in nums or []:
        a = BY_NUM.get(n)
        if not a:
            continue
        pg = a.get("p")
        if pg and pg not in out:
            out.append(pg)
    return out


def page_ayahs(p):
    return [a["n"] for a in AYAT if a["p"] == p]


def juz_of_page(p):
    for a in AYAT:
        if a["p"] == p:
            return a["j"]
    return 1


def ayah_of_day(d=None):
    d = d or datetime.date.today()
    return (d.toordinal() * 37) % TOTAL + 1


def surah_start_by_name(q):
    """ابحث عن سورة برقم أو اسم جزئي. يرجع رقم السورة أو None."""
    q = (q or "").strip()
    if q.isdigit() and 1 <= int(q) <= 114:
        return int(q)
    nq = normalize(q).replace("سوره", "").replace("سورة", "").strip()
    if not nq:
        return None
    for s in SURAHS:
        n = normalize(short_surah(s["n"]))
        if nq == n or (len(nq) >= 3 and (n.startswith(nq) or nq in n)):
            return s["n"]
    return None


def first_ayah_of_surah(num):
    s = next((x for x in SURAHS if x["n"] == num), None)
    return s["ay"][0]["n"] if s else None


def surah_of(n):
    return BY_NUM[n]["s"]
