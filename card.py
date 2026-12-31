"""بطاقة إنجاز (PNG 1080×1080) للحافظ: الاسم، السلسلة، والعدادات."""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
except Exception:  # pragma: no cover - تُثبّت مع المتطلبات
    arabic_reshaper = None

    def get_display(s):
        return s

BASE = Path(__file__).resolve().parent
FONT_PATH = BASE / "assets" / "Amiri-Bold.ttf"

NAVY = (18, 36, 59)
NAVY_BOX = (27, 52, 84)
GOLD = (226, 180, 85)
CREAM = (247, 246, 242)
LINE = (60, 84, 112)
W = H = 1080


def _shape(text):
    text = str(text or "")
    if arabic_reshaper is not None:
        try:
            text = arabic_reshaper.reshape(text)
        except Exception:
            pass
    try:
        return get_display(text)
    except Exception:
        return text


def _font(size):
    # BASIC: نتولى نحن تشكيل الحروف واتجاه النص (reshaper + bidi)، حتى لا يعيد Pillow ترتيبه
    try:
        return ImageFont.truetype(str(FONT_PATH), size, layout_engine=ImageFont.Layout.BASIC)
    except Exception:
        return ImageFont.truetype(str(FONT_PATH), size)


def _center(draw, y, text, size, fill):
    draw.text((W // 2, y), _shape(text), font=_font(size), fill=fill, anchor="mm")


def _box(draw, x, y, bw, bh, value, label):
    draw.rounded_rectangle([x, y, x + bw, y + bh], radius=26, fill=NAVY_BOX, outline=GOLD, width=3)
    cx = x + bw // 2
    draw.text((cx, y + 62), _shape(value), font=_font(74), fill=GOLD, anchor="mm")
    draw.text((cx, y + 132), _shape(label), font=_font(36), fill=CREAM, anchor="mm")


def make_card(u):
    """ترجع bytes لصورة PNG لبطاقة إنجاز المستخدم u."""
    u = u or {}
    name = (str(u.get("name") or "").strip() or "حافظ القرآن")[:26]
    streak = int(u.get("streak") or 0)
    memorized = max(0, int(u.get("next_verse") or 1) - 1)
    points = int(u.get("points") or 0)
    best = max(int(u.get("best") or 0), streak)
    weak = len(u.get("weak") or [])

    im = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([40, 40, W - 40, H - 40], radius=46, outline=GOLD, width=6)
    d.rounded_rectangle([62, 62, W - 62, H - 62], radius=34, outline=LINE, width=2)

    _center(d, 138, "رفيق القرآن", 56, GOLD)
    _center(d, 250, "بطاقة إنجاز", 112, CREAM)
    d.line([(220, 338), (W - 220, 338)], fill=GOLD, width=3)
    _center(d, 412, name, 70, GOLD)
    _center(d, 500, f"سلسلة الأيام: {streak} يوم", 54, CREAM)

    bw, bh, gap = 420, 170, 40
    x1 = (W - (bw * 2 + gap)) // 2
    x2 = x1 + bw + gap
    y1, y2 = 570, 570 + bh + gap
    _box(d, x1, y1, bw, bh, str(memorized), "آيات محفوظة")
    _box(d, x2, y1, bw, bh, str(points), "النقاط")
    _box(d, x1, y2, bw, bh, str(best), "أفضل سلسلة")
    _box(d, x2, y2, bw, bh, str(weak), "للمراجعة")

    _center(d, 992, "رفيق القرآن — من Creative Media", 34, CREAM)

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()
