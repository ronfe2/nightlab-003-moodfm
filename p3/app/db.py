"""NL-003 P3-1/5 · 本地认知档案与电台服务数据库（SQLite，仅标准库）。"""
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent  # NL-003-moodfm
P3 = ROOT / "p3"
DB_PATH = P3 / "data" / "moodfm.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  file_path TEXT NOT NULL,
  duration_sec REAL,
  source TEXT,
  channel TEXT,
  genre_tag TEXT,
  summary TEXT,
  pros TEXT,
  cons TEXT,
  descriptor_json TEXT NOT NULL,
  quality_flags_json TEXT,
  resumable_state TEXT,
  liked INTEGER DEFAULT 0,
  in_library INTEGER DEFAULT 1,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS preferences (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attribute TEXT NOT NULL,
  direction TEXT NOT NULL,          -- like | dislike | avoid_recent | neutral
  statement TEXT NOT NULL,
  context TEXT DEFAULT 'global',    -- global | focus | read | relax | evening_work
  scope TEXT NOT NULL,              -- long_term | context | recent_fatigue | current_explicit
  evidence_json TEXT NOT NULL,
  confidence REAL DEFAULT 0.5,
  is_inferred INTEGER DEFAULT 1,
  active INTEGER DEFAULT 1,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS play_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  action TEXT NOT NULL,             -- play_start | progress | skip | complete | like | unlike
  position_sec REAL DEFAULT 0,
  played_sec REAL DEFAULT 0,
  context TEXT,
  started_at TEXT,
  ended_at TEXT,
  meta_json TEXT
);
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  type TEXT,
  payload_json TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT,
  text TEXT NOT NULL,
  context TEXT,
  created_at TEXT,
  consumed_by_job TEXT
);
CREATE TABLE IF NOT EXISTS creation_jobs (
  id TEXT PRIMARY KEY,
  track_id TEXT NOT NULL,           -- 绑定提交时刻的曲目 ID
  mode TEXT NOT NULL,               -- continue_real | same_direction_new | play_existing_complete
  user_note TEXT,
  context TEXT,
  status TEXT NOT NULL,             -- queued | planning | planned | failed | done
  plan_json TEXT,
  schema_valid INTEGER DEFAULT 0,
  result_track_id TEXT,
  error TEXT,
  created_at TEXT,
  updated_at TEXT,
  meta_json TEXT
);
CREATE TABLE IF NOT EXISTS dj_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  context TEXT,
  chosen_track TEXT,
  reasons_json TEXT,
  candidates_json TEXT
);
"""


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), timeout=10)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    con.executescript(SCHEMA)
    con.commit()
    con.close()


def kv_get(con, key, default=None):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def kv_set(con, key, value):
    con.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))
    con.commit()


def log_event(con, typ, payload=None):
    con.execute("INSERT INTO events(ts,type,payload_json) VALUES(?,?,?)",
                (now(), typ, json.dumps(payload or {}, ensure_ascii=False)))
    con.commit()


def row_to_dict(row):
    return {k: row[k] for k in row.keys()} if row is not None else None
