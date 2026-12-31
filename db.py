"""قاعدة البيانات: مستخدمو البوت، الورد، الختمة، النقاط، الحلقات."""
import logging

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

import config as cfg

log = logging.getLogger("rafiq.db")
pool = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  tg_id BIGINT PRIMARY KEY,
  name TEXT,
  joined TIMESTAMPTZ DEFAULT now(),
  per_day INT DEFAULT 5,
  next_verse INT DEFAULT 1,
  hifz_rem TEXT,
  hifz_last DATE,
  khatma_start DATE,
  khatma_days INT,
  khatma_rem TEXT,
  khatma_last DATE,
  points INT DEFAULT 0,
  streak INT DEFAULT 0,
  best INT DEFAULT 0,
  last_done DATE,
  weak JSONB DEFAULT '[]'::jsonb,
  state TEXT,
  sdata JSONB DEFAULT '{}'::jsonb,
  halaqa INT,
  reciter TEXT DEFAULT 'ar.alafasy',
  partner BIGINT,
  nudged DATE
);
CREATE TABLE IF NOT EXISTS reviews(
  tg_id BIGINT, ayah INT, stage INT DEFAULT 1, due DATE, created DATE DEFAULT CURRENT_DATE,
  PRIMARY KEY(tg_id, ayah)
);
CREATE TABLE IF NOT EXISTS mistakes(
  tg_id BIGINT, ayah INT, cnt INT DEFAULT 0, last DATE, PRIMARY KEY(tg_id, ayah)
);
CREATE TABLE IF NOT EXISTS pair_codes(
  code TEXT PRIMARY KEY, tg_id BIGINT, created TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS events(
  tg_id BIGINT, day DATE, points INT DEFAULT 0, verses INT DEFAULT 0, khatma INT DEFAULT 0,
  PRIMARY KEY(tg_id, day)
);
CREATE TABLE IF NOT EXISTS halaqas(
  id SERIAL PRIMARY KEY, code TEXT UNIQUE, name TEXT, owner BIGINT, created TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS halaqa_members(
  halaqa INT, tg_id BIGINT, joined TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(halaqa, tg_id)
);
CREATE TABLE IF NOT EXISTS tafsir(
  n INT PRIMARY KEY, text TEXT, fetched TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS meta(
  k TEXT PRIMARY KEY, v TEXT
);
CREATE TABLE IF NOT EXISTS chat_msgs(
  id SERIAL PRIMARY KEY, tg_id BIGINT, role TEXT, text TEXT, at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_msgs_tg ON chat_msgs(tg_id, id);
CREATE TABLE IF NOT EXISTS memories(
  tg_id BIGINT, k TEXT, v TEXT, at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(tg_id, k)
);
"""

COLS = {"name", "per_day", "next_verse", "hifz_rem", "hifz_last", "khatma_start", "khatma_days",
        "khatma_rem", "khatma_last", "points", "streak", "best", "last_done", "weak", "state",
        "sdata", "halaqa", "reciter", "partner", "nudged"}

MIGRATIONS = [
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS reciter TEXT DEFAULT 'ar.alafasy'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS partner BIGINT",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS nudged DATE",
]


def init():
    global pool
    if pool is None:
        pool = ConnectionPool(cfg.DATABASE_URL, min_size=1, max_size=4, max_idle=120,
                              kwargs={"autocommit": True})
    with pool.connection() as c:
        c.execute(SCHEMA)
        for m in MIGRATIONS:
            c.execute(m)


def q(sql, args=(), fetch=None):
    with pool.connection() as c:
        cur = c.execute(sql, args)
        if fetch == "one":
            row = cur.fetchone()
            if row is None:
                return None
            names = [d.name for d in cur.description]
            return dict(zip(names, row))
        if fetch == "all":
            names = [d.name for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
        return cur.rowcount


def get_user(tg_id, name=None):
    row = q("SELECT * FROM users WHERE tg_id=%s", (tg_id,), fetch="one")
    if row is None:
        q("INSERT INTO users(tg_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING", (tg_id, name or ""))
        row = q("SELECT * FROM users WHERE tg_id=%s", (tg_id,), fetch="one")
    elif name and not row.get("name"):
        upd_user(tg_id, name=name)
        row["name"] = name
    return row


def upd_user(tg_id, **fields):
    sets, args = [], []
    for k, v in fields.items():
        if k not in COLS:
            continue
        if k in ("weak", "sdata"):
            v = Jsonb(v)
        sets.append(f"{k}=%s")
        args.append(v)
    if not sets:
        return
    args.append(tg_id)
    q(f"UPDATE users SET {', '.join(sets)} WHERE tg_id=%s", args)


def add_event(tg_id, day, points=0, verses=0, khatma=0):
    q("""INSERT INTO events(tg_id, day, points, verses, khatma) VALUES (%s,%s,%s,%s,%s)
         ON CONFLICT (tg_id, day) DO UPDATE SET
           points=events.points+EXCLUDED.points, verses=events.verses+EXCLUDED.verses,
           khatma=events.khatma+EXCLUDED.khatma""", (tg_id, day, points, verses, khatma))


def meta_get(k):
    r = q("SELECT v FROM meta WHERE k=%s", (k,), fetch="one")
    return r["v"] if r else None


def meta_set(k, v):
    q("INSERT INTO meta(k,v) VALUES (%s,%s) ON CONFLICT (k) DO UPDATE SET v=EXCLUDED.v", (k, str(v)))


# ---------- الدردشة والذاكرة ----------

def chat_add(tg_id, role, text):
    q("INSERT INTO chat_msgs(tg_id, role, text) VALUES (%s,%s,%s)", (tg_id, role, (text or "")[:4000]))
    q("DELETE FROM chat_msgs WHERE tg_id=%s AND id NOT IN (SELECT id FROM chat_msgs WHERE tg_id=%s ORDER BY id DESC LIMIT 60)",
      (tg_id, tg_id))


def chat_recent(tg_id, limit=12):
    rows = q("SELECT role, text FROM chat_msgs WHERE tg_id=%s ORDER BY id DESC LIMIT %s",
             (tg_id, limit), fetch="all") or []
    return list(reversed(rows))


def chat_clear(tg_id):
    q("DELETE FROM chat_msgs WHERE tg_id=%s", (tg_id,))


def mem_list(tg_id):
    return q("SELECT k, v FROM memories WHERE tg_id=%s ORDER BY at DESC", (tg_id,), fetch="all") or []


def mem_set(tg_id, k, v):
    q("INSERT INTO memories(tg_id,k,v,at) VALUES (%s,%s,%s,now()) ON CONFLICT (tg_id,k) DO UPDATE SET v=EXCLUDED.v, at=now()",
      (tg_id, (k or "")[:60], (v or "")[:400]))


def mem_del(tg_id, k=None):
    if k:
        return q("DELETE FROM memories WHERE tg_id=%s AND k=%s", (tg_id, k))
    return q("DELETE FROM memories WHERE tg_id=%s", (tg_id,))
