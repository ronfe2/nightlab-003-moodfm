"""NL-003 P3-2 · 音乐描述解析 + DJ 选曲（近期多样性软约束）+ 可解释理由（仅后台调试）。"""
import json
from db import kv_get

CONTEXT_ALIASES = {"focus": "focus", "read": "read", "relax": "relax", "rest": "relax",
                   "evening_work": "evening_work", "专注": "focus", "阅读": "read", "放松": "relax"}
CONTEXT_MOOD_WORDS = {
    "relax": ["温暖", "舒缓", "松弛", "放松", "怀旧", "惬意", "无忧无虑", "可爱", "晚间"],
    "read": ["温暖", "自然", "舒缓", "松弛", "晚间", "怀旧", "轻盈"],
    "focus": ["专注", "克制", "轻盈", "温暖", "夜间", "发现感", "低"],
    "evening_work": ["温暖", "舒缓", "松弛", "晚间", "放松", "轻盈", "克制", "惬意"],
}
FATIGUE_TOKENS = ["cello", "大提琴", "high piano", "高音钢琴"]


def norm_context(c):
    return CONTEXT_ALIASES.get(str(c or "evening_work"), "evening_work")


def parse_track(row):
    d = json.loads(row["descriptor_json"])
    return {
        "id": row["id"], "title": row["title"], "file_path": row["file_path"],
        "duration_sec": row["duration_sec"], "source": row["source"], "channel": row["channel"],
        "genre_tag": row["genre_tag"], "summary": row["summary"], "pros": row["pros"], "cons": row["cons"],
        "liked": bool(row["liked"]), "in_library": bool(row["in_library"]),
        "resumable_state": row["resumable_state"],
        "quality_flags": json.loads(row["quality_flags_json"] or "[]"),
        "planned": d.get("planned", {}), "detected": d.get("detected", {}),
        "unknown_fields": d.get("unknown_fields", []), "signature_timbres": d.get("signature_timbres", []),
        "motif_tag": d.get("motif_tag"), "structure_tag": d.get("structure_tag"),
    }


def track_brief(t):
    p = t["planned"]
    return {"id": t["id"], "title": t["title"], "style": p.get("style"), "bpm": p.get("bpm"),
            "key": p.get("key"), "lead_instrument": p.get("lead_instrument"),
            "supporting_instruments": p.get("supporting_instruments", []),
            "mood": p.get("mood", []), "intended_context": p.get("intended_context", []),
            "structure_tag": t.get("structure_tag"), "motif_tag": t.get("motif_tag"),
            "signature_timbres": t.get("signature_timbres", []), "liked": t["liked"]}


def recent_track_ids(con, n=3):
    """最近的播放曲目（去重，最新在前），只看 play_history。"""
    try:
        rows = con.execute(
            "SELECT track_id, MAX(id) mid FROM play_events GROUP BY track_id ORDER BY mid DESC LIMIT ?",
            (n * 2,)).fetchall()
    except Exception:
        rows = con.execute(
            "SELECT track_id, MAX(id) mid FROM play_history WHERE action IN ('play_start','progress','complete','skip') "
            "GROUP BY track_id ORDER BY mid DESC LIMIT ?", (n * 2,)).fetchall()
    out = []
    for r in rows:
        if r["track_id"] not in out:
            out.append(r["track_id"])
        if len(out) >= n:
            break
    return out


def _instrument_tokens(t):
    p = t["planned"]
    toks = [str(p.get("lead_instrument", ""))] + [str(x) for x in p.get("supporting_instruments", [])]
    return " ; ".join(toks).lower()


GENERIC_WORDS = {"soft", "very", "light", "warm", "round", "gentle", "quiet", "sparse", "airy", "heavy",
                 "brushed", "subtle", "smooth", "mellow", "unhurried", "slow", "slowly", "layered", "open",
                 "spacious", "warm", "deep", "low", "mid", "high", "the", "and", "with", "for", "into", "over"}


def _instr_words(text):
    import re as _re
    words = _re.findall(r"[a-z]{3,}", str(text).lower())
    return {w for w in words if w not in GENERIC_WORDS}


def _overlap(a, b):
    """配器近似度：把主奏+配器文字拆词（去泛化词）后算 Jaccard 词重叠。a/b 可为字符串或列表。"""
    ta = " ; ".join(a) if isinstance(a, (list, tuple)) else str(a)
    tb = " ; ".join(b) if isinstance(b, (list, tuple)) else str(b)
    sa, sb = _instr_words(ta), _instr_words(tb)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def score_candidate(t, context, recent, prefs):
    """返回 (score, reasons)。reasons: [{code, delta, details}]（后台调试用）。"""
    p = t["planned"]; reasons = []
    score = 50.0
    ctxs = [norm_context(c) for c in p.get("intended_context", [])]
    # 1) 情境/情绪适配
    if context in ctxs or "evening_work" in ctxs and context == "evening_work":
        score += 25; reasons.append({"code": "context_fit", "delta": 25, "details": f"intended_context 包含 {context}"})
    else:
        words = CONTEXT_MOOD_WORDS.get(context, [])
        mood_text = " ".join(p.get("mood", [])) + " " + str(p.get("style", ""))
        hits = [w for w in words if w in mood_text]
        if hits:
            score += 12; reasons.append({"code": "mood_fit_partial", "delta": 12, "details": f"情绪关键词命中 {hits[:3]}"})
        else:
            score -= 40; reasons.append({"code": "context_mismatch", "delta": -40, "details": f"与当前情境 {context} 不符（不因多样性强推）"})

    # 2) 多样性软约束（需要 recent 列表，最新在前）
    if recent:
        c = recent[0]
        last3 = recent[:3]
        # 2a 最近 3 首主奏乐器不重复
        leads = {_norm_lead(x) for x in (str(x["planned"].get("lead_instrument", "")) for x in last3)}
        if _norm_lead(p.get("lead_instrument", "")) in leads:
            score -= 25; reasons.append({"code": "lead_repeat_last3", "delta": -25,
                                         "details": f"主奏乐器与最近 3 首重复：{p.get('lead_instrument')}"})
        # 2b 相邻同曲风/近似配器
        if str(c["planned"].get("style", "")).lower() == str(p.get("style", "")).lower():
            score -= 18; reasons.append({"code": "same_style_adjacent", "delta": -18, "details": f"与上一首同曲风: {p.get('style')}"})
        ov = _overlap(_instrument_tokens(c), _instrument_tokens(t))
        if ov >= 0.5:
            score -= 15; reasons.append({"code": "instrument_overlap_adjacent", "delta": -15, "details": f"与上一首配器重叠 {ov:.2f}"})
        # 2c 最近 3 首窄 BPM 区间
        bpms = [x["planned"].get("bpm") for x in last3 if x["planned"].get("bpm")]
        b = p.get("bpm")
        if b and any(abs(float(b) - float(x)) <= 5 for x in bpms):
            score -= 15; reasons.append({"code": "bpm_narrow_band_last3", "delta": -15,
                                         "details": f"BPM {b} 与最近 3 首（{bpms}）落在 ±5 窄区间"})
        # 2d 连续高辨识度伴奏音色
        prev_sig = set(x.lower() for x in c.get("signature_timbres", []))
        cur_sig = set(x.lower() for x in t.get("signature_timbres", []))
        sig_overlap = sorted(prev_sig & cur_sig)
        if sig_overlap:
            score -= 18; reasons.append({"code": "signature_timbre_adjacent", "delta": -18, "details": f"与上一首共享高辨识度音色 {sig_overlap}"})
        # 2e 连续同动机/结构模板
        if c.get("motif_tag") and c.get("motif_tag") == t.get("motif_tag"):
            score -= 12; reasons.append({"code": "same_motif_adjacent", "delta": -12, "details": f"同动机模板 {t.get('motif_tag')}"})
        if c.get("structure_tag") and c.get("structure_tag") == t.get("structure_tag"):
            score -= 10; reasons.append({"code": "same_structure_adjacent", "delta": -10, "details": f"同结构模板 {t.get('structure_tag')}"})
        # 2f 近期疲劳（active prefs scope=recent_fatigue）
        inst_text = _instrument_tokens(t)
        for pf in prefs:
            if pf["scope"] == "recent_fatigue" and pf["direction"] == "avoid_recent" and pf["active"]:
                attr = pf["attribute"]
                if attr == "cello_or_similar_string_timbre" and ("cello" in inst_text or "大提琴" in inst_text):
                    score -= 20; reasons.append({"code": "recent_fatigue_cello", "delta": -20,
                                                 "details": "近期大提琴/同族弦乐疲劳（短期避免，不是长期讨厌）"})
                if attr == "high_piano_lead" and any(x in str(p.get("lead_instrument", "")).lower() for x in ("piano", "钢琴")) and "rhodes" not in str(p.get("lead_instrument", "")).lower():
                    score -= 12; reasons.append({"code": "recent_fatigue_high_piano", "delta": -12,
                                                 "details": "近期高音钢琴主导疲劳（短期避免）"})
    # 3) 个人偏好（收藏过 + 喜欢历史表现）——轻微加分，不压过多样性
    if t["liked"]:
        score += 8; reasons.append({"code": "liked_before", "delta": 8, "details": "你收藏过这首"})
    if not reasons:
        reasons.append({"code": "neutral", "delta": 0, "details": "无特殊加减分"})
    return round(score, 2), reasons


def _norm_lead(s):
    s = str(s or "").lower()
    for key in ("felt piano", "rhodes", "nylon guitar", "flute", "clarinet", "glass", "pad", "bell", "synth"):
        if key in s:
            return key
    # 取第一个括号前的短词作为粗略类别
    return s.split("（")[0].split("(")[0].strip()[:24]


def _stale_streak(con, limit=12):
    """从最近 PlayEvent 往前数：连续多少首不是「全新电台曲目(P4_radio)」的历史音乐。"""
    try:
        rows = con.execute("""SELECT pe.track_id, t.source FROM play_events pe LEFT JOIN tracks t ON t.id=pe.track_id
                              ORDER BY pe.id DESC LIMIT ?""", (limit,)).fetchall()
    except Exception:
        return 0
    n = 0
    for r in rows:
        if r["source"] == "P4_radio":
            break
        n += 1
    return n


def _new_music_qualified(con, t, prefs):
    """合格新曲：从未播放过的新电台曲目 + 音频文件真实存在 + 非明确用户不喜欢。"""
    from pathlib import Path
    try:
        played = con.execute("SELECT COUNT(*) c FROM play_events WHERE track_id=?", (t["id"],)).fetchone()["c"]
    except Exception:
        played = 0
    if played > 0:
        return False
    if t.get("source") != "P4_radio" and not str(t.get("source", "")).startswith("P4"):
        return False
    fp = Path(t["file_path"]) if Path(t["file_path"]).is_absolute() else (Path(__file__).resolve().parent.parent.parent / t["file_path"])
    if not fp.exists() or fp.stat().st_size < 50000:
        return False
    # 明确不喜欢（current_explicit / long_term dislike 命中配器或曲风）→ 不绕过
    txt = _instrument_tokens(t) + " " + str(t["planned"].get("style", "")).lower()
    for pf in prefs:
        if pf.get("direction") in ("dislike", "avoid") and pf.get("scope") in ("current_explicit", "long_term"):
            kw = (pf.get("attribute") or "").replace("_", " ").lower()
            if kw and kw in txt:
                return False
    return True


def select_next(con, context, current_track_id=None, log=True):
    ctx = norm_context(context)
    rows = con.execute("SELECT * FROM tracks WHERE in_library=1").fetchall()
    tracks = {r["id"]: parse_track(r) for r in rows}
    prefs = [dict(r) for r in con.execute("SELECT * FROM preferences WHERE active=1").fetchall()]
    history = recent_track_ids(con, 5)
    recent = [tracks[i] for i in history if i in tracks][:3]
    cur = current_track_id or kv_get(con, "current_track")
    if cur and cur in tracks and cur not in [x["id"] for x in recent]:
        # 当前曲目视作最近（避免马上推荐同一首）
        recent = ([tracks[cur]] + recent)[:3]
    # P4.2：合格新曲（未听新电台曲目）优先级：等待越久加分越高；连续两首历史音乐后强制优先
    from datetime import datetime
    nowdt = datetime.now().astimezone()
    new_scored = []
    for tid, t in tracks.items():
        if tid == cur and len(tracks) > 1:
            continue
        if not _new_music_qualified(con, t, prefs):
            continue
        s, reasons = score_candidate(t, ctx, recent, prefs)
        created = (t["planned"].get("created_at") or "")
        wait_h = 0.0
        try:
            wait_h = max(0.0, (nowdt - datetime.fromisoformat(created)).total_seconds() / 3600.0)
        except Exception:
            wait_h = 0.0
        bonus = 14.0 + min(36.0, wait_h * 12.0)   # 新曲基础优先 + 按等待时间递增（避免饥饿）
        s_adj = round(s + bonus, 2)
        reasons = list(reasons) + [{"code": "new_music_priority", "delta": round(bonus, 1),
                                    "details": f"未听新电台曲目等待 {wait_h*60:.1f} 分钟，按等待时间提权"}]
        new_scored.append({"track_id": tid, "score": s_adj, "reasons": reasons,
                           "created_at": created or "", "base_score": s, "wait_h": wait_h})
    scored = []
    for tid, t in tracks.items():
        if tid == cur and len(tracks) > 1:
            continue
        s, reasons = score_candidate(t, ctx, recent, prefs)
        scored.append({"track_id": tid, "score": s, "reasons": reasons})
    # 用提权后的新曲分数覆盖同 id 候选
    new_map = {x["track_id"]: x for x in new_scored}
    for i, c in enumerate(scored):
        if c["track_id"] in new_map:
            scored[i] = {"track_id": c["track_id"], "score": new_map[c["track_id"]]["score"], "reasons": new_map[c["track_id"]]["reasons"]}
    scored.sort(key=lambda x: (-x["score"], x["track_id"]))
    streak = _stale_streak(con)
    # 最近 2 条 PlayEvent 里是否出现过新电台曲目（保证多首新曲时每首在两次自然切歌内获得机会）
    recent_new = False
    try:
        for r in con.execute("""SELECT t.source FROM play_events pe LEFT JOIN tracks t ON t.id=pe.track_id
                                ORDER BY pe.id DESC LIMIT 2""").fetchall():
            if r["source"] == "P4_radio":
                recent_new = True
    except Exception:
        pass
    forced = None
    if new_scored and (streak >= 2 or (streak >= 1 and recent_new)):
        # 连续两首历史音乐后 OR 刚播过新曲又夹了一首历史音乐后：在合格新曲中按到达顺序（等待最久优先）公平选择
        new_scored.sort(key=lambda x: (x["created_at"] or "", x["track_id"]))
        forced = new_scored[0]
        forced["reasons"].append({"code": "new_music_after_two_history", "delta": 0,
                                  "details": f"连续 {streak} 首历史音乐" + ("（刚播过新曲）" if recent_new else "") + "，优先播放等待最久的未听新曲"})
        scored = [forced] + [c for c in scored if c["track_id"] != forced["track_id"]]
    if not scored:
        return None, None, []
    best = scored[0]
    chosen = tracks[best["track_id"]]
    if log:
        con.execute("INSERT INTO dj_log(ts,context,chosen_track,reasons_json,candidates_json) VALUES(datetime('now'),?,?,?,?)",
                    (ctx, best["track_id"], json.dumps(best["reasons"], ensure_ascii=False), json.dumps(scored[:8], ensure_ascii=False)))
        con.commit()
    debug = {
        "context": ctx, "recent_track_ids": [r["id"] for r in recent],
        "chosen": best["track_id"], "score": best["score"], "reasons": best["reasons"],
        "candidates": scored[:8], "stale_streak": streak,
        "new_music_qualified": [x["track_id"] for x in new_scored],
        "new_music_forced": bool(forced),
    }
    return chosen, best, debug
