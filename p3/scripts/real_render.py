#!/usr/bin/env python3
"""NL-003 P3.5 · 真实渲染子进程：用 ACE Music（MLX 4-bit）执行真实渲染并把 WAV 写到临时文件。

用法：<runtime venv python> p3/scripts/real_render.py <spec.json>
spec:
  mode: continue_real | same_direction_new | radio_fill
  job_id, out_wav (临时路径), result_json
  continue_real: source_session_dir, cut_sec, duration, seed, caption_override (soft, DiT condition)
  same_direction_new/radio_fill: duration, seed, caption, plan_caption, bpm (number), keyscale, timesignature, abc (optional)
写入：out_wav（真实音频）+ result_json（指标、状态、durations等）
"""
import json
import math
import shutil
import sys
import time
import traceback
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
MODELS = ROOT / "models"
sys.path.insert(0, str(ROOT / "ace-music"))

from acemusic.backend import add_model_arguments, worker_commands  # noqa: E402
from acemusic.options import validate_options  # noqa: E402
from acemusic.session import Session  # noqa: E402
from acemusic.timeline import FRAME_RATE, SAMPLE_RATE, SAMPLES_PER_FRAME, Timeline  # noqa: E402
from acemusic.pipeline import Pipeline  # noqa: E402
from acemusic.audio_output import committed_pcm, write_wav  # noqa: E402

TOKENIZER = {}


def model_args():
    import argparse
    p = argparse.ArgumentParser(add_help=False)
    add_model_arguments(p)
    args = p.parse_args(["--models", str(MODELS), "--backend", "mlx"])
    args.lm_backend = None
    args.staged = False
    return args


def tokenizer():
    if "tok" not in TOKENIZER:
        from transformers import AutoTokenizer
        TOKENIZER["tok"] = AutoTokenizer.from_pretrained(str(MODELS / "lm-mlx-4bit"), trust_remote_code=True)
    return TOKENIZER["tok"]


def load_session_arrays(session_dir: Path):
    """读会话中间状态：compute-*.npz（引擎格式）或 state.npz（Session.save 格式）。"""
    d = Path(session_dir)
    ck = sorted(d.glob("compute-*.npz"))
    if ck:
        z = np.load(ck[0], allow_pickle=False)
    else:
        z = np.load(d / "state.npz", allow_pickle=False)
    meta = json.loads(z["metadata"].item())
    pcm = np.memmap(d / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
    return meta, z, pcm


def prep_continue(spec):
    d = Path(spec["source_session_dir"])
    meta, z, pcm = load_session_arrays(d)
    src_opts = meta["options"]
    src_state = meta["state"]
    dur = float(spec["duration"])
    seed = int(spec.get("seed", src_opts.get("seed", 31220)))
    cut = float(spec["cut_sec"])
    frame = int(cut * FRAME_RATE) // 2 * 2
    tok = tokenizer()
    opts = validate_options({**src_opts, "duration": dur, "seed": seed})
    lm_cond = spec.get("lm_condition") or None
    st = json.loads(json.dumps(src_state))
    st.pop("lm_complete", None)
    first, last = st["music_id_range"]
    pos, count = 0, 0
    for pos, t in enumerate(src_state["ids"], 1):
        count += first <= t <= last
        if count == frame:
            break
    if count != frame:
        raise ValueError(f"cut frame {frame} not in token prefix ({count})")
    info = {"kind": "continue_real", "cut_requested": cut, "cut_frame": frame, "retained_seconds": frame / FRAME_RATE,
            "retained_samples": frame * SAMPLES_PER_FRAME, "duration_requested": dur, "seed": seed,
            "caption_override_applied": False, "lm_condition_applied": False}
    if lm_cond and lm_cond.get("caption"):
        # P3.7 隔离实验路径（directed_creation）：重建 LM 文本/plan prefix 两个 caption 位置，
        # 保留切点前 music tokens 作为 ids 前缀重新 prefill（LM 会重新采样后续 tokens）；
        # 同时把同一 caption 写入 condition（供切点后 DiT 窗口使用）。
        from acemusic.lm import contract
        cap = str(lm_cond["caption"])
        plan_txt = contract.replace_cot_duration(src_state["plan"], dur, units_per_second=1)
        plan_txt = contract.replace_cot_caption(plan_txt, cap)
        user = contract.prepare_user_prompt(cap, src_state.get("condition", {}).get("lyrics", ""))
        chat = contract.build_chat_prompt(user + "\n\n# Reference\nnone\nuse_abc: false")
        prefix = list(map(int, tok.encode(chat + plan_txt + "\n\n", add_special_tokens=False)))
        st.update({"stage": "music", "prefix": prefix, "plan": plan_txt,
                   "ids": list(src_state["ids"][:pos]), "music_tokens": list(src_state["music_tokens"][:frame])})
        cond = dict(src_state["condition"])
        cond.update({"caption": cap, "caption_source": lm_cond.get("source", "directed_creation"),
                     "duration_seconds": float(dur)})
        st["condition"] = cond
        st["metadata"] = dict(src_state["metadata"], duration=dur, caption=cap)
        info.update({"lm_condition_applied": True, "lm_condition_prefix_len": len(prefix),
                     "lm_condition_source": lm_cond.get("source"), "caption_override_applied": True})
    else:
        txt = tok.decode(src_state["prefix"], skip_special_tokens=False)
        import re
        txt2 = re.sub(r"duration:\s*\d+", f"duration: {dur}", txt, count=1)
        st["prefix"] = list(map(int, tok.encode(txt2, add_special_tokens=False)))
        st["ids"] = list(src_state["ids"][:pos])
        st["music_tokens"] = list(src_state["music_tokens"][:frame])
        st["metadata"] = dict(st["metadata"], duration=dur)
        st["condition"] = dict(st["condition"], duration_seconds=float(dur))
        if spec.get("caption_override"):
            st["condition"]["caption"] = spec["caption_override"]       # 软控制：DiT 文本条件
            st["condition"]["caption_source"] = "qwen4_plan(soft)"
            info["caption_override_applied"] = True
        if spec.get("natural_continue"):
            info["natural_continue"] = True
    tl = Timeline(opts.get("redo", 16), fixed_window=opts.get("fixed_window", False))
    tl.latent = z["latent"].copy()
    fpl = z.get("first_packet_latent")
    if fpl is not None and len(fpl):
        tl.first_packet_latent = fpl.copy()
    tl.committed = int(meta["committed"])
    branch_tl = tl.fork(frame, pcm)
    s = Session(ROOT / "p3/library/versions", opts)
    s.timeline = branch_tl
    s.state = st
    s.append(0, pcm[: frame * SAMPLES_PER_FRAME], retained=True)
    s.emit("fork", source=spec.get("source_session_dir"), cut_frame=frame, seconds=frame / FRAME_RATE, seed=seed)
    s.emit("plan", text=st.get("plan", ""))
    s.save()
    src_pcm = np.array(pcm[: frame * SAMPLES_PER_FRAME])
    return s, info, src_pcm


def prep_fresh(spec):
    dur = float(spec["duration"])
    seed = int(spec.get("seed", 62001))
    abc = spec.get("abc") or None
    base = {
        "caption": spec["caption"], "lyrics": "", "seed": seed, "duration": dur,
        "plan_caption": spec.get("plan_caption") or spec["caption"],
        "bpm": spec.get("bpm"), "keyscale": spec.get("keyscale"),
        "timesignature": spec.get("timesignature"),
        "language": "zxx", "abc": bool(abc), "music": True, "score": abc,
        "cfg_scale": 1.0, "fixed_window": True, "streaming": True, "redo": 16,
        "sampler": "midpoint", "steps": 16,
    }
    opts = validate_options({k: v for k, v in base.items() if v is not None})
    s = Session(ROOT / "p3/library/versions", opts)
    info = {"kind": spec["mode"], "duration_requested": dur, "seed": seed, "abc_provided": bool(abc),
            "abc_len": len(abc) if abc else 0}
    return s, info, None


def audio_metrics(wav_path: Path):
    import soundfile as sf
    x, sr = sf.read(str(wav_path), always_2d=True)
    dur = len(x) / sr
    peak = float(np.max(np.abs(x)))
    clip = int(np.sum(np.abs(x) >= 0.999))
    rms = float(np.sqrt(np.mean(x ** 2)))
    return {"sample_rate": sr, "channels": int(x.shape[1]), "duration_sec": round(dur, 3),
            "peak_dbfs": round(20 * math.log10(peak + 1e-12), 2),
            "rms_dbfs": round(20 * math.log10(rms + 1e-12), 2), "clip_samples": clip}


def quality_flags(wav_path: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("q15", ROOT / "p1.5/quality.py")
    q = importlib.util.module_from_spec(spec); spec.loader.exec_module(q)
    r = q.analyze(wav_path)
    return {"flags": r["flags"], "tail_resurgence": r["tail_resurgence"],
            "tail_resurgence_db": r["tail_resurgence_db"], "tail_resurgence_at": r["tail_resurgence_at_sec"],
            "tail_silence_sec": r["tail_silence_sec"], "hf_gt8k_ratio": r["hf_gt8k_ratio"]}


def main():
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_wav = Path(spec["out_wav"]); out_json = Path(spec["result_json"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    res = {"ok": False, "job_id": spec.get("job_id"), "mode": spec.get("mode")}
    t0 = time.time()
    try:
        if spec["mode"] == "continue_real":
            sess, info, src_pcm = prep_continue(spec)
        else:
            sess, info, src_pcm = prep_fresh(spec)
        res.update(info)
        res["session_id"] = sess.id
        res["session_dir"] = str(sess.directory.relative_to(ROOT))
        pipeline = Pipeline(worker_commands(model_args()), ROOT / "p3/logs/real_pipeline", staged=False, quiet=True)
        try:
            pipeline.run(sess)
        finally:
            pipeline.close()
        res["status"] = sess.status
        audio = committed_pcm(sess.pcm)
        res["samples"] = int(len(audio)); res["audio_seconds"] = round(len(audio) / SAMPLE_RATE, 3)
        res["music_tokens"] = len((sess.state or {}).get("music_tokens", []))
        if sess.status == "complete" and len(audio) > 0:
            gain = write_wav(audio, out_wav)
            res["wav_gain"] = gain
            res.update({"audio_metrics": audio_metrics(out_wav), "quality": quality_flags(out_wav)})
            if src_pcm is not None and spec["mode"] == "continue_real":
                a = np.memmap(sess.directory / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
                n = len(src_pcm)
                res["prefix_check"] = {"retained_samples": int(n), "retained_seconds": round(n / SAMPLE_RATE, 3),
                                       "bit_identical": bool(np.array_equal(a[:n], src_pcm)),
                                       "max_abs_diff": float(np.max(np.abs(a[:n] - src_pcm)))}
                # seam metrics
                mono = a.mean(axis=1); d = np.abs(np.diff(mono)); i = n
                near = float(d[max(0, i - 4800):i + 4800].max()); p999 = float(np.percentile(d, 99.9))
                rb = 20 * math.log10(float(np.sqrt(np.mean(mono[i - 2400:i] ** 2))) + 1e-12)
                ra = 20 * math.log10(float(np.sqrt(np.mean(mono[i:i + 2400] ** 2))) + 1e-12)
                res["seam"] = {"rms_before_db": round(rb, 1), "rms_after_db": round(ra, 1),
                               "rms_step_db": round(ra - rb, 1), "max_diff_near": round(near, 4),
                               "p999_diff": round(p999, 4), "click_suspected": bool(near > p999 * 1.5)}
            # events summary
            evp = sess.directory / "events.jsonl"
            evs = [json.loads(l) for l in evp.read_text().splitlines() if l.strip()]
            def getev(name):
                return next((e for e in evs if e.get("event") == name), None)
            st_done = next((e for e in evs if e.get("event") == "status" and e.get("status") == "complete"), None)
            res["timing"] = {"service_total_sec": round(st_done["elapsed"], 2) if st_done else None,
                             "first_pcm_sec": getev("first_pcm",)["elapsed"] if getev("first_pcm") else None}
            res["events_file"] = str(evp.relative_to(ROOT))
            res["ok"] = True
        else:
            err = next((e.get("message") for e in reversed(sess.events) if e.get("event") == "error"), "unknown")
            res["error"] = f"render status={sess.status}: {err}"
    except Exception as e:  # noqa
        res["error"] = repr(e)
        res["traceback"] = traceback.format_exc()[-1500:]
    res["wall_seconds"] = round(time.time() - t0, 2)
    out_json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: res.get(k) for k in ("ok", "mode", "status", "audio_seconds", "wall_seconds", "error")}, ensure_ascii=False))
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
