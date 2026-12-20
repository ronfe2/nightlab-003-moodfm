"""P4.1 · 自动新音乐补充（auto_radio_fill）+ 库存指标 + 来源分类 + 用户可读错误。"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

P3 = Path(__file__).resolve().parent.parent
ROOT = P3.parent
CFG_PATH = P3 / "config" / "radio.json"
PLANS_PATH = P3 / "config" / "radio_plans.json"
DEFAULTS = {"new_music_target": 5, "new_music_low_water": 2, "new_music_ratio_target": 0.65,
            "same_track_cooldown_min": 30, "recent_fatigue_window": 3, "max_generate_per_round": 3,
            "max_generate_per_day": 8, "max_unplayed_new": 8, "require_player_active": True,
            "player_active_window_sec": 150}


def _now_dt():
    return datetime.now(timezone.utc).astimezone()


def now_iso():
    return _now_dt().isoformat(timespec="seconds")


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CFG_PATH.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def plans():
    try:
        return json.loads(PLANS_PATH.read_text(encoding="utf-8"))["plans"]
    except Exception:
        return []


def _parse_ts(s):
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _kv(con, key, default=None):
    from db import kv_get
    return kv_get(con, key, default)


def set_enabled(con, enabled):
    from db import kv_set, log_event
    kv_set(con, "auto_radio_fill", bool(enabled))
    log_event(con, "auto_radio_set", {"enabled": bool(enabled)})
    return bool(enabled)


def enabled(con):
    from db import kv_get
    return bool(kv_get(con, "auto_radio_fill", False))


def _epoch(con):
    from db import kv_get, kv_set
    ep = kv_get(con, "radio_p41_epoch")
    if not ep:
        ep = now_iso(); kv_set(con, "radio_p41_epoch", ep)
    return ep


def marker_activity(con):
    """由 /api/play、/api/playback/* 调用：记录最近一次玩家活动。"""
    from db import kv_set
    kv_set(con, "last_player_activity_at", now_iso())


def player_active(con, cfg=None):
    cfg = cfg or load_cfg()
    from db import kv_get
    if kv_get(con, "playback_paused", False):
        return False
    if not cfg.get("require_player_active", True):
        return True
    ts = _parse_ts(kv_get(con, "last_player_activity_at") or "")
    if ts is None:
        return False
    return (_now_dt() - ts).total_seconds() <= float(cfg.get("player_active_window_sec", 150))


def _track_planned(row):
    try:
        return json.loads(row["descriptor_json"] or "{}")
    except Exception:
        return {}


def metrics(con):
    from db import kv_get
    from titles import track_display_title
    cfg = load_cfg()
    rows = con.execute("SELECT * FROM tracks WHERE in_library=1").fetchall()
    plays = {r["track_id"]: r for r in con.execute(
        "SELECT track_id, COUNT(*) c, MAX(started_at) last_at FROM play_events GROUP BY track_id").fetchall()}
    now = _now_dt(); cooldown = timedelta(minutes=float(cfg.get("same_track_cooldown_min", 30)))
    total_sec = 0.0; new_sec = 0.0; new_ids = []; recent_ids = []; recent_sec = 0.0; cooling = []
    fresh_radio_ids = []; fresh_radio_sec = 0.0
    for r in rows:
        dur = float(r["duration_sec"] or 0); total_sec += dur
        p = plays.get(r["id"])
        if p is None:
            new_ids.append(r["id"]); new_sec += dur; recent_ids.append(r["id"]); recent_sec += dur
            if r["source"] == "P4_radio":
                fresh_radio_ids.append(r["id"]); fresh_radio_sec += dur
        else:
            last = _parse_ts(p["last_at"])
            if last is not None and (now - last) <= cooldown:
                cooling.append(r["id"])
            else:
                recent_ids.append(r["id"]); recent_sec += dur
    # 候播队列剩余时长（armed next pending）
    pending = con.execute("SELECT * FROM play_queue WHERE state='pending' ORDER BY id DESC LIMIT 1").fetchone()
    queue_remaining = 0.0; pending_info = None
    if pending is not None:
        if pending["work_id"]:
            w = con.execute("SELECT duration_sec, title FROM works WHERE id=?", (pending["work_id"],)).fetchone()
            queue_remaining = float(w["duration_sec"] or 0) if w else 0.0
            pending_info = {"kind": "work", "id": pending["work_id"], "title": w["title"] if w else None}
        elif pending["track_id"]:
            t = con.execute("SELECT duration_sec, id, title FROM tracks WHERE id=?", (pending["track_id"],)).fetchone()
            queue_remaining = float(t["duration_sec"] or 0) if t else 0.0
            pending_info = {"kind": "track", "id": pending["track_id"],
                            "title": track_display_title(t["id"], t["title"]) if t else None}
    last10 = []
    for r in con.execute("""SELECT pe.id, pe.track_id, pe.started_at, pe.work_id, pe.context, t.title, t.source, t.descriptor_json
                            FROM play_events pe LEFT JOIN tracks t ON t.id=pe.track_id
                            ORDER BY pe.id DESC LIMIT 10""").fetchall():
        planned = _track_planned(r) if r["title"] else {}
        last10.append({"play_event_id": r["id"], "track_id": r["track_id"], "title": track_display_title(r["track_id"], r["title"], planned),
                       "started_at": r["started_at"], "context": r["context"], "origin": r["source"] or "unknown",
                       "is_new_radio": r["source"] == "P4_radio", "work_id": r["work_id"]})
    epoch = _epoch(con)
    day_start = _now_dt().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    round_gen = 0; today_gen = 0; job_hist = []
    for j in con.execute("SELECT * FROM creation_jobs WHERE mode='radio_fill' ORDER BY rowid DESC LIMIT 40").fetchall():
        try:
            m = json.loads(j["meta_json"] or "{}")
        except Exception:
            m = {}
        auto = bool(m.get("auto_fill"))
        is_done = j["status"] == "completed"
        if auto and is_done and (j["created_at"] or "") >= epoch:
            round_gen += 1
        if is_done and (j["created_at"] or "") >= day_start:
            today_gen += 1
        job_hist.append({"job_id": j["id"], "status": j["status"], "created_at": j["created_at"], "updated_at": j["updated_at"],
                         "plan_id": m.get("plan_id"), "display_title": m.get("display_title"),
                         "work_id": j["result_work_id"], "radio_track_id": m.get("radio_track_id"),
                         "auto_fill": auto, "source_type": m.get("source_type") or "radio_fill",
                         "error_user": humanize_error(j["error"]) if j["error"] else None})
        if len(job_hist) >= 12:
            break
    active = con.execute("SELECT COUNT(*) c FROM creation_jobs WHERE status IN ('queued','running')").fetchone()["c"]
    radio_active = con.execute("SELECT COUNT(*) c FROM creation_jobs WHERE mode='radio_fill' AND status IN ('queued','running')").fetchone()["c"]
    return {
        "auto_radio_fill": enabled(con),
        "player_active": player_active(con, cfg),
        "playback_paused": bool(kv_get(con, "playback_paused", False)),
        "last_player_activity_at": kv_get(con, "last_player_activity_at"),
        "library": {"count": len(rows), "duration_sec": round(total_sec, 1)},
        "recent_inventory": {"count": len(recent_ids), "duration_sec": round(recent_sec, 1), "track_ids": recent_ids,
                             "cooling_track_ids": cooling, "note": "近期可用候播库存 = 未听过 + 已过冷却期（30 分钟）的可播放曲目"},
        "new_inventory": {"count": len(new_ids), "duration_sec": round(new_sec, 1), "track_ids": new_ids,
                          "target": cfg["new_music_target"], "low_water": cfg["new_music_low_water"],
                          "ratio_of_library": round(len(new_ids) / max(1, len(rows)), 3),
                          "note": "用户此前从未听过（无 PlayEvent）的新增库存；播放过的音乐不再计入"},
        "fresh_radio_inventory": {"count": len(fresh_radio_ids), "duration_sec": round(fresh_radio_sec, 1), "track_ids": fresh_radio_ids,
                                  "target": cfg["new_music_target"], "low_water": cfg["new_music_low_water"],
                                  "note": "全新生成且从未播放过的电台曲目库存（P4_radio）"},
        "queue_remaining_sec": round(queue_remaining, 1), "pending_next": pending_info,
        "note_queue": "当前候播队列剩余时长 = armed next 队列（一次性插播）；DJ 候选池见 recent_inventory",
        "last10_plays": last10,
        "generation": {"round_generated": round_gen, "round_max": cfg["max_generate_per_round"],
                       "today_generated": today_gen, "daily_max": cfg["max_generate_per_day"],
                       "active_jobs": active, "radio_active_jobs": radio_active,
                       "epoch": epoch, "history": job_hist},
        "config": cfg,
    }


def _plan_score(plan, recent_planned):
    """最近 3 首疲劳软约束（主奏/曲风/速度/音色）；不禁止 cello，只降权。"""
    score = 0.0
    lead = str(plan.get("lead_instrument", "")).lower()
    style = str(plan.get("style", "")).lower()
    bpm = plan.get("tempo_bpm")
    txt = json.dumps(plan, ensure_ascii=False).lower()
    for i, rp in enumerate(recent_planned):
        w = 1.0 if i == 0 else 0.6
        rlead = str(rp.get("lead_instrument", "")).lower()
        rstyle = str(rp.get("style", "")).lower()
        rbpm = rp.get("bpm") or rp.get("tempo_bpm")
        if rlead and (rlead[:12] in lead or lead[:12] in rlead):
            score -= 18 * w
        if rstyle and rstyle == style:
            score -= 14 * w
        if rbpm and bpm and abs(float(bpm) - float(rbpm)) <= 6:
            score -= 9 * w
        if "cello" in txt and "cello" in json.dumps(rp).lower():
            score -= 5 * w   # 近期大提琴扎堆软降权（不禁止）
    return score


def pick_plan(con):
    used = set()
    for j in con.execute("SELECT meta_json FROM creation_jobs WHERE mode='radio_fill'").fetchall():
        try:
            m = json.loads(j["meta_json"] or "{}")
            if m.get("plan_id"):
                used.add(m["plan_id"])
        except Exception:
            pass
    recent_planned = []
    for r in con.execute("""SELECT t.descriptor_json FROM play_events pe JOIN tracks t ON t.id=pe.track_id
                            ORDER BY pe.id DESC LIMIT 3""").fetchall():
        recent_planned.append(_track_planned(r) if r["descriptor_json"] else {})
    pool = plans()
    # 优先未使用过的计划；全部用过后按最低使用次数循环
    counts = {}
    for j in con.execute("SELECT meta_json FROM creation_jobs WHERE mode='radio_fill'").fetchall():
        try:
            pid = json.loads(j["meta_json"] or "{}").get("plan_id")
            counts[pid] = counts.get(pid, 0) + 1
        except Exception:
            pass
    scored = sorted(pool, key=lambda p: (-(1 if p["plan_id"] not in used else 0) + counts.get(p["plan_id"], 0) * 0.5 + _plan_score(p, recent_planned)))
    return scored[0] if scored else None


def tick(con):
    """调度器每轮调用：判断是否需要生成 1 首新的电台音乐（并发 1、用户任务优先、玩家活跃才生成）。"""
    import store
    from db import log_event
    cfg = load_cfg()
    if not enabled(con):
        return None
    if not player_active(con, cfg):
        return None
    active = con.execute("SELECT COUNT(*) c FROM creation_jobs WHERE status IN ('queued','running')").fetchone()["c"]
    if active > 0:
        return None
    m = metrics(con)
    gen = m["generation"]
    if gen["round_generated"] >= gen["round_max"]:
        return None
    if gen["today_generated"] >= gen["daily_max"]:
        return None
    fresh_n = m["fresh_radio_inventory"]["count"]
    ratio = m["new_inventory"]["ratio_of_library"]
    need = (fresh_n < cfg["new_music_low_water"]) or (
        fresh_n < cfg["new_music_target"] and m["new_inventory"]["count"] < cfg["new_music_target"] and ratio < cfg["new_music_ratio_target"])
    if not need:
        return None
    if len(m["new_inventory"]["track_ids"]) >= cfg.get("max_unplayed_new", 8):
        return None
    plan = pick_plan(con)
    if plan is None:
        return None
    pj = dict(plan)
    pj["duration_sec"] = 60
    pj["_source"] = "prepared_radio_plan(no LLM)"
    epoch = gen["epoch"]
    prior = 0
    for j in con.execute("SELECT id, created_at, meta_json FROM creation_jobs WHERE mode='radio_fill'").fetchall():
        try: m = json.loads(j["meta_json"] or "{}")
        except Exception: m = {}
        if m.get("auto_fill") and (j["created_at"] or "") >= epoch:
            prior += 1
    seq = prior + 1
    key = f"radio_fill|auto|{epoch}|{seq}|{plan['plan_id']}"
    job, dedup = store.create_job(con, none_or(con), "radio_fill", f"auto radio fill: new inventory {m['new_inventory']['count']} -> +1 ({plan['plan_id']})",
                                  _kv(con, "current_context", "evening_work"), idempotency_key=key, priority=store.PRIORITY["radio_fill"],
                                  simulated=False, extra_meta={"auto_fill": 1, "prepared_plan": pj, "plan_id": plan["plan_id"],
                                                               "display_title": plan.get("display_title"), "new_music": True,
                                                               "source_type": "radio_fill", "origin": "system"})
    if dedup:
        return None
    log_event(con, "radio_fill_enqueued", {"job_id": job["id"], "plan_id": plan["plan_id"], "display_title": plan.get("display_title"),
                                           "new_inventory_before": m["new_inventory"]["count"]})
    return job


def none_or(con):
    from db import kv_get
    return kv_get(con, "current_track") or "p3_bossa"


# ---------------- 来源分类 / 用户可读错误 ----------------
def classify_job(j, meta=None):
    """user_creation | radio_fill | experiment | system_test | unknown"""
    keys = j.keys() if hasattr(j, "keys") else []
    def g(k, default=None):
        return j[k] if k in keys else default
    if meta is None:
        try:
            meta = json.loads(g("meta_json") or "{}")
        except Exception:
            meta = {}
    mode = g("mode")
    sim = g("simulated", 0) or 0
    if meta.get("source_type") in ("user_creation", "radio_fill", "experiment", "system_test"):
        return meta["source_type"]
    if sim:
        return "system_test"
    if mode == "radio_fill":
        return "radio_fill"
    if meta.get("origin") == "system":
        return "experiment"
    if meta.get("creation_note_mode") in ("inspiration_only", "directed_creation") and meta.get("bound_at_submit"):
        return "user_creation"
    if meta.get("origin") == "user":
        return "user_creation"
    key = g("idempotency_key") or ""
    created = g("created_at") or ""
    if any(key.startswith(x) for x in ("real-e2e", "real-sdn", "qwen4-test", "t5-", "t6-", "t8-", "pin-", "radio-fill-real")) or created < "2026-12-20T23:05":
        return "experiment"   # P4 正式发布前的 E2E/测试任务（可确认的实验来源）
    return "unknown"


def humanize_error(err):
    if not err:
        return None
    s = str(err)
    low = s.lower()
    if "cello" in low or "大提琴" in s:
        return "这次的创作需求与近期配器偏好有冲突；提示已改为软建议，可直接重试。"
    if "seam_plan" in low:
        return "上次生成方案不完整，可直接重试。"
    if "connection refused" in low or "no llm producer" in low or "produce plan" in low or "qwen" in low:
        return "本地创作助手暂时不可用，请稍后再试（普通续写不依赖它）。"
    if "timed out" in low or "timeout" in low:
        return "生成超时，已保留记录，可重试。"
    if "render" in low or "real_render" in low:
        return "音频渲染未完成，可重试。"
    if "cancel" in low:
        return "任务已取消。"
    return "这次生成没有完成，可以重试。"
