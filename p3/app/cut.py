"""P4 · 续写切点选择（60 s 来源用 P2.5 经验规则：60%–90% 区间 + 乐句/onset 线索 + 10.24s 过渡窗口）。
G2b 默认优先 46.16 s；用户明确喜欢的区间优先保留，冲突时记录。"""
import json, math
from pathlib import Path

FRAME_RATE = 25.0
CROSSFADE_SEC = 10.24
DEFAULTS = {"p1_5_g2b": 46.16}


def _pcm_env(fp, sr_target=8000):
    import numpy as np
    import soundfile as sf
    x, sr = sf.read(str(fp), always_2d=True)
    m = x.mean(axis=1)
    if sr != sr_target:
        # decimate by simple striding for envelope only
        step = max(1, int(round(sr / sr_target)))
        m = m[::step]; sr = sr / step
    return m, sr


def _onset_env(m, sr, hop_sec=0.05):
    import numpy as np
    hop = max(1, int(sr * hop_sec)); n = len(m) // hop
    if n < 4:
        return np.zeros(1)
    blk = m[: n * hop].reshape(n, hop)
    rms = np.sqrt((blk ** 2).mean(axis=1) + 1e-12)
    d = np.maximum(0, np.diff(np.log(rms + 1e-9)))
    return d


def choose_cut(con, track_id, track, duration_sec=None, click_sec=None, target_duration=None):
    """返回 {cut_sec, cut_frame, fade_window_sec, rule, candidates, liked_conflict, ...}。"""
    dur = float(duration_sec or track.get("duration_sec") or 60.0)
    click = float(click_sec) if click_sec is not None else 0.0
    out = {"track_id": track_id, "user_click_position_sec": round(click, 2),
           "fade_window_sec": None, "rule": "", "liked_conflict": None}
    # liked points of this track (from feedback like) → 优先保留
    likes = []
    try:
        rows = con.execute("SELECT position_sec FROM feedback WHERE track_id=? AND kind='like' AND position_sec IS NOT NULL",
                           (track_id,)).fetchall()
        likes = sorted({round(float(r["position_sec"]), 2) for r in rows if r["position_sec"] is not None})
    except Exception:
        likes = []
    out["liked_points_sec"] = likes
    fp = Path(track.get("file_path") or "")
    if not fp.is_absolute():
        fp = Path(__file__).resolve().parent.parent.parent / fp
    if track_id in DEFAULTS:
        cut = DEFAULTS[track_id]; rule = "g2b_default_46.16s (P2.5 经验规则: 乐句/onset/终止倾向 + 10.24s 过渡窗口)"
    else:
        # 60%–90% window; phrase-boundary proxy: low onset energy before cut & low flux after, closeness to 75%
        lo, hi = 0.60 * dur, 0.90 * dur
        cands = []
        try:
            m, sr = _pcm_env(fp)
            env = _onset_env(m, sr)
            hop = 0.05
            for f in range(int(lo * FRAME_RATE), int(hi * FRAME_RATE) + 1, 2):
                t = f / FRAME_RATE
                i = min(len(env) - 1, int(t / hop))
                pre = float(env[max(0, i - 4):i].mean()) if i > 0 else 0.0
                post = float(env[i:i + 6].mean()) if i < len(env) - 1 else 0.0
                # score: low onset flux around cut (phrase boundary) + proximity to 75%
                score = -(pre + post) * 4.0 - abs(t - 0.75 * dur) / dur * 1.5
                cands.append((round(score, 4), round(t, 2)))
        except Exception as e:
            cands = []
            out["analysis_error"] = repr(e)
        if not cands:
            cut = round(round((0.75 * dur) * FRAME_RATE) / FRAME_RATE, 2)
            rule = "fallback 75% (no onset analysis available)"
        else:
            cands.sort(reverse=True)
            out["candidates"] = cands[:5]
            cut = cands[0][1]
            rule = "60-90% window: phrase-boundary (onset flux) + 75% proximity, 10.24s transition"
    # 喜欢区间留存：有喜欢点落在切点之后（且仍在 90% 内）→ 推迟切点到喜欢点之后，或记录冲突
    for lp in likes:
        if cut < lp < 0.90 * dur:
            nxt = math.ceil((lp + 0.6) * FRAME_RATE / 2) * 2 / FRAME_RATE
            if nxt <= 0.90 * dur and track_id not in DEFAULTS:
                out["liked_conflict"] = {"liked_sec": lp, "default_cut": cut, "action": "cut_shifted_after_liked_point", "new_cut": round(nxt, 2)}
                cut = round(nxt, 2)
            elif track_id in DEFAULTS and lp > cut:
                out["liked_conflict"] = {"liked_sec": lp, "default_cut": cut,
                                         "action": "kept_g2b_default_cut; liked point lies after cut (shared crossfade 10.24s) — retained in prefix/PCM; conflict with natural seam recorded",
                                         "kept": True}
    frame = int(cut * FRAME_RATE) // 2 * 2
    cut = frame / FRAME_RATE
    out.update({"cut_sec": round(cut, 2), "cut_frame": int(frame),
                "fade_window_sec": [round(cut, 2), round(cut + CROSSFADE_SEC, 2)],
                "crossfade_seconds": CROSSFADE_SEC, "rule": rule,
                "frame_rate": FRAME_RATE})
    return out
