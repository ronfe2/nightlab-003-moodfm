"""NL-003 P3 增补 · 数据对象/store：PlayEvent / Feedback / ContextSnapshot / CreationJob / Work / 队列 / 调度。

设计要点（对应增补设计）：
- 音乐(Track) 与聆听(PlayEvent) 分离：每次 play_start 建一条新的 PlayEvent。
- Feedback / ContextSnapshot / CreationJob / Work 独立表；每条记录带 origin='user'|'system'|'inferred'。
- 创作任务在提交瞬间绑定 track_id + play_event_id；留言绑定 job_id（不靠全局当前曲目回查）。
- 幂等键 (idempotency_key) 去重重复提交；不同来源排队。
- 任务状态：queued / running / interrupted / completed / failed / cancelled。
- 启动恢复：失去执行者的 running -> interrupted；resume 区分 checkpoint vs rerun。
- Work 落盘：临时文件 -> 校验 -> 原子 os.replace；works.creation_job_id UNIQUE 防重复产出。
- 播放队列与创作队列分离；'下一首播放' 一次性插播，用户手动切歌/改频道即取消未播意图。
"""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from db import connect, kv_get, kv_set, now, log_event

ROOT = Path(__file__).resolve().parent.parent.parent  # NL-003-moodfm
P3 = ROOT / "p3"
WORKS_DIR = P3 / "works"
TMP_DIR = P3 / "tmp"

CACHE_TARGET = 300.0
CACHE_LOW = 120.0
CACHE_URGENT = 60.0
PRIORITY = {"user": 0, "radio_fill": 1, "pregenerate": 2}   # 用户完整作品 > 电台片段补充 > 低优先级预生成

MIGRATE_SQL = [
    ("play_events", "note", "TEXT DEFAULT ''"),
    ("play_events", "is_current", "INTEGER DEFAULT 0"),
    ("creation_jobs", "play_event_id", "INTEGER"),
    ("creation_jobs", "idempotency_key", "TEXT"),
    ("creation_jobs", "priority", "INTEGER DEFAULT 0"),
    ("creation_jobs", "plan_locked", "INTEGER DEFAULT 0"),
    ("creation_jobs", "checkpoint_path", "TEXT"),
    ("creation_jobs", "resume_mode", "TEXT"),
    ("creation_jobs", "result_work_id", "TEXT"),
    ("creation_jobs", "simulated", "INTEGER DEFAULT 0"),
]

NEW_TABLES = """
CREATE TABLE IF NOT EXISTS play_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT NOT NULL,
  work_id TEXT,
  started_at TEXT,
  ended_at TEXT,
  position_sec REAL DEFAULT 0,
  played_sec REAL DEFAULT 0,
  context TEXT,
  context_snapshot_id INTEGER,
  is_current INTEGER DEFAULT 0,
  note TEXT DEFAULT '',
  source TEXT DEFAULT 'user',
  meta_json TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT, work_id TEXT, play_event_id INTEGER, job_id TEXT,
  kind TEXT NOT NULL,               -- like | unlike | skip | complete | rating | note | favorite
  value_json TEXT,
  position_sec REAL,
  context_snapshot_id INTEGER,
  origin TEXT DEFAULT 'user',       -- user | system | inferred
  created_at TEXT,
  note TEXT
);
CREATE TABLE IF NOT EXISTS context_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, context TEXT, prefs_digest_json TEXT, recent_tracks_json TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS works (
  id TEXT PRIMARY KEY,
  title TEXT, file_path TEXT, duration_sec REAL,
  source_track_id TEXT, source_play_event_id INTEGER,
  creation_job_id TEXT UNIQUE,
  status TEXT DEFAULT 'final',
  created_at TEXT, meta_json TEXT
);
CREATE TABLE IF NOT EXISTS job_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT,
  phase TEXT DEFAULT 'pre_lock', applied_to_plan INTEGER DEFAULT 0, origin TEXT DEFAULT 'user'
);
CREATE TABLE IF NOT EXISTS play_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id TEXT, work_id TEXT,
  state TEXT DEFAULT 'pending',      -- pending | consumed | cancelled_by_user
  created_at TEXT, consumed_at TEXT, cancel_reason TEXT
);
CREATE TABLE IF NOT EXISTS cache_entries (
  track_id TEXT PRIMARY KEY,
  bytes INTEGER DEFAULT 0,
  pinned INTEGER DEFAULT 0,
  pin_reason TEXT,
  updated_at TEXT
);
"""


def migrate(con):
    con.executescript(NEW_TABLES)
    for table, col, typ in MIGRATE_SQL:
        try:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        except sqlite3.OperationalError:
            pass
    # 旧数据的计划状态兼容映射：planning->running, planned->completed
    con.execute("UPDATE creation_jobs SET status='interrupted' WHERE status='running'")  # startup recovery
    con.execute("UPDATE creation_jobs SET status='completed', plan_locked=1 WHERE status='planned'")
    con.execute("UPDATE creation_jobs SET status='running' WHERE status='planning'")
    con.execute("UPDATE creation_jobs SET status='interrupted' WHERE status='running'")
    con.commit()


def snapshot_context(con, source="play_start"):
    """记录当前用户情境与偏好摘要快照（ContextSnapshot）。"""
    ctx = kv_get(con, "current_context", "evening_work")
    rows = con.execute("SELECT scope, direction, attribute, confidence, is_inferred, context FROM preferences WHERE active=1").fetchall()
    digest = [dict(r) for r in rows]
    recent = [r["track_id"] for r in con.execute(
        "SELECT track_id FROM play_events WHERE is_current=0 ORDER BY id DESC LIMIT 5").fetchall()]
    cur = con.execute("INSERT INTO context_snapshots(ts,context,prefs_digest_json,recent_tracks_json,source) VALUES(?,?,?,?,?)",
                      (now(), ctx, json.dumps(digest, ensure_ascii=False), json.dumps(recent, ensure_ascii=False), source))
    con.commit()
    return cur.lastrowid


# ---------------- PlayEvent ----------------
def current_play_event(con):
    r = con.execute("SELECT * FROM play_events WHERE is_current=1 ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def start_play(con, track_id, position_sec=0.0, source="user", context=None):
    """每次播放开始建一条新 PlayEvent（同一首多次播放 -> 多条独立记录）。"""
    if context:
        kv_set(con, "current_context", context)
    # 结束旧的当前 play_event（自然切换）
    old = current_play_event(con)
    if old:
        con.execute("UPDATE play_events SET is_current=0, ended_at=COALESCE(ended_at, ?) WHERE id=?", (now(), old["id"]))
    snap = snapshot_context(con, source="play_start")
    cur = con.execute(
        "INSERT INTO play_events(track_id,started_at,position_sec,played_sec,context,context_snapshot_id,is_current,source) VALUES(?,?,?,?,?,?,1,?)",
        (track_id, now(), float(position_sec), 0.0, kv_get(con, "current_context", "evening_work"), snap, source))
    con.commit()
    kv_set(con, "current_track", track_id)
    kv_set(con, "current_track_since", now())
    return cur.lastrowid, snap


def update_progress(con, position_sec=None, played_sec=None, ended=False, action=None):
    ev = current_play_event(con)
    if not ev:
        return None
    if position_sec is not None:
        con.execute("UPDATE play_events SET position_sec=? WHERE id=?", (float(position_sec), ev["id"]))
    if played_sec is not None:
        con.execute("UPDATE play_events SET played_sec=? WHERE id=?", (float(played_sec), ev["id"]))
    if ended or action in ("skip", "complete"):
        con.execute("UPDATE play_events SET ended_at=?, is_current=0 WHERE id=?", (now(), ev["id"]))
    con.commit()
    if action in ("skip", "complete"):
        con.execute("INSERT INTO feedback(track_id,work_id,play_event_id,kind,value_json,position_sec,context_snapshot_id,origin,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (ev["track_id"], ev.get("work_id"), ev["id"], action, json.dumps({"played_sec": played_sec}), position_sec, ev["context_snapshot_id"], "system", now()))
        con.commit()
    return ev["id"]


def add_feedback(con, kind, track_id=None, play_event_id=None, value=None, position_sec=None, origin="user", note=None, job_id=None):
    ev = None
    if play_event_id:
        r = con.execute("SELECT * FROM play_events WHERE id=?", (play_event_id,)).fetchone()
        ev = dict(r) if r else None
    if ev is None:
        ev = current_play_event(con)
    track_id = track_id or (ev["track_id"] if ev else None)
    pe = play_event_id or (ev["id"] if ev else None)
    if position_sec is None and ev:
        position_sec = ev.get("position_sec")
    cur = con.execute("""INSERT INTO feedback(track_id,work_id,play_event_id,job_id,kind,value_json,position_sec,context_snapshot_id,origin,created_at,note)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                      (track_id, (ev or {}).get("work_id"), pe, job_id, kind, json.dumps(value, ensure_ascii=False),
                       position_sec, (ev or {}).get("context_snapshot_id"), origin, now(), note))
    con.commit()
    return cur.lastrowid


# ---------------- Playback queue ----------------
def arm_next(con, track_id=None, work_id=None):
    """用户显式指定下一首播放（只入队一次；重复调用替换未播的那一条）。"""
    con.execute("UPDATE play_queue SET state='cancelled_by_user', cancel_reason='replaced' WHERE state='pending'")
    cur = con.execute("INSERT INTO play_queue(track_id,work_id,state,created_at) VALUES(?,?,'pending',?)",
                      (track_id, work_id, now()))
    con.commit()
    return cur.lastrowid


def cancel_armed(con, reason="user_switched"):
    n = con.execute("UPDATE play_queue SET state='cancelled_by_user', cancel_reason=? WHERE state='pending'", (reason,)).rowcount
    con.commit()
    return n


def pending_armed(con):
    r = con.execute("SELECT * FROM play_queue WHERE state='pending' ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def consume_armed(con):
    r = pending_armed(con)
    if not r:
        return None
    con.execute("UPDATE play_queue SET state='consumed', consumed_at=? WHERE id=?", (now(), r["id"]))
    con.commit()
    return r


# ---------------- Job queue / scheduler ----------------
def job_to_dict(j):
    d = dict(j)
    d["plan"] = json.loads(d["plan_json"]) if d.get("plan_json") else None
    d["meta"] = json.loads(d["meta_json"]) if d.get("meta_json") else {}
    d.pop("plan_json", None)
    d.pop("meta_json", None)
    return d


def create_job(con, track_id, mode, note, context, play_event_id=None, idempotency_key=None,
               priority=None, simulated=False, extra_meta=None):
    """创建任务（先持久化）。幂等：相同 idempotency_key 的未结束任务直接返回原任务。"""
    if priority is None:
        priority = PRIORITY["user"] if mode in ("continue_real", "same_direction_new") else (
            PRIORITY["radio_fill"] if mode == "radio_fill" else PRIORITY["pregenerate"])
    if not idempotency_key:
        ev = current_play_event(con)
        idempotency_key = f"{track_id}|{mode}|{play_event_id or (ev['id'] if ev else 0)}"
    ex = con.execute("SELECT * FROM creation_jobs WHERE idempotency_key=? AND status IN ('queued','running','interrupted','completed') ORDER BY rowid DESC LIMIT 1",
                     (idempotency_key,)).fetchone()
    if ex is not None:
        return dict(ex), True
    ts = now()
    job_id = "job_" + uuid.uuid4().hex[:12]
    meta = {"bound_at_submit": ts, "source_track_id": track_id, "real_continuation": mode == "continue_real",
            "rendered": False, "simulated": bool(simulated), "behavior": {
                "continue_real": "真实续写（计划阶段；渲染未执行不冒充）",
                "same_direction_new": "同方向重新创作（计划阶段）",
                "radio_fill": "电台片段补充（低优先级）",
                "pregenerate": "低优先级预生成",
                "play_existing_complete": "已有完整作品播放（非实时续写）",
            }.get(mode, mode)}
    if extra_meta:
        meta.update(extra_meta)
    con.execute("""INSERT INTO creation_jobs(id,track_id,mode,user_note,context,status,created_at,updated_at,meta_json,
                    play_event_id,idempotency_key,priority,plan_locked,simulated,result_work_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,?,NULL)""",
                (job_id, track_id, mode, note, context, "queued", ts, ts, json.dumps(meta, ensure_ascii=False),
                 play_event_id, idempotency_key, int(priority), int(bool(simulated))))
    if note:
        con.execute("INSERT INTO job_messages(job_id,text,created_at,phase,applied_to_plan) VALUES(?,?,?,'pre_lock',0)",
                    (job_id, note, ts))
    con.commit()
    log_event(con, "job_created", {"job_id": job_id, "track_id": track_id, "mode": mode, "priority": int(priority)})
    return dict(con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()), False


def add_job_message(con, job_id, text):
    """留言绑定 job_id；plan 锁定（plan_locked=1）后追加的只作为作品备注/下一版输入，不伪装已影响推理。"""
    j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()
    if j is None:
        raise KeyError("job not found")
    locked = bool(j["plan_locked"]) or j["status"] in ("running", "completed")
    phase = "post_lock" if locked else "pre_lock"
    ts = now()
    cur = con.execute("INSERT INTO job_messages(job_id,text,created_at,phase,applied_to_plan) VALUES(?,?,?,?,0)",
                      (job_id, text, ts, phase))
    if not locked:
        note = (j["user_note"] or "")
        note = (note + "\n" + text).strip()
        con.execute("UPDATE creation_jobs SET user_note=?, updated_at=? WHERE id=?", (note, ts, job_id))
    meta = json.loads(j["meta_json"] or "{}")
    if locked:
        meta.setdefault("post_lock_notes", []).append({"text": text, "at": ts, "effect": "作为作品备注/下一版创作输入；不影响正在进行的推理"})
    con.execute("UPDATE creation_jobs SET meta_json=?, updated_at=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), ts, job_id))
    con.commit()
    return dict(con.execute("SELECT * FROM job_messages WHERE id=?", (cur.lastrowid,)).fetchone())


def recover_jobs(con):
    """启动时：running 且无执行者的任务 -> interrupted（可恢复）。"""
    n = con.execute("UPDATE creation_jobs SET status='interrupted', updated_at=? WHERE status='running'", (now(),)).rowcount
    con.commit()
    return n


def resume_job(con, job_id):
    """P4.1：重试/恢复任务。
    - 保留旧任务记录与失败证据（retry_history / last_error）
    - 若已存在同源+同留言的成功作品 → 不重复生成，返回 already_completed（指向已成功作品）
    - 迁移旧版校验失败（cello 软约束 / seam_plan）→ 按当前版本重试
    """
    import radio
    j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()
    if j is None:
        raise KeyError("job not found")
    if j["status"] == "completed":
        return job_to_dict(j), "already_completed"
    meta = json.loads(j["meta_json"] or "{}")
    # 成功对应作品检查（同源 + 同留言；避免重复生成已成功作品）
    def _norm(s): return " ".join((s or "").split())
    if j["status"] == "failed":
        for r in con.execute("""SELECT id, result_work_id, user_note, track_id FROM creation_jobs
                                WHERE status='completed' AND result_work_id IS NOT NULL AND track_id=? AND id<>?
                                ORDER BY updated_at DESC""", (j["track_id"], job_id)).fetchall():
            if _norm(r["user_note"]) == _norm(j["user_note"]):
                meta["duplicate_success"] = {"job_id": r["id"], "work_id": r["result_work_id"],
                                             "detected_at": now()}
                meta["last_error"] = j["error"]
                # 不覆盖原始失败任务的 updated_at（保留原始失败时间证据）
                con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?",
                            (json.dumps(meta, ensure_ascii=False), job_id))
                con.commit()
                d = job_to_dict(con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone())
                d["duplicate_work_id"] = r["result_work_id"]
                d["duplicate_job_id"] = r["id"]
                return d, "already_completed"
    # 保留失败证据 + 迁移记录
    meta.setdefault("retry_history", [])
    if j["error"]:
        meta["retry_history"].append({"at": now(), "prev_status": j["status"], "prev_error": j["error"],
                                      "prev_attempts": j["attempts"] if "attempts" in j.keys() else 0})
    meta["last_error"] = j["error"]
    meta["resume_mode"] = "checkpoint" if (j["checkpoint_path"] and Path(j["checkpoint_path"]).exists()) else "rerun_from_inputs"
    meta["migrated"] = {"at": now(), "to": "p4.1 soft_fatigue", "cleared_old_validation": bool(
        j["error"] and ("cello" in str(j["error"]).lower() or "大提琴" in str(j["error"]) or "seam_plan" in str(j["error"])))}
    meta.pop("simulate_interrupted", None)
    meta["attempt"] = int(meta.get("attempt") or 0) + 1
    tmpl = j["track_id"]
    # radio_fill 历史任务重试：若缺 prepared_plan，禁止用 LLM；默认忽略
    con.execute("""UPDATE creation_jobs SET status='queued', resume_mode=?, error=NULL, last_error=?,
                   attempts=COALESCE(attempts,0)+1, meta_json=?, updated_at=? WHERE id=?""",
                (meta["resume_mode"], j["error"], json.dumps(meta, ensure_ascii=False), now(), job_id))
    con.commit()
    log_event(con, "job_resumed", {"job_id": job_id, "resume_mode": meta["resume_mode"], "attempt": meta["attempt"]})
    return dict(con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()), meta["resume_mode"]


def ensure_radio_track(con, job_id, work_id, plan):
    """radio_fill 成功后把它登记为可被 DJ 播放的新曲目（source=P4_radio），并回写 job/work meta。"""
    import radio
    from db import now as _now
    ex = con.execute("SELECT id FROM tracks WHERE id=?", (work_id,)).fetchone()
    if ex:
        return work_id
    w = con.execute("SELECT * FROM works WHERE id=?", (work_id,)).fetchone()
    if w is None:
        return None
    j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()
    jm = json.loads(j["meta_json"] or "{}") if j else {}
    disp = plan.get("display_title") or jm.get("display_title") or "新曲"
    wm = {}
    try: wm = json.loads(w["meta_json"] or "{}")
    except Exception: wm = {}
    planned = {"style": plan.get("style"), "mood": plan.get("mood") or [], "lead_instrument": plan.get("lead_instrument"),
               "supporting_instruments": plan.get("supporting_instruments") or [], "instrument_register": plan.get("instrument_register"),
               "bpm": plan.get("tempo_bpm"), "key": plan.get("key"), "timesignature": "4",
               "rhythmic_pattern": plan.get("rhythmic_pattern"), "melodic_motif": plan.get("melodic_motif"),
               "intended_context": plan.get("intended_context") or ["evening_work"],
               "display_title": disp, "plan_id": jm.get("plan_id"), "source_type": "radio_fill",
               "original_title": w["title"], "created_at": _now(),
               "_session_dir": (wm.get("render") or {}).get("session_dir")}
    descriptor = {"planned": planned, "detected": {}, "unknown_fields": [],
                  "signature_timbres": [], "motif_tag": None, "structure_tag": None}
    qf = (wm.get("quality") or {}).get("flags") or []
    con.execute("""INSERT INTO tracks(id,title,file_path,duration_sec,source,channel,genre_tag,summary,pros,cons,
                   descriptor_json,quality_flags_json,resumable_state,liked,in_library,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,1,?)""",
                (work_id, f"{disp}（自动补充）", w["file_path"], w["duration_sec"], "P4_radio", "relax",
                 plan.get("style"), f"自动补充的新电台曲目（{plan.get('style')}，{plan.get('tempo_bpm')} BPM，{plan.get('key')}）",
                 "本地自动补充：按预置多样化计划真实渲染；首次播放前在界面显示「初听」", "",
                 json.dumps(descriptor, ensure_ascii=False), json.dumps(qf, ensure_ascii=False), None, _now()))
    con.commit()
    for tbl, col, key in (("creation_jobs", "meta_json", "id"), ("works", "meta_json", "id")):
        r = con.execute(f"SELECT {col} FROM {tbl} WHERE {key}=?", (job_id if tbl == "creation_jobs" else work_id,)).fetchone()
        if r is not None:
            m = json.loads(r[col] or "{}")
            m.update({"radio_track_id": work_id, "display_title": disp, "source_type": "radio_fill"})
            con.execute(f"UPDATE {tbl} SET {col}=? WHERE {key}=?", (json.dumps(m, ensure_ascii=False), job_id if tbl == "creation_jobs" else work_id))
    con.commit()
    log_event(con, "radio_track_created", {"track_id": work_id, "work_id": work_id, "job_id": job_id, "display_title": disp})
    refresh_cache_entries(con)
    return work_id


def finalize_work(con, job_id, tmp_audio_path, title, duration_sec, meta=None):
    """作品原子提交：临时文件校验通过 -> 原子 rename -> works 行（job_id UNIQUE 防重复）。"""
    ex = con.execute("SELECT * FROM works WHERE creation_job_id=?", (job_id,)).fetchone()
    if ex:
        return dict(ex), True  # 已存在：幂等，不重复产出
    j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone()
    if j is None:
        raise KeyError("job not found")
    tmp = Path(tmp_audio_path)
    if not tmp.exists() or tmp.stat().st_size < 1000:
        raise ValueError("临时音频文件无效")
    # 校验 WAV 头
    import wave
    with wave.open(str(tmp), "rb") as w:
        if w.getnframes() <= 0:
            raise ValueError("空音频")
    # P4.2：相同音频去重（SHA256）：不重复占用存储/算力；保留 job 记录与用户留言，关联到已有作品
    try:
        h = hashlib.sha256()
        with tmp.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        for ex_w in con.execute("SELECT * FROM works ORDER BY created_at").fetchall():
            ex_meta = json.loads(ex_w["meta_json"] or "{}")
            ex_sha = ex_meta.get("sha256")
            if not ex_sha:
                ex_fp = Path(ex_w["file_path"]) if Path(ex_w["file_path"]).is_absolute() else (ROOT / ex_w["file_path"])
                if ex_fp.exists():
                    hh = hashlib.sha256()
                    with ex_fp.open("rb") as fh:
                        for chunk in iter(lambda: fh.read(1 << 20), b""):
                            hh.update(chunk)
                    ex_sha = hh.hexdigest()
                else:
                    continue
            if ex_sha == sha:
                try: os.remove(str(tmp))
                except Exception: pass
                jm = json.loads(j["meta_json"] or "{}")
                jm.update({"rendered": True, "work_id": ex_w["id"], "duplicate_of": ex_w["id"],
                           "dedupe": "identical_sha256", "dedupe_at": now()})
                con.execute("UPDATE creation_jobs SET status='completed', result_work_id=?, meta_json=?, updated_at=? WHERE id=?",
                            (ex_w["id"], json.dumps(jm, ensure_ascii=False), now(), job_id))
                con.commit()
                return dict(ex_w), True
        m_sha = sha
    except Exception:
        m_sha = None
    WORKS_DIR.mkdir(parents=True, exist_ok=True)
    work_id = "work_" + uuid.uuid4().hex[:10]
    final_path = WORKS_DIR / f"{work_id}.wav"
    os.replace(str(tmp), str(final_path))  # 原子提交（同一卷）
    m = dict(meta or {})
    m.setdefault("origin", "system")
    if locals().get("m_sha"):
        m["sha256"] = m_sha
    con.execute("""INSERT INTO works(id,title,file_path,duration_sec,source_track_id,source_play_event_id,creation_job_id,status,created_at,meta_json)
                   VALUES(?,?,?,?,?,?,?,'final',?,?)""",
                (work_id, title, str(final_path.relative_to(ROOT)), duration_sec, j["track_id"], j["play_event_id"],
                 job_id, now(), json.dumps(m, ensure_ascii=False)))
    con.execute("UPDATE creation_jobs SET status='completed', result_work_id=?, updated_at=? WHERE id=?",
                (work_id, now(), job_id))
    con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?",
                (json.dumps({**json.loads(j["meta_json"] or "{}"), **{"rendered": True, "work_id": work_id}},
                            ensure_ascii=False), job_id))
    con.commit()
    return dict(con.execute("SELECT * FROM works WHERE id=?", (work_id,)).fetchone()), False


def _make_simulated_audio(con, job, out_tmp):
    """测试用模拟作品：取源曲前 2.0 秒写成 48k 16-bit WAV（不调用重型推理）。"""
    import wave
    import numpy as np
    row = con.execute("SELECT file_path FROM tracks WHERE id=?", (job["track_id"],)).fetchone()
    src = ROOT / row["file_path"]
    try:
        import soundfile as sf
        x, sr = sf.read(str(src), always_2d=True, frames=int(2.0 * 48000) if False else None)
        n = min(len(x), 48000 * 2)
        y = (np.clip(x[:n], -1, 1) * 32767).astype("<i2")
        out_tmp.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_tmp), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
            w.writeframes(y.tobytes())
        return round(n / 48000, 3)
    except Exception:
        # 没有 soundfile 时退化为静音 1 s
        out_tmp.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_tmp), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
            w.writeframes(b"\x00" * (48000 * 4))
        return 1.0


def execute_job(con, job, llm_producer=None, profile_text="", recent=None, direction="", context="evening_work",
                renderer=None, audio_evidence=""):
    """执行一个 queued 任务（由 scheduler 调用，concurrency=1）。
    - simulated=True：测试用短音频模拟（标记 simulated，不冒充真实续写）
    - 正式（simulated=False）：LLM 出 Schema 方案 → 语义校验 → renderer 真实渲染出 WAV → 质检 → finalize_work；
      没有真实 WAV 产出时绝不标 completed（失败/无渲染器 → failed）。"""
    job_id = job["id"]
    con.execute("UPDATE creation_jobs SET status='running', updated_at=? WHERE id=?", (now(), job_id))
    con.commit()
    meta = json.loads(job["meta_json"] or "{}")
    try:
        if meta.get("simulate_interrupted"):
            con.execute("UPDATE creation_jobs SET status='interrupted', updated_at=? WHERE id=? AND status='running'", (now(), job_id))
            meta["interrupted_reason"] = "worker_lost(simulated)"
            con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), job_id))
            con.commit()
            return "interrupted"
        if job["simulated"]:
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            tmp = TMP_DIR / f"{job_id}.wav"
            dur = _make_simulated_audio(con, job, tmp)
            plan = {"title": f"Simulated · {job['mode']} · {job['track_id']}", "style": "simulated",
                    "duration_sec": dur, "source": "simulated_test_only",
                    "note": "测试用模拟任务；不代表真实续写或生成"}
            con.execute("UPDATE creation_jobs SET plan_json=?, schema_valid=1, plan_locked=1 WHERE id=?",
                        (json.dumps(plan, ensure_ascii=False), job_id))
            meta.update({"rendered": True, "simulated": True, "origin": "system"})
            con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), job_id))
            con.commit()
            finalize_work(con, job_id, tmp, title=f"SimWork · {job['mode']} · {job['track_id']}", duration_sec=dur,
                          meta={"simulated": True, "origin": "system"})
            return "completed"
        # ---- 正式真实链路 ----
        mode = job["mode"]
        note = (job["user_note"] or "")
        duration = float(meta.get("duration") or (180 if mode == "continue_real" else 60))
        note_mode = meta.get("creation_note_mode") or "inspiration_only"
        if mode == "radio_fill" and meta.get("prepared_plan"):
            # P4.1：预置多样化曲目计划（不启动 LLM，每首真实调用 ACE 渲染）
            _pp = dict(meta["prepared_plan"])
            _pp.setdefault("duration_sec", duration)
            res = {"schema_valid": True, "plan": _pp, "model": "none(prepared radio plan)",
                   "source": "prepared_radio_plan(no LLM)", "attempts": 0}
        elif mode == "continue_real" and note_mode == "inspiration_only":
            # 自然续写（默认正式能力）：不调用 LLM 改音乐条件，沿用原曲原始 plan/caption；
            # 用户留言只作为灵感记录保存在 job.user_note / job_messages，不进入音乐条件。
            from dj import parse_track
            _row = con.execute("SELECT * FROM tracks WHERE id=?", (job["track_id"],)).fetchone()
            _tr = parse_track(_row) if _row else {}
            _pl = _tr.get("planned", {}) if isinstance(_tr, dict) else {}
            _cap = _pl.get("caption") or _pl.get("plan_caption") or _tr.get("summary") or ""
            _plan = {"title": f"{_tr.get('title', '续写')} · 自然续写", "style": _pl.get("style"),
                     "mood": _pl.get("mood", []), "tempo_bpm": _pl.get("bpm"), "key": _pl.get("key"),
                     "time_signature": "4", "lead_instrument": _pl.get("lead_instrument"),
                     "supporting_instruments": _pl.get("supporting_instruments", []),
                     "duration_sec": duration, "caption": _cap, "seam_plan": audio_evidence or "",
                     "structure": [], "avoid": [], "_source": "original_condition(natural_continuation)"}
            res = {"schema_valid": True, "plan": _plan, "model": "none(original condition)",
                   "source": "original_track_condition(no LLM)", "attempts": 0}
        else:
            if llm_producer is None:
                con.execute("UPDATE creation_jobs SET status='failed', error='no LLM producer', updated_at=? WHERE id=?", (now(), job_id))
                con.commit(); return "failed"
            try:
                res = llm_producer(profile_text, context, recent or [], direction, note, mode, duration,
                                   audio_evidence=audio_evidence or "")
            except TypeError:
                res = llm_producer(profile_text, context, recent or [], direction, note, mode, duration)
        meta["producer"] = {"model": res.get("model"), "source": res.get("source"),
                            "attempts": res.get("attempts"), "errors": res.get("errors")}
        if res.get("sanitized"):
            meta["producer"]["sanitized"] = res["sanitized"]
        meta["rendered"] = False
        if not res.get("schema_valid"):
            con.execute("UPDATE creation_jobs SET status='failed', error=?, schema_valid=0, meta_json=?, updated_at=? WHERE id=?",
                        (json.dumps(res.get("errors"), ensure_ascii=False), json.dumps(meta, ensure_ascii=False), now(), job_id))
            con.commit(); return "failed"
        # 方案通过语义校验 → 锁定计划（保持 running）
        con.execute("UPDATE creation_jobs SET plan_json=?, schema_valid=1, plan_locked=1, meta_json=?, updated_at=? WHERE id=?",
                    (json.dumps(res["plan"], ensure_ascii=False), json.dumps(meta, ensure_ascii=False), now(), job_id))
        con.commit()
        if renderer is None:
            con.execute("UPDATE creation_jobs SET status='failed', error='no real renderer: 方案已生成但未真实渲染，不标 completed', updated_at=? WHERE id=?",
                        (now(), job_id))
            con.commit(); return "failed"
        if meta.get("cancel_requested"):
            con.execute("UPDATE creation_jobs SET status='cancelled', updated_at=? WHERE id=?", (now(), job_id))
            con.commit(); return "cancelled"
        try:
            jrow = dict(con.execute("SELECT * FROM creation_jobs WHERE id=?", (job_id,)).fetchone())
            jrow["meta_json"] = json.dumps(meta, ensure_ascii=False)
            out = renderer(con, jrow, res["plan"])
        except Exception as e:  # noqa
            con.execute("UPDATE creation_jobs SET status='failed', error=?, updated_at=? WHERE id=?",
                        (f"real render failed: {e!r}", now(), job_id))
            con.commit(); return "failed"
        status = "completed" if out and out.get("work_id") else "failed"
        if status == "completed" and mode == "radio_fill" and out.get("work_id"):
            try:
                ensure_radio_track(con, job_id, out["work_id"], res.get("plan") or {})
            except Exception as e:  # noqa
                import sys; sys.stderr.write(f"[radio] ensure track failed: {e!r}\n")
        return status
    except Exception as e:  # noqa
        con.execute("UPDATE creation_jobs SET status='failed', error=?, updated_at=? WHERE id=?", (repr(e), now(), job_id))
        con.commit()
        return "failed"


def archive_experiments(con):
    """P4.1：把历史实验/系统测试任务标记归档（不删除，可在界面恢复）。"""
    import radio
    n = 0
    for r in con.execute("SELECT id, mode, meta_json, simulated FROM creation_jobs").fetchall():
        try: m = json.loads(r["meta_json"] or "{}")
        except Exception: m = {}
        st = radio.classify_job(r, m)
        if st in ("experiment", "system_test") and not m.get("archived"):
            m["archived"] = True; m["archived_reason"] = f"p4.1 auto archive ({st})"
            con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?", (json.dumps(m, ensure_ascii=False), r["id"]))
            n += 1
    con.commit()
    return n


def run_one_queued(con, **kw):
    """调度器取一个 queued 任务（优先级 priority 升序，再按 rowid 升序）执行；concurrency=1。"""
    r = con.execute("SELECT * FROM creation_jobs WHERE status='queued' ORDER BY priority ASC, rowid ASC LIMIT 1").fetchone()
    if r is None:
        return None
    return execute_job(con, dict(r), **kw)


# ---------------- cache / pinning ----------------
def refresh_cache_entries(con):
    """把库内曲目写入 cache_entries，并计算 pinned（收藏 / 未完成任务依赖 / 作品来源 -> 禁止淘汰）。"""
    rows = con.execute("SELECT id, file_path, duration_sec, liked FROM tracks WHERE in_library=1").fetchall()
    pinned = {}
    for r in con.execute("SELECT id, liked FROM tracks WHERE liked=1").fetchall():
        pinned.setdefault(r["id"], []).append("liked")
    for r in con.execute("SELECT track_id FROM creation_jobs WHERE status IN ('queued','running','interrupted')").fetchall():
        pinned.setdefault(r["track_id"], []).append("active_job_source")
    for r in con.execute("SELECT source_track_id FROM works").fetchall():
        if r["source_track_id"]:
            pinned.setdefault(r["source_track_id"], []).append("work_source")
    ts = now()
    for r in rows:
        fp = ROOT / r["file_path"]
        size = fp.stat().st_size if fp.exists() else 0
        reasons = pinned.get(r["id"], [])
        con.execute("""INSERT INTO cache_entries(track_id,bytes,pinned,pin_reason,updated_at) VALUES(?,?,?,?,?)
                       ON CONFLICT(track_id) DO UPDATE SET bytes=excluded.bytes, pinned=excluded.pinned, pin_reason=excluded.pin_reason, updated_at=excluded.updated_at""",
                    (r["id"], size, 1 if reasons else 0, ",".join(reasons), ts))
    con.commit()
    return pinned


def cache_status(con):
    pinned = refresh_cache_entries(con)
    recent = [r["track_id"] for r in con.execute("SELECT track_id FROM play_events ORDER BY id DESC LIMIT 5").fetchall()]
    rows = con.execute("SELECT id, duration_sec FROM tracks WHERE in_library=1").fetchall()
    avail = [r for r in rows if r["id"] not in recent]
    cached = sum(float(r["duration_sec"] or 0) for r in avail)
    level = "urgent" if cached < CACHE_URGENT else ("low" if cached < CACHE_LOW else "ok")
    return {"cached_playable_seconds": round(cached, 1), "target": CACHE_TARGET, "low_water": CACHE_LOW,
            "urgent": CACHE_URGENT, "level": level, "pinned_track_ids": sorted(pinned),
            "available_track_ids": [r["id"] for r in avail]}


def cache_evict_dry(con):
    """只报告会淘汰的缓存条目（pinned 一律不淘汰；本轮不真正删除库文件）。"""
    st = cache_status(con)
    rows = con.execute("SELECT * FROM cache_entries ORDER BY pinned ASC, updated_at ASC").fetchall()
    evict, keep = [], []
    for r in rows:
        (keep if r["pinned"] else evict).append({"track_id": r["track_id"], "pinned": bool(r["pinned"]),
                                                 "reason": r["pin_reason"], "bytes": r["bytes"]})
    return {"pinned": keep, "evict_candidates": evict, "cache": st["cached_playable_seconds"]}
