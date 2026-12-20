"""NL-003 P3.5 · 真实创作 Worker 桥接：Qwen4 plan → ACE Music（MLX 4-bit）真实渲染 → 质检 → Work 入库。

- 复用 P2 已验证的 Session.fork / duration 修改续写路线（p3/scripts/real_render.py，子进程执行）
- 正式请求（simulated=false）绝不走模拟完成；没有真实 WAV 产出不得 completed
- 续写和声依据：只用本机音频 chroma 实测（p3/app/real_worker.seam_evidence），不把模型推测当事实
"""
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
P3 = ROOT / "p3"
sys.path.insert(0, str(ROOT / "ace-music"))

TRACK_SESSION = {
    "p1_5_g2b": "p1.5/library/versions/8577ee419e4546978a64ffe61cd0bcb3",
    "p2_c": "p2/library/versions/96ce6b2290434c99bb1de1f46c350f65",
}
P3_LOG_MAP = {"p3_bossa": "bossa", "p3_ambient_elec": "ambient_elec",
              "p3_woodwind": "woodwind", "p3_rhodes_jazz": "rhodes_jazz"}


def track_session_dir(con, track_id):
    """找到该曲目可续写的会话目录（含 state 的 compute-*.npz 或 state.npz + audio.f32）。"""
    if track_id in TRACK_SESSION:
        d = ROOT / TRACK_SESSION[track_id]
        if d.exists():
            return d
    if track_id == "p1_5_g1_31222":
        try:
            sid = json.loads((ROOT / "p1.5/logs/G1-31222.result.json").read_text())["id"]
            return ROOT / "p1.5/library/versions" / sid
        except Exception:
            return None
    if track_id in P3_LOG_MAP:
        meta = ROOT / "p3/logs" / f"{P3_LOG_MAP[track_id]}.meta.json"
        if meta.exists():
            return ROOT / json.loads(meta.read_text())["session_dir"]
    meta = ROOT / "p2/logs" / f"{track_id}.meta.json"
    if meta.exists():
        return ROOT / json.loads(meta.read_text())["session_dir"]
    # P4.2：新生成曲目（radio/新作）在 descriptor.planned._session_dir 里登记会话目录
    try:
        row = con.execute("SELECT descriptor_json FROM tracks WHERE id=?", (track_id,)).fetchone()
        if row is not None:
            d = json.loads(row["descriptor_json"] or "{}")
            planned = d.get("planned", d)
            sd = planned.get("_session_dir")
            if sd:
                cand = ROOT / sd
                if cand.exists():
                    return cand
    except Exception:
        pass
    return None


def _pitch_names_top(chroma):
    import chroma as _ch
    order = sorted(range(12), key=lambda i: -chroma[i])[:3]
    return [_ch.NAMES[i] for i in order]


def _chroma_window(mono, sr, t0, t1):
    """P3.6 修复：改用 Welch PSD（nperseg=24000, nfft=96000, 60–1600 Hz, 最近 12-TET 音级）
    ——旧 STFT(4096/2048) 低中频泄漏严重、bin 直接归最近音级，已废弃（旧结果留档 p3/data/p36_seam_evidence_old.json）。"""
    import chroma as _ch
    return _ch.chroma_from_mono(mono[int(t0 * sr): int(t1 * sr)], sr)


def seam_evidence(track, cut_sec):
    """音频实测（非乐谱）：切点前后 2 s 的 chroma 主导音级 + 全曲调性粗估 + RMS。只作参考，不是精确和弦。"""
    import soundfile as sf
    wav = ROOT / track["file_path"]
    x, sr = sf.read(str(wav), always_2d=True)
    mono = x.mean(axis=1)
    c_before = _chroma_window(mono, sr, cut_sec - 2.0, cut_sec)
    c_after = _chroma_window(mono, sr, cut_sec, cut_sec + 2.0)
    rb = 20 * math.log10(float(math.sqrt(float((mono[max(0, int((cut_sec - 0.5) * sr)):int(cut_sec * sr)] ** 2).mean()))) + 1e-12)
    ra = 20 * math.log10(float(math.sqrt(float((mono[int(cut_sec * sr):int((cut_sec + 0.5) * sr)] ** 2).mean()))) + 1e-12)
    ev = {
        "source": "audio_chroma_analysis (本机音频分析；非乐谱、非精确和弦)",
        "cut_sec": cut_sec,
        "before_2s_top_pitch_classes": _pitch_names_top(c_before),
        "before_2s_chroma": {n: round(float(c), 3) for n, c in zip(["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"], c_before)},
        "after_2s_top_pitch_classes": _pitch_names_top(c_after),
        "rms_before_0.5s_db": round(rb, 1), "rms_after_0.5s_db": round(ra, 1),
        "note": "chroma 主导音级只说明主要音级分布，不等于和弦名；模型若声称具体和弦须按推测处理",
    }
    text = (f"切点 {cut_sec:.2f}s；切点前 2s chroma 主导音级 = {', '.join(ev['before_2s_top_pitch_classes'])}"
            f"（chroma: {ev['before_2s_chroma']}）；切点后 2s 主导音级 = {', '.join(ev['after_2s_top_pitch_classes'])}；"
            f"切点前/后 0.5s RMS = {ev['rms_before_0.5s_db']}/{ev['rms_after_0.5s_db']} dB。"
            f"这是音频实测分布，不是精确和弦或乐谱；不得据此编造和弦名。")
    return ev, text


def _seam_claims(plan, evidence):
    """检查 seam_plan 是否提到具体和弦/和声断言，以及是否有实测依据（启发式）。"""
    import re
    seam = str(plan.get("seam_plan") or "")
    chords = re.findall(r"\b([A-G](?:[#b]|♯|♭)?(?:m|maj|min|dim|sus)?(?:[- ]?(?:9|11|13|7|6|5))?)\b", seam)
    chords = [c for c in chords if c not in ("A", "I")][:5]
    ev_pitch = set(evidence.get("before_2s_top_pitch_classes", []) + evidence.get("after_2s_top_pitch_classes", []))
    stated = [c for c in chords if (c[0] in ev_pitch)]
    return {"seam_plan": seam, "chord_like_mentions": chords, "evidence_top_pitch_classes": sorted(ev_pitch),
            "mentions_with_pitch_support": stated,
            "status": ("no_chord_claim" if not chords else
                       ("partially_supported_by_audio_chroma" if stated else "model_guess_not_verified_by_audio")),
            "rule": "模型在 seam_plan 里提到的具体和弦若未被音频实测支持 → 记为模型推测，不作为事实"}


def validate_abc(abc):
    if not abc or not str(abc).strip():
        return None, "empty"
    try:
        from acemusic.lm.stages import completed_abc_prefix
        from acemusic.options import score_metas
        comp = completed_abc_prefix(str(abc) + "\n")
        if not comp:
            return None, "invalid_no_complete_bar"
        metas = score_metas(comp)
        return comp, f"valid:{json.dumps(metas, ensure_ascii=False)}"
    except Exception as e:
        return None, f"invalid:{e!r}"


def build_fresh_caption(plan):
    cap = str(plan.get("caption") or "").strip()
    if len(cap) < 40:
        cap = (cap + " " + " ".join([str(plan.get("style", "")), str(plan.get("lead_instrument", "")),
                                     "no vocals"]).strip()).strip()
    return cap[:1500]


def build_plan_caption(plan):
    st = "; ".join(f"{s['name']} {s['start_sec']:.0f}-{s['end_sec']:.0f}s: {s['intent']}"
                   for s in plan.get("structure", []))
    txt = (f"{plan.get('style','')} — mood: {', '.join(plan.get('mood', []))}; "
           f"lead: {plan.get('lead_instrument','')}; supporting: {', '.join(plan.get('supporting_instruments', []))}; "
           f"register: {plan.get('instrument_register','')}; rhythm: {plan.get('rhythmic_pattern','')}; "
           f"motif: {plan.get('melodic_motif','')}; structure: {st}. "
           f"Energy: {plan.get('energy_curve', '')}. Avoid: {', '.join(plan.get('avoid', []))}.")
    return txt[:2000]


def build_continue_caption(plan):
    st = "; ".join(f"{s['name']} {s['start_sec']:.0f}-{s['end_sec']:.0f}s: {s['intent']}"
                   for s in plan.get("structure", []) if float(s["end_sec"]) > 0)
    txt = (f"{plan.get('caption','')} Continuation from cut: {plan.get('seam_plan','')} "
           f"Planned structure: {st}. Keep the original warm intimate instruments and texture; no grand ending.")
    return txt[:1200]


def render_job(con, job, plan):
    """真实渲染一个 job：写 spec → 子进程 real_render.py（ACE）→ 质检 → 原子 finalize_work。失败抛异常。"""
    import store
    job_id = job["id"]
    meta = json.loads(job.get("meta_json") or "{}")
    mode = job["mode"]
    st = store
    cut = float(meta.get("cut_sec") or 56.0)
    if mode == "continue_real":
        track = _track(con, job["track_id"])
        sdir = track_session_dir(con, job["track_id"])
        if sdir is None:
            raise RuntimeError(f"no resumable session state for track {job['track_id']}")
        cut = float(meta.get("cut_sec") or 56.0)
        duration = float(meta.get("duration") or plan.get("duration_sec") or 180)
        # seed 默认用源曲 seed
        if meta.get("seed"):
            seed = int(meta["seed"])
        else:
            try:
                import numpy as np
                ck = sorted(sdir.glob("compute-*.npz")) or [sdir / "state.npz"]
                z = np.load(ck[0], allow_pickle=False)
                seed = int(json.loads(z["metadata"].item())["options"].get("seed", 31220))
            except Exception:
                seed = 31220
        note_mode = meta.get("creation_note_mode") or "inspiration_only"
        if note_mode == "directed_creation":
            # 实验能力（P3.7 路线）：重建 LM prefix（chat caption + plan caption 两个位置），
            # 保留切点前 music tokens / PCM / latent / 交叉淡化；由 Qwen4 产出的 plan.caption 提供意图。
            caption_override = build_continue_caption(plan)
            lm_cap = (str(plan.get("caption") or "") + " " + str(plan.get("seam_plan") or "")).strip()[:1500]
            spec = {"mode": "continue_real", "job_id": job_id, "source_session_dir": str(sdir),
                    "cut_sec": cut, "duration": duration, "seed": seed,
                    "lm_condition": {"caption": lm_cap, "source": "directed_creation(qwen4)"},
                    "caption_override": caption_override}
            meta["lm_condition_mode"] = "directed"
            meta["lm_condition_text"] = lm_cap[:400]
        else:
            # 默认正式能力 inspiration_only：自然续写，不覆盖任何音乐条件（留言只作灵感记录）。
            caption_override = None
            spec = {"mode": "continue_real", "job_id": job_id, "source_session_dir": str(sdir),
                    "cut_sec": cut, "duration": duration, "seed": seed, "caption_override": None,
                    "natural_continue": True}
    else:
        duration = float(meta.get("duration") or plan.get("duration_sec") or 60)
        seed = int(meta.get("seed") or (62001 + int(hashlib.md5(job_id.encode()).hexdigest()[:6], 16) % 900))
        abc_raw = plan.get("abc") if isinstance(plan.get("abc"), str) else ""
        abc_valid, abc_status = validate_abc(abc_raw)
        caption = build_fresh_caption(plan)
        spec = {"mode": mode, "job_id": job_id, "duration": duration, "seed": seed, "caption": caption,
                "plan_caption": build_plan_caption(plan), "bpm": plan.get("tempo_bpm"),
                "keyscale": plan.get("key"), "timesignature": "4", "abc": abc_valid}
        meta["abc_status"] = abc_status
        meta["abc_used"] = bool(abc_valid)
    TMP = P3 / "tmp"; TMP.mkdir(parents=True, exist_ok=True)
    spec_path = TMP / f"{job_id}.spec.json"
    out_wav = TMP / f"{job_id}.wav"
    res_json = TMP / f"{job_id}.result.json"
    spec.update({"out_wav": str(out_wav), "result_json": str(res_json)})
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    t0 = time.time()
    proc = subprocess.run([sys.executable, str(P3 / "scripts/real_render.py"), str(spec_path)],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=1200,
                          env={**__import__("os").environ})
    render_wall = round(time.time() - t0, 2)
    if proc.returncode != 0 or not res_json.exists():
        raise RuntimeError(f"real_render failed rc={proc.returncode}: {(proc.stdout or '')[-300:]} {(proc.stderr or '')[-500:]}")
    res = json.loads(res_json.read_text())
    if not res.get("ok") or not out_wav.exists() or out_wav.stat().st_size < 5000:
        raise RuntimeError(f"real render not ok: {res.get('error') or res.get('status')}")
    quality = res.get("quality", {})
    if res.get("audio_metrics", {}).get("clip_samples", 0) > 0:
        raise RuntimeError("audio failed quality check: clipping detected")
    work_meta = {
        "real": True, "simulated": False, "origin": "system",
        "mode": mode, "plan_source": plan.get("_source"), "mapping": control_mapping(plan, mode),
        "creation_note_mode": (meta.get("creation_note_mode") or "inspiration_only"),
        "lm_condition_mode": (meta.get("lm_condition_mode") or ("natural_original_condition" if mode == "continue_real" else "fresh")),
        "cut_selection": meta.get("cut_selection") or {"cut_sec": cut, "fade_window_sec": [cut, round(cut + 10.24, 2)],
                                                       "user_click_position_sec": meta.get("user_click_position_sec")},
        "render": {k: res.get(k) for k in ("session_id", "session_dir", "events_file", "timing", "wall_seconds",
                                            "audio_seconds", "samples", "wav_gain", "prefix_check", "seam",
                                            "cut_frame", "retained_seconds", "duration_requested", "seed",
                                            "caption_override_applied", "abc_provided", "abc_len",
                                            "lm_condition_applied", "lm_condition_prefix_len", "music_tokens")},
        "audio_metrics": res.get("audio_metrics"), "quality": quality,
    }
    if mode == "continue_real":
        ev, ev_text = seam_evidence(_track(con, job["track_id"]), float(spec["cut_sec"]))
        work_meta["seam_evidence"] = ev
        work_meta["seam_claims"] = _seam_claims(plan, ev)
    if meta.get("abc_status"):
        work_meta["abc_status"] = meta["abc_status"]
    title = plan.get("title") or f"{mode}·{job['track_id']}"
    work, existed = st.finalize_work(con, job_id, out_wav, title=title, duration_sec=res["audio_seconds"], meta=work_meta)
    # job meta merge
    jrow = con.execute("SELECT meta_json FROM creation_jobs WHERE id=?", (job_id,)).fetchone()
    jm = json.loads(jrow["meta_json"] or "{}")
    jm.update({"rendered": True, "simulated": False, "work_id": work["id"], "render_wall_seconds": render_wall,
               "real_render": True, "audio_seconds": res["audio_seconds"],
               "quality_flags": quality.get("flags"), "abc_status": meta.get("abc_status")})
    if mode == "continue_real":
        jm["seam_evidence_source"] = "audio_chroma_analysis"
        jm["seam_claims_status"] = work_meta["seam_claims"]["status"]
    con.execute("UPDATE creation_jobs SET meta_json=?, updated_at=? WHERE id=?",
                (json.dumps(jm, ensure_ascii=False), st.now(), job_id))
    con.commit()
    return {"work_id": work["id"], "duration_sec": res["audio_seconds"], "render": res}


def control_mapping(plan, mode):
    """Qwen4 plan 字段 → ACE Music 实际参数 的映射（硬/软/未控制）。同时记录是否传入。"""
    abc_status = "—"
    rows = [
        ("duration", plan.get("duration_sec"), "options.duration (+ plan duration 文本 / condition.duration_seconds；续写时同时重算 music_limit)", "hard", "实测音频时长与 tokens"),
        ("bpm", plan.get("tempo_bpm"), "options.bpm → plan 文本 bpm（直接生成/新作）；续写保留原曲 plan（不改）", "hard(fresh) / 未改(continue)", "实测 BPM 估计"),
        ("key", plan.get("key"), "options.keyscale → plan 文本 keyscale（fresh）", "hard(fresh)", "实测调性估计"),
        ("time_signature", plan.get("time_signature"), "options.timesignature", "hard(fresh)", "未可靠检测→待人工"),
        ("caption", str(plan.get("caption"))[:160], "options.caption + options.plan_caption（续写时 → condition.caption 软覆盖，仅影响切点后的 DiT 文本条件）", "soft", "听感/结构统计（待人工）"),
        ("style/mood", f"{plan.get('style')} / {plan.get('mood')}", "拼进 plan_caption（文本条件）", "soft", "听感"),
        ("instrumentation", f"{plan.get('lead_instrument')} + {plan.get('supporting_instruments')}", "拼进 plan_caption/caption（文本）", "soft", "听感/频谱线索（不可靠）"),
        ("structure", len(plan.get("structure", [])), "拼进 plan_caption 文本；ACE 不接分段控制（ABC 可用时由 abc 提供小节结构）", "soft（文本）/ abc 时为硬", "段落 novelty / 能量包络"),
        ("melodic_motif", str(plan.get("melodic_motif"))[:120], "拼进 plan_caption 文本；若 abc 有效则通过 score 硬控制", "soft（文本）/ abc 时为硬", "待人工/ABC 复核"),
        ("seam_plan", str(plan.get("seam_plan"))[:120], "拼接进 continuation caption（condition.caption 软覆盖）；切点位置由 job.cut_sec 硬指定", "soft（文本）+ 硬（切点）", "接缝 RMS/chroma/听感"),
        ("abc", "(见 abc_status)", "options.score → LM 按谱生成（硬控制；需合法 ABC）", "hard（若 abc 有效）", "可对比 ABC 小节/调性/速度"),
        ("seed", "job.meta.seed / 源曲 seed", "options.seed（采样）", "hard", "同 seed 可复现"),
    ]
    return [{"field": r[0], "requested": str(r[1])[:200], "ace_input": r[2], "control": r[3], "objective_check": r[4]} for r in rows]


def _track(con, tid):
    from dj import parse_track
    row = con.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
    if row is None:
        raise KeyError(f"track not found: {tid}")
    return parse_track(row)
