import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env_file(p: Path):
    try:
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_load_env_file(BASE_DIR / ".env")


def env(k, default=""):
    return os.environ.get(k, default)


BOT_TOKEN = env("BOT_TOKEN")
BOT_USERNAME = env("BOT_USERNAME", "RafiqQuranBot").lstrip("@")
ADMIN_TG = int(env("ADMIN_TG", "980014796") or 0)
DATABASE_URL = env("DATABASE_URL")
WEBHOOK_BASE = env("WEBHOOK_BASE", "").rstrip("/")
WEBHOOK_SECRET = env("WEBHOOK_SECRET", "rq-hook-2026")
CRON_KEY = env("CRON_KEY", "rq-cron-2026")
PORT = int(env("PORT", "8000"))
TG_DRY = env("TG_DRY", "0") == "1"
MODE = env("MODE", "webhook" if WEBHOOK_BASE else "polling")
GEMINI_API_KEY = env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-2.5-flash-lite")

RECITERS = {
    "ar.alafasy": "مشاري العفاسي",
    "ar.husary": "محمود خليل الحصري",
    "ar.minshawi": "محمد صديق المنشاوي",
}
DEFAULT_RECITER = "ar.alafasy"
RECITER_NAME = RECITERS[DEFAULT_RECITER]
AUDIO_URL = "https://cdn.islamic.network/quran/audio/128/{reciter}/{n}.mp3"
MUSHAF_THEME = "light"
MUSHAF_PAGE_URL = "https://cdn.jsdelivr.net/gh/SakinaDevGroup/mushaf-madani-cdn@main/{theme}/p{page}.png"
MUSHAF_PAGE_FALLBACK = "https://raw.githubusercontent.com/SakinaDevGroup/mushaf-madani-cdn/main/{theme}/p{page}.png"
TAFSIR_URL = "https://api.alquran.cloud/v1/ayah/{n}/ar.muyassar"

BRAND = "رفيق القرآن — من Creative Media"
MAX_HALAQA = 10
