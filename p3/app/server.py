#!/usr/bin/env python3
"""NL-003 P3 · 本地 MoodFM 服务 v2（Python + SQLite；localhost:8790）。
合并 P3 增补：Track/PlayEvent/Feedback/ContextSnapshot/CreationJob/Work 分离、播放队列与创作队列分离、
幂等/绑定/恢复、缓存与 pin、相似情境再听、回放定位。API 文档见 p3/API.md。
"""
import json
import sys
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db as DB
from db import init_db, connect, now, kv_get, kv_set, log_event, row_to_dict  # noqa: E402

from dj import parse_track, track_brief, norm_context, select_next, recent_track_ids, score_candidate  # noqa: E402
import llm as producer  # noqa: E402
import store  # noqa: E402
import real_worker  # noqa: E402
import capabilities  # noqa: E402
import cut as cutmod  # noqa: E402
import audioinfo  # noqa: E402
import radio as radio_mod  # noqa: E402
import titles  # noqa: E402
ROOT = real_worker.ROOT

HOST, PORT = "127.0.0.1", 8790
MODES = ("continue_real", "same_direction_new", "play_existing_complete", "radio_fill", "pregenerate")
WORKER = {"wake": threading.Event(), "stop": False}


# ---------------- helpers ----------------
def profile_summary(con):
    rows = con.execute("SELECT * FROM preferences WHERE active=1 ORDER BY scope, context, id").fetchall()
    lines = []
    for r in rows:
        inf = "推断" if r["is_inferred"] else "用户明示"
        ev = json.loads(r["evidence_json"])
        src = ev[0].get("source", "") if ev else ""
        lines.append(f"[{r['scope']}/{r['context']}] {r['direction'].upper()}: {r['statement']} "
                     f"(confidence={r['confidence']:.2f}, {inf}, 证据来源={src})")
    return "\n".join(lines)


def recent_brief(con, n=3):
    rows = con.execute("SELECT * FROM tracks WHERE in_library=1").fetchall()
    tracks = {r["id"]: parse_track(r) for r in rows}
    ids = recent_track_ids(con, n)
    return [track_brief(tracks[i]) for i in ids if i in tracks]


def get_track(con, tid):
    row = con.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
    return parse_track(row) if row else None


def _planned_created_at(t):
    p = t.get("planned") or {}
    if p.get("created_at"):
        return p["created_at"]
    return None


def _can_continue(con, tid):
    try:
        return real_worker.track_session_dir(con, tid) is not None
    except Exception:
        return False


def _played_ids(con):
    try:
        return {r["track_id"] for r in con.execute("SELECT DISTINCT track_id FROM play_events").fetchall()}
    except Exception:
        return set()


def track_to_response(t, con=None, played=None):
    fp = ROOT / t["file_path"] if t.get("file_path") else None
    sil = audioinfo.silence_info_for_path(fp) if fp is not None else {"leading_silence_sec": None, "trailing_silence_sec": None}
    planned = t.get("planned") or {}
    disp = titles.track_display_title(t["id"], t["title"], planned, t.get("source"))
    never = None
    if con is not None:
        if played is None:
            never = con.execute("SELECT COUNT(*) c FROM play_events WHERE track_id=?", (t["id"],)).fetchone()["c"] == 0
        else:
            never = t["id"] not in played
    return {"id": t["id"], "title": t["title"], "display_title": disp, "original_title": t["title"],
            "duration_sec": t["duration_sec"], "file": t["file_path"],
            "source": t["source"], "channel": t["channel"], "genre": t.get("genre_tag"),
            "summary": t["summary"], "pros": t["pros"], "cons": t["cons"], "liked": t["liked"],
            "quality_flags": t["quality_flags"], "planned": t["planned"], "detected": t["detected"],
            "unknown_fields": t["unknown_fields"], "signature_timbres": t["signature_timbres"],
            "motif_tag": t["motif_tag"], "structure_tag": t["structure_tag"],
            "leading_silence_sec": sil.get("leading_silence_sec"), "trailing_silence_sec": sil.get("trailing_silence_sec"),
            "silence_known": bool(sil.get("known")), "never_played": never,
            "is_new_radio": t.get("source") == "P4_radio", "source_type": "radio_fill" if t.get("source") == "P4_radio" else "library",
            "can_continue": _can_continue(con, t["id"]),
            "created_at": (_planned_created_at(t)),
            "audio_url": f"/api/audio/track/{t['id']}"}


def _job_dict(con, row):
    d = store.job_to_dict(row)
    meta = d.get("meta") or {}
    st = radio_mod.classify_job(row, meta)
    d["source_type"] = st
    d["error_user"] = radio_mod.humanize_error(d.get("error")) if d.get("error") else None
    d["archived"] = bool(meta.get("archived"))
    d["display_title"] = meta.get("display_title") or (d.get("plan") or {}).get("title") or d.get("id")
    if d.get("result_work_id"):
        wr = con.execute("SELECT * FROM works WHERE id=?", (d["result_work_id"],)).fetchone()
        if wr is not None:
            d["display_title"] = titles.work_display_title(wr["id"], wr["title"], wr["source_track_id"],
                                                            json.loads(wr["meta_json"] or "{}"))
    if d.get("source_type") in ("experiment", "system_test") and meta.get("archived"):
        d["display_title"] = d["display_title"]
    d["lm_condition_mode"] = meta.get("lm_condition_mode")
    d["cut_sec"] = meta.get("cut_sec")
    return d


def _work_dict(con, row, played=None):
    d = dict(row)
    d["audio_url"] = f"/api/audio/work/{d['id']}"
    try:
        meta = json.loads(d.get("meta_json") or "{}")
    except Exception:
        meta = {}
    d["meta"] = meta
    disp = titles.work_display_title(d["id"], d.get("title"), d.get("source_track_id"), meta)
    d["display_title"] = disp
    d["original_title"] = d.get("title")
    jr = con.execute("SELECT * FROM creation_jobs WHERE id=?", (d.get("creation_job_id"),)).fetchone()
    jm = {}
    if jr is not None:
        try: jm = json.loads(jr["meta_json"] or "{}")
        except Exception: jm = {}
        d["source_type"] = radio_mod.classify_job(jr, jm)
        d["creation_note_mode"] = jm.get("creation_note_mode") or meta.get("creation_note_mode") or "inspiration_only"
        d["archived"] = bool(jm.get("archived") or meta.get("archived"))
        d["user_note"] = jr["user_note"] or ""
    else:
        d["source_type"] = meta.get("source_type") or "unknown"
        d["creation_note_mode"] = meta.get("creation_note_mode") or "inspiration_only"
        d["archived"] = bool(meta.get("archived"))
        d["user_note"] = ""
    src = con.execute("SELECT liked FROM tracks WHERE id=?", (d.get("source_track_id"),)).fetchone() if d.get("source_track_id") else None
    d["is_liked"] = bool(src["liked"]) if src is not None else bool(meta.get("liked"))
    if d.get("source_type") == "radio_fill":
        d["display_title"] = meta.get("display_title") or disp
    # 是否进入「我的作品」默认视图：用户主动创作 + 明确喜欢的历史作品；radio_fill/实验/测试不进
    d["visible_in_works"] = (d.get("source_type") == "user_creation") or bool(d.get("is_liked") and d.get("source_type") in ("experiment", "unknown"))
    # P4.2 完成状态持久化（completed_at / seen_at / first_played_at / dismissed_at）
    d["completed_at"] = d.get("created_at")
    d["seen_at"] = meta.get("seen_at")
    d["dismissed_at"] = meta.get("dismissed_at")
    d["first_played_at"] = meta.get("first_played_at")
    d["duplicate_of"] = meta.get("duplicate_of")
    d["dedupe"] = meta.get("dedupe")
    d["is_duplicate_archived"] = bool(meta.get("archived") and meta.get("duplicate_of"))
    d["unread"] = (d.get("source_type") == "user_creation" and not d.get("archived")
                   and not meta.get("seen_at") and not meta.get("dismissed_at"))
    d.pop("meta_json", None)
    return d


def current_track(con):
    tid = kv_get(con, "current_track")
    return get_track(con, tid) if tid else None


def track_list(con):
    rows = con.execute("SELECT * FROM tracks WHERE in_library=1 ORDER BY CASE WHEN source='P4_radio' THEN 1 ELSE 0 END, source, id").fetchall()
    played = _played_ids(con)
    out = []
    for r in rows:
        t = parse_track(r)
        resp = track_to_response(t, con, played)
        resp.update({"bpm": t["planned"].get("bpm"), "key": t["planned"].get("key"),
                     "lead_instrument": t["planned"].get("lead_instrument"),
                     "context": t["planned"].get("intended_context", [])})
        out.append(resp)
    return out


def direction_hint(con, context):
    cur = current_track(con)
    chosen, best, debug = select_next(con, context, cur["id"] if cur else None)
    if not chosen:
        return {"hint_text": "无可用候选", "suggested_track_id": None, "dj_debug": None}
    p = chosen["planned"]
    hint = (f"建议方向：{p.get('style')}；主奏 {p.get('lead_instrument')}；"
            f"配器 {', '.join(p.get('supporting_instruments', []))}；约 {p.get('bpm')} BPM；{p.get('key')}；"
            f"参考候选 = {chosen['title']}（{chosen['id']}）")
    return {"hint_text": hint, "suggested_track_id": chosen["id"], "dj_debug": debug}


def do_next(con, context=None, source="radio"):
    """下一首：优先消费「下一首播放」(armed, 一次性)，否则走 DJ 选曲。"""
    if context:
        kv_set(con, "current_context", norm_context(context))
    ctx = kv_get(con, "current_context", "evening_work")
    armed = store.pending_armed(con)
    if armed:
        store.consume_armed(con)
        if armed.get("work_id"):
            w = con.execute("SELECT * FROM works WHERE id=?", (armed["work_id"],)).fetchone()
            if w is not None:
                row = con.execute("SELECT * FROM tracks WHERE id=?", (w["source_track_id"],)).fetchone()
                t = parse_track(row) if row is not None else None
                kv_set(con, "current_track", w["source_track_id"])
                log_event(con, "next_armed", {"work_id": w["id"], "source_track": w["source_track_id"]})
                return {"track": track_to_response(t, con) if t else None, "work": _work_dict(con, w), "context": ctx,
                        "inserted": True, "inserted_kind": "work",
                        "debug": {"chosen": w["source_track_id"], "reasons": [{"code": "armed_work_next", "delta": 0}]}}
        elif armed.get("track_id"):
            t = get_track(con, armed["track_id"])
            kv_set(con, "current_track", armed["track_id"])
            log_event(con, "next_armed", {"track_id": armed["track_id"]})
            return {"track": track_to_response(t, con), "context": ctx, "inserted": True, "inserted_kind": "track",
                    "debug": {"chosen": armed["track_id"], "reasons": [{"code": "armed_track_next", "delta": 0}]}}
    cur = current_track(con)
    chosen, best, debug = select_next(con, ctx, cur["id"] if cur else None)
    if not chosen:
        return None
    kv_set(con, "current_track", chosen["id"])
    kv_set(con, "current_track_since", now())
    log_event(con, "next", {"chosen": chosen["id"], "context": ctx, "debug": debug})
    return {"track": track_to_response(chosen, con), "context": ctx, "inserted": False, "debug": debug}


def create_write_song(con, body, ctx):
    if not kv_get(con, "accepting_jobs", True):
        raise PermissionError("app stopped: 不接受新任务（请重启服务）")
    mode = body.get("mode") or "same_direction_new"
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    note_mode = body.get("creation_note_mode") or "inspiration_only"
    cm = capabilities.get_caps(con)["creation_modes"].get(note_mode)
    if not cm or not cm.get("enabled"):
        raise ValueError(f"creation_note_mode not enabled: {note_mode}")
    note_txt = (body.get("note") or "").strip()
    if note_mode == "directed_creation" and not note_txt:
        raise ValueError("directed_creation requires a note")
    if mode == "play_existing_complete":
        tid = body.get("track_id") or kv_get(con, "current_track")
        ev = store.current_play_event(con)
        cands = [r for r in con.execute("SELECT * FROM tracks WHERE in_library=1").fetchall()
                 if parse_track(r)["duration_sec"] and parse_track(r)["duration_sec"] >= 120]
        jid = "job_" + uuid.uuid4().hex[:12]
        meta = {"behavior": "已有完整作品播放（不是实时续写、不是新创作）", "rendered": True,
                "source_track_id": tid, "result_title": parse_track(cands[0])["title"] if cands else None}
        con.execute("""INSERT INTO creation_jobs(id,track_id,mode,user_note,context,status,created_at,updated_at,meta_json,
                        play_event_id,idempotency_key,priority,plan_locked,simulated,result_work_id)
                       VALUES(?,?,?,?,?,'completed',?,?,?,?,?,0,0,0,NULL)""",
                    (jid, tid, mode, (body.get("note") or "").strip(), ctx, now(), now(),
                     json.dumps(meta, ensure_ascii=False), ev["id"] if ev else None,
                     body.get("idempotency_key") or f"{tid}|play_existing|{uuid.uuid4().hex[:6]}", 0))
        if cands:
            con.execute("UPDATE creation_jobs SET result_track_id=? WHERE id=?", (parse_track(cands[0])["id"], jid))
        con.commit()
        return con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone(), False
    tid = body.get("track_id") or kv_get(con, "current_track")
    if not tid:
        raise ValueError("track_id required (no current track tracked at submit)")
    if get_track(con, tid) is None:
        raise KeyError(f"track not found: {tid}")
    ev = store.current_play_event(con)
    pe_id = body.get("play_event_id") or (ev["id"] if ev else None)
    extra = {"trigger_position_sec": float(body.get("position_sec") if body.get("position_sec") is not None
                                            else (ev["position_sec"] if ev else 0.0))}
    for k in ("cut_sec", "duration", "seed"):
        if body.get(k) is not None:
            extra[k] = body[k]
    if mode == "continue_real":
        extra["creation_note_mode"] = note_mode
        extra["lm_condition_mode"] = "directed" if note_mode == "directed_creation" else "inspiration_only"
        extra["user_click_position_sec"] = round(float(extra["trigger_position_sec"]), 2)
        if body.get("cut_sec") is None:
            csel = cutmod.choose_cut(con, tid, get_track(con, tid), duration_sec=None,
                                     click_sec=extra["trigger_position_sec"], target_duration=body.get("duration"))
            extra["cut_sec"] = csel["cut_sec"]
            extra["cut_selection"] = csel
        else:
            csel = cutmod.choose_cut(con, tid, get_track(con, tid), click_sec=extra["trigger_position_sec"])
            cut_v = float(body["cut_sec"])
            csel = dict(csel, cut_sec=round(cut_v, 2), rule="client_supplied",
                        fade_window_sec=[round(cut_v, 2), round(cut_v + cutmod.CROSSFADE_SEC, 2)],
                        user_click_position_sec=round(float(extra["trigger_position_sec"]), 2))
            extra["cut_selection"] = csel
            extra["cut_sec"] = round(cut_v, 2)
        extra["fade_window_sec"] = csel["fade_window_sec"]
    if body.get("simulate_interrupted"):
        extra["simulate_interrupted"] = True
    if mode == "continue_real" and note_mode == "inspiration_only" and body.get("cut_sec") is None:
        # P4.2：自然续写相同规格（同曲/同切点/同 seed/同时长，留言不进入音乐条件）→ 复用已有作品，不重复渲染
        dur_req = float(body.get("duration") or 180)
        for r in con.execute("""SELECT j.*, w.id AS wid, w.duration_sec AS wdur, w.meta_json AS wmeta
                                FROM creation_jobs j JOIN works w ON w.id=j.result_work_id
                                WHERE j.mode='continue_real' AND j.status='completed' AND j.track_id=?
                                ORDER BY j.created_at""", (tid,)).fetchall():
            try:
                jm = json.loads(r["meta_json"] or "{}"); wm = json.loads(r["wmeta"] or "{}")
            except Exception:
                continue
            if wm.get("archived"): continue
            if (jm.get("creation_note_mode") or "inspiration_only") != "inspiration_only": continue
            if jm.get("lm_condition_mode") not in (None, "inspiration_only"): continue
            if abs(float(jm.get("cut_sec") or -1) - float(extra.get("cut_sec") or -2)) > 0.01: continue
            if abs(float(r["wdur"] or 0) - dur_req) > 1.2: continue
            note2 = (body.get("note") or "").strip()
            jid = "job_" + uuid.uuid4().hex[:12]
            meta2 = dict(extra)
            meta2.update({"rendered": True, "simulated": False, "reused_existing_work": True,
                          "duplicate_of": r["wid"], "dedupe": "same_natural_continuation_spec",
                          "work_id": r["wid"], "reused_job_id": r["id"],
                          "producer": {"model": "none(reused existing work)", "source": "dedupe:naturalspec", "attempts": 0}})
            con.execute("""INSERT INTO creation_jobs(id,track_id,mode,user_note,context,status,created_at,updated_at,meta_json,
                            schema_valid,result_work_id,play_event_id,idempotency_key,priority,plan_locked,simulated)
                           VALUES(?,?,?,?,?,'completed',?,?,?,1,?,?,?,?,0,0)""",
                        (jid, tid, mode, note2, ctx, now(), now(), json.dumps(meta2, ensure_ascii=False),
                         r["wid"], pe_id, body.get("idempotency_key") or f"{tid}|reuse|{uuid.uuid4().hex[:6]}",
                         int(body.get("priority") or 0)))
            con.commit()
            if note2:
                try: store.add_job_message(con, jid, note2)
                except Exception: pass
            return con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone(), True
    job, dedup = store.create_job(con, tid, mode, (body.get("note") or "").strip(), ctx,
                                  play_event_id=pe_id, idempotency_key=body.get("idempotency_key"),
                                  priority=body.get("priority"), simulated=bool(body.get("simulated")),
                                  extra_meta=extra)
    return con.execute("SELECT * FROM creation_jobs WHERE id=?", (job["id"],)).fetchone(), dedup


def scheduler_loop():
    while not WORKER["stop"]:
        try:
            con = connect()
            try:
                if kv_get(con, "accepting_jobs", True) and kv_get(con, "worker_hold", False) is not True:
                    running = con.execute("SELECT id FROM creation_jobs WHERE status='running' LIMIT 1").fetchone()
                    if running is None:
                        r = con.execute("SELECT * FROM creation_jobs WHERE status='queued' ORDER BY priority ASC, rowid ASC LIMIT 1").fetchone()
                        if r is not None:
                            j = dict(r)
                            ctx = j.get("context") or kv_get(con, "current_context", "evening_work")
                            prof = profile_summary(con)
                            rec = recent_brief(con, 3)
                            try:
                                hint = direction_hint(con, ctx)["hint_text"]
                            except Exception:
                                hint = ""
                            evidence_text = ""
                            if j["mode"] == "continue_real" and not j["simulated"]:
                                try:
                                    meta = json.loads(j.get("meta_json") or "{}")
                                    cut = float(meta.get("cut_sec") or 56.0)
                                    tr = real_worker._track(con, j["track_id"])
                                    _, evidence_text = real_worker.seam_evidence(tr, cut)
                                except Exception as e:  # noqa
                                    evidence_text = ""
                            store.execute_job(con, j, llm_producer=producer.produce_plan, profile_text=prof,
                                              recent=rec, direction=hint, context=ctx,
                                              renderer=real_worker.render_job, audio_evidence=evidence_text)
                # P4.1：自动新音乐补充（按库存指标 + 玩家活跃 + 上限；用户任务优先/并发 1）
                if kv_get(con, "accepting_jobs", True):
                    try:
                        radio_mod.tick(con)
                    except Exception as e:  # noqa
                        sys.stderr.write(f"[radio.tick] {e!r}\n")
            finally:
                con.close()
        except Exception as e:  # noqa
            sys.stderr.write(f"[scheduler] {e!r}\n")
        time.sleep(0.25)


class Handler(BaseHTTPRequestHandler):
    server_version = "MoodFM-P3/0.2"

    def log_message(self, fmt, *args):
        sys.stderr.write("[p3 server] " + (fmt % args) + "\n")

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, fp: Path, ctype: str):
        data = fp.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            raw = self.rfile.read(n)
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8")
            v = json.loads(raw)
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._send(204, {})

    # ================= GET =================
    def do_GET(self):
        path, _, qs = self.path.partition("?")
        q = {}
        for kv in qs.split("&"):
            if "=" in kv:
                k, v = kv.split("=", 1); q[k] = v
        con = connect()
        try:
            if path == "/api/health":
                try:
                    urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2).read(); ollama = True
                except Exception:
                    ollama = False
                pinfo = producer.active_model()
                return self._send(200, {"ok": True, "service": "moodfm-p3", "version": "0.2", "time": now(),
                                        "db": str(DB.DB_PATH), "ollama": ollama, "producer_model": pinfo["model"],
                                        "producer": pinfo,
                                        "accepting_jobs": bool(kv_get(con, "accepting_jobs", True)),
                                        "playback_paused": bool(kv_get(con, "playback_paused", False))})
            if path == "/api/capabilities":
                caps = capabilities.get_caps(con)
                try:
                    gapcfg = json.loads((ROOT / "p3/config/track_gap.json").read_text(encoding="utf-8"))
                    caps["track_gap_sec"] = float(gapcfg.get("track_gap_sec", 2.5))
                except Exception:
                    caps["track_gap_sec"] = 2.5
                caps["auto_radio_fill"] = radio_mod.enabled(con)
                caps["radio"] = {"new_music_target": radio_mod.load_cfg()["new_music_target"],
                                 "new_music_low_water": radio_mod.load_cfg()["new_music_low_water"]}
                return self._send(200, caps)
            if path in ("/", "/index.html"):
                fp = ROOT / "p3/frontend/index.html"
                if fp.exists():
                    return self._send_static(fp, "text/html; charset=utf-8")
                return self._send(404, {"error": "frontend not built"})
            if path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            if path == "/api/radio/status":
                return self._send(200, radio_mod.metrics(con))
            if path == "/api/radio/history":
                m = radio_mod.metrics(con)
                return self._send(200, {"generation": m["generation"], "fresh_radio_inventory": m["fresh_radio_inventory"],
                                        "last10_plays": m["last10_plays"]})
            if path == "/api/current/peek-next":
                ctx = norm_context(q.get("context") or kv_get(con, "current_context", "evening_work"))
                armed = store.pending_armed(con)
                if armed:
                    if armed.get("work_id"):
                        w = con.execute("SELECT * FROM works WHERE id=?", (armed["work_id"],)).fetchone()
                        if w is not None:
                            wd = _work_dict(con, w)
                            sil = audioinfo.silence_info_for_path(ROOT / wd["file_path"])
                            return self._send(200, {"kind": "work", "inserted": True, "inserted_kind": "work", "work": wd,
                                                    "display_title": wd["display_title"], "leading_silence_sec": sil.get("leading_silence_sec"),
                                                    "duration_sec": wd["duration_sec"]})
                    elif armed.get("track_id"):
                        t = get_track(con, armed["track_id"])
                        if t:
                            resp = track_to_response(t, con)
                            return self._send(200, {"kind": "track", "inserted": True, "inserted_kind": "track", "track": resp,
                                                    "display_title": resp["display_title"], "leading_silence_sec": resp.get("leading_silence_sec"),
                                                    "duration_sec": resp["duration_sec"]})
                cur = current_track(con)
                chosen, best, debug = select_next(con, ctx, cur["id"] if cur else None, log=False)
                if not chosen:
                    return self._send(200, {"kind": None, "inserted": False, "track": None, "display_title": None,
                                            "leading_silence_sec": None})
                resp = track_to_response(chosen, con)
                return self._send(200, {"kind": "track", "inserted": False, "inserted_kind": None, "track": resp,
                                        "display_title": resp["display_title"], "leading_silence_sec": resp.get("leading_silence_sec"),
                                        "duration_sec": resp["duration_sec"], "preview": True})
            if path == "/api/tracks":
                return self._send(200, {"tracks": track_list(con)})
            if path.startswith("/api/tracks/") and path.endswith("/works"):
                tid = path[len("/api/tracks/"):-len("/works")]
                rows = con.execute("SELECT * FROM works WHERE source_track_id=? ORDER BY created_at DESC", (tid,)).fetchall()
                ws = [_work_dict(con, r) for r in rows]
                return self._send(200, {"track_id": tid, "works": ws})
            if path.startswith("/api/tracks/"):
                tid = path[len("/api/tracks/"):]
                t = get_track(con, tid)
                if not t:
                    return self._send(404, {"error": "track not found"})
                return self._send(200, track_to_response(t, con))
            if path == "/api/current":
                cur = current_track(con)
                return self._send(200, {"current": track_to_response(cur, con) if cur else None,
                                        "context": kv_get(con, "current_context", "evening_work"),
                                        "since": kv_get(con, "current_track_since"),
                                        "play_event": store.current_play_event(con),
                                        "armed_next": store.pending_armed(con),
                                        "playback_paused": bool(kv_get(con, "playback_paused", False))})
            if path == "/api/history":
                lim = int(q.get("limit", 50))
                rows = con.execute("""SELECT pe.*, t.title, t.file_path FROM play_events pe LEFT JOIN tracks t ON t.id=pe.track_id
                                      ORDER BY pe.id DESC LIMIT ?""", (lim,)).fetchall()
                return self._send(200, {"history": [dict(r) for r in rows]})
            if path == "/api/play-events":
                rows = con.execute("SELECT * FROM play_events ORDER BY id DESC LIMIT 100").fetchall()
                return self._send(200, {"play_events": [dict(r) for r in rows]})
            if path.startswith("/api/play-events/"):
                pid = path[len("/api/play-events/"):]
                r = con.execute("SELECT * FROM play_events WHERE id=?", (pid,)).fetchone()
                if not r:
                    return self._send(404, {"error": "play event not found"})
                return self._send(200, dict(r))
            if path == "/api/feedback":
                rows = con.execute("SELECT * FROM feedback ORDER BY id DESC LIMIT 100").fetchall()
                return self._send(200, {"feedback": [dict(r) for r in rows]})
            if path == "/api/favorites":
                rows = con.execute("SELECT * FROM tracks WHERE liked=1").fetchall()
                lbs = [r for r in con.execute("SELECT * FROM feedback WHERE kind='like' ORDER BY id DESC LIMIT 50").fetchall()]
                return self._send(200, {"favorites": [track_to_response(parse_track(r), con) for r in rows],
                                        "like_feedback": [dict(x) for x in lbs]})
            if path == "/api/preferences":
                rows = con.execute("SELECT * FROM preferences WHERE active=1 ORDER BY scope, context, id").fetchall()
                prefs = []
                for r in rows:
                    d = row_to_dict(r); d["evidence"] = json.loads(d.pop("evidence_json")); d["is_inferred"] = bool(d["is_inferred"])
                    prefs.append(d)
                grouped = {}
                for p in prefs:
                    grouped.setdefault(p["scope"], []).append(p)
                return self._send(200, {"count": len(prefs), "by_scope": grouped, "all": prefs})
            if path == "/api/dj/debug":
                rows = con.execute("SELECT * FROM dj_log ORDER BY id DESC LIMIT 20").fetchall()
                out = []
                for r in rows:
                    d = row_to_dict(r); d["reasons"] = json.loads(d.pop("reasons_json")); d["candidates"] = json.loads(d.pop("candidates_json")); out.append(d)
                return self._send(200, {"log": out})
            if path == "/api/messages":
                rows = con.execute("SELECT * FROM job_messages ORDER BY id DESC LIMIT 100").fetchall()
                old = con.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 50").fetchall()
                return self._send(200, {"job_messages": [dict(r) for r in rows], "legacy_messages": [dict(r) for r in old]})
            if path == "/api/play-queue":
                rows = con.execute("SELECT * FROM play_queue ORDER BY id DESC LIMIT 30").fetchall()
                return self._send(200, {"pending": store.pending_armed(con), "queue": [dict(r) for r in rows]})
            if path == "/api/works":
                rows = con.execute("SELECT * FROM works ORDER BY created_at DESC").fetchall()
                ws = [_work_dict(con, r) for r in rows]
                return self._send(200, {"works": ws})
            if path.startswith("/api/works/"):
                wid = path[len("/api/works/"):]
                r = con.execute("SELECT * FROM works WHERE id=?", (wid,)).fetchone()
                if not r:
                    return self._send(404, {"error": "work not found"})
                return self._send(200, _work_dict(con, r))
            if path == "/api/jobs":
                flt = q.get("filter") or q.get("state")
                if flt == "active":
                    rows = con.execute("SELECT * FROM creation_jobs WHERE status IN ('queued','running') ORDER BY priority ASC, rowid ASC").fetchall()
                elif flt in ("recoverable", "interrupted"):
                    rows = con.execute("SELECT * FROM creation_jobs WHERE status='interrupted' ORDER BY rowid ASC").fetchall()
                elif flt == "completed":
                    rows = con.execute("SELECT * FROM creation_jobs WHERE status='completed' ORDER BY created_at DESC LIMIT 100").fetchall()
                else:
                    rows = con.execute("SELECT * FROM creation_jobs ORDER BY created_at DESC, rowid DESC LIMIT 100").fetchall()
                return self._send(200, {"jobs": [_job_dict(con, r) for r in rows]})
            if path.startswith("/api/jobs/") and path.endswith("/messages"):
                jid = path[len("/api/jobs/"):-len("/messages")]
                rows = con.execute("SELECT * FROM job_messages WHERE job_id=? ORDER BY id", (jid,)).fetchall()
                return self._send(200, {"job_id": jid, "messages": [dict(r) for r in rows]})
            if path.startswith("/api/jobs/"):
                jid = path[len("/api/jobs/"):]
                j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone()
                if not j:
                    return self._send(404, {"error": "job not found"})
                d = _job_dict(con, j)
                msgs = con.execute("SELECT * FROM job_messages WHERE job_id=? ORDER BY id", (jid,)).fetchall()
                d["messages"] = [dict(m) for m in msgs]
                return self._send(200, d)
            if path.startswith("/api/context-snapshots/"):
                sid = path[len("/api/context-snapshots/"):]
                r = con.execute("SELECT * FROM context_snapshots WHERE id=?", (sid,)).fetchone()
                if not r:
                    return self._send(404, {"error": "snapshot not found"})
                d = dict(r); d["prefs_digest"] = json.loads(d.pop("prefs_digest_json")); d["recent_tracks"] = json.loads(d.pop("recent_tracks_json"))
                return self._send(200, d)
            if path == "/api/replay-point":
                return self._send(200, replay_point(con, q))
            if path == "/api/cache/status":
                cs = store.cache_status(con)
                try:
                    m = radio_mod.metrics(con)
                    cs.update({"library": m["library"], "recent_inventory": m["recent_inventory"],
                               "new_inventory": m["new_inventory"], "fresh_radio_inventory": m["fresh_radio_inventory"],
                               "queue_remaining_sec": m["queue_remaining_sec"], "auto_radio_fill": m["auto_radio_fill"],
                               "note": "P4.1: 旧 cached_playable_seconds 是历史口径（总时长），库存判断请用 library/recent_inventory/new_inventory"})
                except Exception as e:
                    cs["metrics_error"] = repr(e)
                return self._send(200, cs)
            if path == "/api/app/state":
                return self._send(200, {"accepting_jobs": bool(kv_get(con, "accepting_jobs", True)),
                                        "worker_hold": bool(kv_get(con, "worker_hold", False)),
                                        "playback_paused": bool(kv_get(con, "playback_paused", False)),
                                        "context": kv_get(con, "current_context", "evening_work"),
                                        "current_track": kv_get(con, "current_track")})
            if path.startswith("/api/audio/track/") or path.startswith("/api/audio/work/"):
                kind, _, key = path[len("/api/audio/"):].partition("/")
                if kind == "track":
                    t = get_track(con, key)
                    fp = ROOT / t["file_path"] if t else None
                else:
                    w = con.execute("SELECT * FROM works WHERE id=?", (key,)).fetchone()
                    fp = ROOT / w["file_path"] if w else None
                if fp is None or not fp.exists():
                    return self._send(404, {"error": "audio not found"})
                return self._send_file(fp)
            return self._send(404, {"error": "not found", "path": path})
        except Exception as e:  # noqa
            return self._send(500, {"error": repr(e)})
        finally:
            con.close()

    def _send_file(self, fp: Path):
        """支持 Range 的 WAV 音频响应（浏览器可拖动）。"""
        size = fp.stat().st_size
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng and rng.startswith("bytes="):
            try:
                a, _, b = rng[6:].partition("-")
                start = int(a) if a else 0
                end = int(b) if b else size - 1
                end = min(end, size - 1)
            except Exception:
                start, end = 0, size - 1
        length = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        with fp.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    # ================= POST =================
    def do_POST(self):
        path = self.path.split("?")[0]
        body = self._body()
        con = connect()
        try:
            if path == "/api/context":
                ctx = norm_context(body.get("context"))
                kv_set(con, "current_context", ctx)
                n = store.cancel_armed(con, reason="context_changed")  # 改变频道：取消未播的插播意图
                log_event(con, "context_set", {"context": ctx, "armed_cancelled": n})
                return self._send(200, {"ok": True, "context": ctx, "armed_cancelled": n})
            if path == "/api/current/next":
                res = do_next(con, body.get("context"))
                if res is None:
                    return self._send(404, {"error": "no candidate"})
                return self._send(200, res)
            if path == "/api/current/select":
                tid = body.get("track_id")
                if not tid or get_track(con, tid) is None:
                    return self._send(404, {"error": "track not found"})
                store.cancel_armed(con, reason="manual_select")
                kv_set(con, "current_track", tid)
                log_event(con, "select", {"track_id": tid})
                return self._send(200, {"track": track_to_response(get_track(con, tid), con), "armed_cancelled": True})
            if path == "/api/current/prev":
                cur = current_track(con)
                ids = recent_track_ids(con, 5)
                if cur and cur["id"] in ids:
                    idx = ids.index(cur["id"]); target = ids[idx + 1] if idx + 1 < len(ids) else None
                else:
                    target = ids[0] if ids else None
                if not target:
                    return self._send(404, {"error": "no previous track"})
                store.cancel_armed(con, reason="prev_switched")
                kv_set(con, "current_track", target)
                log_event(con, "prev", {"chosen": target})
                return self._send(200, {"track": track_to_response(get_track(con, target))})
            if path == "/api/play":
                action = body.get("action", "progress")
                if action == "play_start":
                    radio_mod.marker_activity(con)
                    kv_set(con, "playback_paused", False)
                    tid = body.get("track_id") or kv_get(con, "current_track")
                    if not tid or get_track(con, tid) is None:
                        return self._send(400, {"error": "no track; call /api/current/next first or pass track_id"})
                    pe, snap = store.start_play(con, tid, position_sec=float(body.get("position_sec") or 0), source=body.get("source", "client"),
                                                context=body.get("context"))
                    return self._send(200, {"ok": True, "play_event_id": pe, "context_snapshot_id": snap, "track_id": tid,
                                            "context": kv_get(con, "current_context")})
                if action in ("progress", "skip", "complete", "ended"):
                    radio_mod.marker_activity(con)
                    pe = store.update_progress(con, position_sec=body.get("position_sec"), played_sec=body.get("played_sec"),
                                               ended=action in ("skip", "complete", "ended"),
                                               action=("complete" if action == "ended" else action))
                    if pe is None and action == "progress":
                        tid = body.get("track_id") or kv_get(con, "current_track")
                        if not tid:
                            return self._send(400, {"error": "no active play_event"})
                        pe, _ = store.start_play(con, tid, position_sec=float(body.get("position_sec") or 0), source="implicit_progress")
                    return self._send(200, {"ok": True, "play_event_id": pe, "action": action})
                return self._send(400, {"error": "action must be play_start|progress|skip|complete|ended"})
            if path.startswith("/api/play-events/") and path.endswith("/note"):
                pid = path[len("/api/play-events/"):-len("/note")]
                note = (body.get("note") or body.get("text") or "")
                r = con.execute("SELECT * FROM play_events WHERE id=?", (pid,)).fetchone()
                if not r:
                    return self._send(404, {"error": "play event not found"})
                con.execute("UPDATE play_events SET note=? WHERE id=?", (note, pid))
                con.commit()
                store.add_feedback(con, "note", track_id=r["track_id"], play_event_id=int(pid), value={"note": note},
                                   position_sec=r["position_sec"], note=note, origin="user")
                return self._send(200, {"ok": True, "play_event_id": int(pid), "note": note})
            if path == "/api/like":
                tid = body.get("track_id") or kv_get(con, "current_track")
                if not tid or get_track(con, tid) is None:
                    return self._send(400, {"error": "track_id required (no current track)"})
                liked = bool(body.get("liked", True))
                con.execute("UPDATE tracks SET liked=? WHERE id=?", (int(liked), tid))
                con.commit()
                pe_id = body.get("play_event_id")
                fb = store.add_feedback(con, "like" if liked else "unlike", track_id=tid, play_event_id=pe_id,
                                        value={"liked": liked}, position_sec=body.get("position_sec"), origin="user")
                ts = now()
                stmt = f"用户主动{'喜欢' if liked else '取消喜欢'}曲目：{tid}"
                con.execute("""INSERT INTO preferences(attribute,direction,statement,context,scope,evidence_json,confidence,is_inferred,active,created_at,updated_at)
                               VALUES('favorite_track',?,?,?,'current_explicit',?,0.9,0,1,?,?)""",
                            ("like" if liked else "neutral", stmt, kv_get(con, "current_context", "evening_work"),
                             json.dumps([{"source": "api /api/like", "track_id": tid, "liked": liked, "feedback_id": fb,
                                          "play_event_id": pe_id}], ensure_ascii=False), ts, ts))
                con.commit()
                return self._send(200, {"ok": True, "track_id": tid, "liked": liked, "feedback_id": fb,
                                        "play_event_id": pe_id})
            if path == "/api/context" or path == "/api/context-snapshots":
                return self._send(400, {"error": "use POST /api/context"})
            if path == "/api/preferences":
                scope = body.get("scope") or "current_explicit"
                if scope not in ("long_term", "context", "recent_fatigue", "current_explicit"):
                    return self._send(400, {"error": "invalid scope"})
                direction = body.get("direction") or "like"
                statement = (body.get("statement") or "").strip()
                if not statement:
                    return self._send(400, {"error": "statement required"})
                ts = now()
                cur = con.execute("""INSERT INTO preferences(attribute,direction,statement,context,scope,evidence_json,confidence,is_inferred,active,created_at,updated_at)
                                     VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                                  (body.get("attribute") or "user_note", direction, statement, body.get("context", "global"), scope,
                                   json.dumps(body.get("evidence") or [{"source": "user", "note": statement}], ensure_ascii=False),
                                   float(body.get("confidence", 0.7)), int(body.get("is_inferred", 0)), ts, ts))
                con.commit()
                return self._send(200, {"ok": True, "id": cur.lastrowid})
            if path == "/api/notes":
                text = (body.get("text") or "").strip()
                if not text:
                    return self._send(400, {"error": "text required"})
                if body.get("job_id"):
                    m = store.add_job_message(con, body["job_id"], text)
                    return self._send(200, {"ok": True, "job_message": m, "bound": "job", "job_id": body["job_id"]})
                ev = store.current_play_event(con)
                tid = body.get("track_id") or (ev["track_id"] if ev else None)
                if not tid:
                    return self._send(400, {"error": "no current track/play event; pass track_id or job_id"})
                cur = con.execute("INSERT INTO messages(track_id,text,context,created_at) VALUES(?,?,?,?)",
                                  (tid, text, kv_get(con, "current_context", "evening_work"), now()))
                con.commit()
                fb = store.add_feedback(con, "note", track_id=tid, value={"text": text}, note=text, origin="user")
                return self._send(200, {"ok": True, "message_id": cur.lastrowid, "feedback_id": fb, "track_id": tid,
                                        "play_event_id": ev["id"] if ev else None})
            if path == "/api/notes-jobs":
                text = (body.get("text") or "").strip()
                return self._send(400, {"error": "use POST /api/notes with job_id or POST /api/jobs/{id}/message"})
            if path == "/api/write-song":
                try:
                    job, dedup = create_write_song(con, body, kv_get(con, "current_context", "evening_work"))
                except PermissionError as e:
                    return self._send(409, {"error": str(e)})
                except (ValueError, KeyError) as e:
                    return self._send(400, {"error": str(e)})
                WORKER["wake"].set()
                d = store.job_to_dict(job)
                d["deduplicated"] = dedup
                return self._send(200, {"job": d})
            if path.startswith("/api/jobs/") and path.endswith("/message"):
                jid = path[len("/api/jobs/"):-len("/message")]
                text = (body.get("text") or "").strip()
                if not text:
                    return self._send(400, {"error": "text required"})
                try:
                    m = store.add_job_message(con, jid, text)
                except KeyError:
                    return self._send(404, {"error": "job not found"})
                return self._send(200, {"ok": True, "message": m})
            if path.startswith("/api/jobs/") and path.endswith("/resume"):
                jid = path[len("/api/jobs/"):-len("/resume")]
                try:
                    j, mode = store.resume_job(con, jid)
                except KeyError:
                    return self._send(404, {"error": "job not found"})
                WORKER["wake"].set()
                jr = con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone()
                resp = {"ok": True, "resume_mode": mode, "job": _job_dict(con, jr) if jr is not None else j}
                if mode == "already_completed":
                    resp["message_user"] = "已有对应的成功作品，已为你关联展示，不会重复生成。"
                    if isinstance(j, dict) and j.get("duplicate_work_id"):
                        resp["duplicate_work_id"] = j["duplicate_work_id"]
                        resp["duplicate_job_id"] = j.get("duplicate_job_id")
                elif mode == "rerun_from_inputs":
                    resp["message_user"] = "已按当前版本重新排队，保留原始片段、留言与上下文。"
                return self._send(200, resp)
            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                jid = path[len("/api/jobs/"):-len("/cancel")]
                j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone()
                if not j:
                    return self._send(404, {"error": "job not found"})
                if j["status"] in ("queued", "interrupted"):
                    con.execute("UPDATE creation_jobs SET status='cancelled', updated_at=? WHERE id=?", (now(), jid))
                elif j["status"] == "running":
                    meta = json.loads(j["meta_json"] or "{}"); meta["cancel_requested"] = True
                    con.execute("UPDATE creation_jobs SET meta_json=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), jid))
                con.commit()
                return self._send(200, {"ok": True, "job": store.job_to_dict(con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone())})
            if path == "/api/play-queue/next":
                if not body.get("track_id") and not body.get("work_id"):
                    return self._send(400, {"error": "track_id or work_id required"})
                qid = store.arm_next(con, body.get("track_id"), body.get("work_id"))
                return self._send(200, {"ok": True, "queue_id": qid, "pending": store.pending_armed(con)})
            if path == "/api/play-queue/cancel":
                n = store.cancel_armed(con, reason="user_cancelled")
                return self._send(200, {"ok": True, "cancelled": n})
            if path == "/api/similar-session":
                res = similar_session(con, body)
                if res is None:
                    return self._send(404, {"error": "no candidate"})
                return self._send(200, res)
            if path == "/api/cache/evict-dry":
                return self._send(200, store.cache_evict_dry(con))
            if path == "/api/cache/refill":
                job, dedup = store.create_job(con, body.get("track_id") or kv_get(con, "current_track") or "p3_bossa",
                                              "radio_fill", "cache low-water refill", kv_get(con, "current_context", "evening_work"),
                                              idempotency_key=body.get("idempotency_key"),
                                              priority=store.PRIORITY["radio_fill"], simulated=bool(body.get("simulated", True)))
                WORKER["wake"].set()
                return self._send(200, {"ok": True, "job": store.job_to_dict(job), "deduplicated": dedup})
            if path == "/api/auto-radio":
                en = bool(body.get("enabled", not radio_mod.enabled(con)))
                radio_mod.set_enabled(con, en)
                return self._send(200, {"ok": True, "auto_radio_fill": en, "status": radio_mod.metrics(con)})
            if path.startswith("/api/jobs/") and (path.endswith("/archive") or path.endswith("/restore")):
                jid, act = path[len("/api/jobs/"):].rsplit("/", 1)
                jr = con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone()
                if jr is None:
                    return self._send(404, {"error": "job not found"})
                meta = json.loads(jr["meta_json"] or "{}")
                if act == "archive":
                    meta["archived"] = True; meta["archived_reason"] = "user_archive"
                else:
                    meta.pop("archived", None); meta.pop("archived_reason", None)
                con.execute("UPDATE creation_jobs SET meta_json=?, updated_at=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), now(), jid))
                con.commit()
                return self._send(200, {"ok": True, "archived": bool(meta.get("archived")), "job": _job_dict(con, con.execute("SELECT * FROM creation_jobs WHERE id=?", (jid,)).fetchone())})
            if path.startswith("/api/works/") and path.endswith("/mark"):
                wid = path[len("/api/works/"):-len("/mark")]
                wr = con.execute("SELECT * FROM works WHERE id=?", (wid,)).fetchone()
                if wr is None:
                    return self._send(404, {"error": "work not found"})
                wm = json.loads(wr["meta_json"] or "{}")
                act = body.get("action")
                ts = now()
                if act == "seen":
                    wm.setdefault("seen_at", ts)
                elif act == "dismiss":
                    wm.setdefault("dismissed_at", ts); wm.setdefault("seen_at", ts)
                elif act == "played":
                    wm.setdefault("first_played_at", ts); wm.setdefault("seen_at", ts)
                elif act == "unseen":   # 仅用于恢复未读状态（不常用）
                    wm.pop("seen_at", None); wm.pop("dismissed_at", None)
                else:
                    return self._send(400, {"error": "action must be seen|dismiss|played|unseen"})
                con.execute("UPDATE works SET meta_json=? WHERE id=?", (json.dumps(wm, ensure_ascii=False), wid))
                con.commit()
                return self._send(200, {"ok": True, "work": _work_dict(con, con.execute("SELECT * FROM works WHERE id=?", (wid,)).fetchone())})
            if path == "/api/admin/archive-experiments":
                n = store.archive_experiments(con)
                return self._send(200, {"ok": True, "archived": n})
            if path in ("/api/playback/pause", "/api/playback/resume"):
                kv_set(con, "playback_paused", path.endswith("pause"))
                if path.endswith("resume"):
                    radio_mod.marker_activity(con)
                # 暂停音乐：只暂停播放；已提交创作继续（scheduler 不受影响）
                return self._send(200, {"ok": True, "playback_paused": kv_get(con, "playback_paused", False),
                                        "jobs_continue": True})
            if path == "/api/app/lifecycle":
                action = body.get("action")
                if action == "minimize":
                    return self._send(200, {"ok": True, "state": "collapsed", "playback_continues": True, "jobs_continue": True})
                if action == "pause_music":
                    kv_set(con, "playback_paused", True)
                    return self._send(200, {"ok": True, "playback_paused": True, "jobs_continue": True})
                if action == "quit":
                    kv_set(con, "accepting_jobs", False)
                    kv_set(con, "worker_hold", True)
                    kv_set(con, "playback_paused", True)
                    kv_set(con, "server_state", "stopped")
                    log_event(con, "lifecycle_quit", {})
                    return self._send(200, {"ok": True, "state": "stopped", "accepting_jobs": False,
                                            "note": "停止新任务、保存状态、释放独占推理资源（本轮无重型推理在跑）；重启服务恢复"})
                return self._send(400, {"error": "action must be minimize|pause_music|quit"})
            return self._send(404, {"error": "not found", "path": path})
        except Exception as e:  # noqa
            return self._send(500, {"error": repr(e)})
        finally:
            con.close()


def replay_point(con, q):
    """从收藏/创作/播放时间点前约 10 s 回放：返回 track/file/position/start_sec。"""
    lead = float(q.get("lead", 10))
    pos = None; tid = None; basis = {}
    if q.get("feedback_id"):
        f = con.execute("SELECT * FROM feedback WHERE id=?", (q["feedback_id"],)).fetchone()
        if not f:
            raise KeyError("feedback not found")
        tid = f["track_id"]; pos = f["position_sec"]
        if f["play_event_id"]:
            pe = con.execute("SELECT * FROM play_events WHERE id=?", (f["play_event_id"],)).fetchone()
            if pe:
                pos = f["position_sec"] if f["position_sec"] is not None else pe["position_sec"]
                tid = tid or pe["track_id"]
        basis = {"feedback_id": int(q["feedback_id"]), "kind": f["kind"]}
    elif q.get("job_id"):
        j = con.execute("SELECT * FROM creation_jobs WHERE id=?", (q["job_id"],)).fetchone()
        if not j:
            raise KeyError("job not found")
        tid = j["track_id"]
        meta = json.loads(j["meta_json"] or "{}")
        pos = meta.get("trigger_position_sec")
        if j["play_event_id"]:
            pe = con.execute("SELECT * FROM play_events WHERE id=?", (j["play_event_id"],)).fetchone()
            if pe and pos is None:
                pos = pe["position_sec"]
        basis = {"job_id": q["job_id"]}
    elif q.get("play_event_id"):
        pe = con.execute("SELECT * FROM play_events WHERE id=?", (q["play_event_id"],)).fetchone()
        if not pe:
            raise KeyError("play event not found")
        tid = pe["track_id"]; pos = pe["position_sec"]; basis = {"play_event_id": int(q["play_event_id"])}
    elif q.get("track_id"):
        tid = q["track_id"]; pos = 0.0; basis = {"track_id": tid, "default_position": True}
    else:
        raise KeyError("need feedback_id | job_id | play_event_id | track_id")
    t = get_track(con, tid) if tid else None
    if t is None:
        raise KeyError("track not found")
    pos = float(pos or 0.0)
    start = max(0.0, pos - lead)
    return {"track_id": tid, "file": t["file_path"], "position_sec": round(pos, 2),
            "lead_sec": lead, "start_sec": round(start, 2), "basis": basis,
            "note": "仅返回回放起点信息（不裁剪音频文件）"}


def similar_session(con, body):
    """「再听这样的音乐」：以历史曲目/其情境快照作一次临时选曲参考，同时继续应用当前短期多样性约束。"""
    src_tid = body.get("track_id"); snap_id = body.get("context_snapshot_id")
    if body.get("play_event_id"):
        pe = con.execute("SELECT * FROM play_events WHERE id=?", (body["play_event_id"],)).fetchone()
        if not pe:
            raise KeyError("play event not found")
        src_tid = src_tid or pe["track_id"]; snap_id = snap_id or pe["context_snapshot_id"]
    if not src_tid:
        raise KeyError("track_id or play_event_id required")
    snap = con.execute("SELECT * FROM context_snapshots WHERE id=?", (snap_id,)).fetchone() if snap_id else None
    ctx = norm_context(body.get("context") or (snap["context"] if snap else kv_get(con, "current_context", "relax")))
    rows = {r["id"]: parse_track(r) for r in con.execute("SELECT * FROM tracks WHERE in_library=1").fetchall()}
    prefs = [dict(r) for r in con.execute("SELECT * FROM preferences WHERE active=1").fetchall()]
    recent = [rows[i] for i in recent_track_ids(con, 3) if i in rows]
    scored = []
    for tid, t in rows.items():
        if tid == src_tid:
            continue
        s, reasons = score_candidate(t, ctx, recent, prefs)
        # 历史参考曲的相似度加分（同一情境/同情绪/同配器词）——一次性参考，不持久
        src = rows.get(src_tid)
        if src:
            ov = 0.0
            try:
                from dj import _overlap, _instrument_tokens
                ov = _overlap(_instrument_tokens(src), _instrument_tokens(t))
            except Exception:
                pass
            th = 8.0 * ov
            if th > 0.5:
                s += th; reasons.append({"code": "similar_to_reference", "delta": round(th, 1),
                                         "details": f"与参考曲 {src_tid} 配器近似 {ov:.2f}"})
        scored.append({"track_id": tid, "score": s, "reasons": reasons})
    scored.sort(key=lambda x: (-x["score"], x["track_id"]))
    if not scored:
        return None
    best = scored[0]; chosen = rows[best["track_id"]]
    if body.get("apply"):
        kv_set(con, "current_track", chosen["id"])
    log_event(con, "similar_session", {"source": src_tid, "context": ctx, "chosen": best["track_id"]})
    return {"track": track_to_response(chosen, con), "reference": {"track_id": src_tid,
            "context_snapshot_id": snap_id, "context": ctx},
            "debug": {"chosen": best["track_id"], "score": best["score"], "reasons": best["reasons"],
                      "candidates": scored[:6], "diversity_applied": True}}


def _p41_migrate(con):
    """P4.1 迁移：creation_jobs 增加 attempts/last_error 列；归档历史实验/测试任务；按配置开启 auto_radio_fill。"""
    cols = {r["name"] for r in con.execute("PRAGMA table_info(creation_jobs)").fetchall()}
    if "attempts" not in cols:
        con.execute("ALTER TABLE creation_jobs ADD COLUMN attempts INTEGER DEFAULT 0")
    if "last_error" not in cols:
        con.execute("ALTER TABLE creation_jobs ADD COLUMN last_error TEXT")
    con.commit()
    if kv_get(con, "auto_radio_fill") is None:
        kv_set(con, "auto_radio_fill", bool(radio_mod.load_cfg().get("enabled_by_default", True)))
    if not kv_get(con, "p41_archived_once"):
        n = store.archive_experiments(con)
        kv_set(con, "p41_archived_once", True)
        log_event(con, "p41_archive_experiments", {"archived": n})


def main():
    init_db()
    con = connect()
    store.migrate(con)
    _p41_migrate(con)
    store.recover_jobs(con)
    store.refresh_cache_entries(con)
    if kv_get(con, "current_context") is None:
        kv_set(con, "current_context", "evening_work")
    # 启动：恢复接受任务（若上次是显式退出）
    kv_set(con, "accepting_jobs", True)
    kv_set(con, "worker_hold", False)
    kv_set(con, "server_state", "running")
    con.close()
    t = threading.Thread(target=scheduler_loop, daemon=True)
    t.start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"MoodFM P3 server v0.2 on http://{HOST}:{PORT} (db={DB.DB_PATH})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
