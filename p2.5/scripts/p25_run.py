#!/usr/bin/env python3
"""NL-003 P2 · 《旧日来信》实验跑批脚本（复用已安装的 acemusic 0.3.2 模块，不修改安装环境）。

用法（用 acemusic 的 runtime venv python 跑）：
  <venv python> p2/scripts/p2_run.py run <name> [<name> ...]   # 按 p2/scripts/jobs.json 定义依次跑
每次调用创建一个 Pipeline（模型常驻本进程），顺序执行多个 job；产物：
  p2/audio/<name>.wav · p2/logs/<name>.events.jsonl · p2/logs/<name>.meta.json
  p2/library/versions/<newid>/{state.npz,audio.f32,...}（会话完整落盘）

job 类型：
  extend : 从 G2b 的 checkpoint 续写 —— 保留前 cut 秒 PCM/音乐 tokens/DiT latent，改 duration 续到目标秒
  fresh  : 复用 G2b 的 options（caption/plan_caption/bpm/keyseed…），只改 duration/seed，全新生成
  outline: 给定 ABC 乐谱（--score 等价）+ 目标时长，结构化创作
"""
import argparse
import copy
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
P2 = ROOT / "p2.5"
MODELS = ROOT / "models"
sys.path.insert(0, str(ROOT / "ace-music"))

from acemusic.backend import add_model_arguments, worker_commands  # noqa: E402
from acemusic.options import validate_options  # noqa: E402
from acemusic.session import Session  # noqa: E402
from acemusic.timeline import FRAME_RATE, SAMPLE_RATE, SAMPLES_PER_FRAME, Timeline  # noqa: E402
from acemusic.pipeline import Pipeline  # noqa: E402
from acemusic.audio_output import committed_pcm, write_wav  # noqa: E402

SRC_ID = None


def model_args():
    p = argparse.ArgumentParser(add_help=False)
    add_model_arguments(p)
    args = p.parse_args(["--models", str(MODELS), "--backend", "mlx"])
    args.lm_backend = None
    args.staged = False
    return args


def load_g2b():
    """Load G2b (P1.5) saved session: options, state, checkpoint arrays, PCM."""
    sid = json.loads((ROOT / "p1.5/logs/G2b-31220.result.json").read_text())["id"]
    d = ROOT / "p1.5/library" / "versions" / sid
    job = json.loads((d / "session.json").read_text())
    ck = job["checkpoint"]
    z = np.load(d / ck, allow_pickle=False)
    meta = json.loads(z["metadata"].item())
    pcm = np.memmap(d / "audio.f32", dtype="<f4", mode="r", shape=(meta["committed"], 2))
    return dict(id=sid, dir=d, job=job, options=job["options"], state=meta["state"],
                latent=z["latent"], first_packet_latent=z["first_packet_latent"],
                committed=meta["committed"], pcm=pcm)


def tokenizer():
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(str(MODELS / "lm-mlx-4bit"), trust_remote_code=True)


def plan_text_with_duration(state, dur, tok):
    """Replace only the plan's duration line in the LM prompt prefix (keeps tokens/ids untouched)."""
    txt = tok.decode(state["prefix"], skip_special_tokens=False)
    old = f"duration: {int(state['metadata'].get('duration', 60))}"
    if old in txt:
        txt2 = txt.replace(old, f"duration: {dur}")
    else:
        import re
        txt2 = re.sub(r"duration:\s*\d+", f"duration: {dur}", txt, count=1)
    new_pref = tok.encode(txt2, add_special_tokens=False)
    st = copy.deepcopy(state)
    st["prefix"] = list(map(int, new_pref))
    return st


def prep_extend(name, spec, src, tok):
    cut = float(spec["cut"])
    dur = float(spec["duration"])
    seed = int(spec.get("seed", src["options"]["seed"]))
    frame = int(cut * FRAME_RATE) // 2 * 2
    sample = frame * SAMPLES_PER_FRAME
    opts = validate_options({**src["options"], "duration": dur, "seed": seed})
    st = plan_text_with_duration(src["state"], dur, tok)
    st.pop("lm_complete", None)
    # truncate token ids at cut frame
    first, last = st["music_id_range"]
    pos, count = 0, 0
    for pos, t in enumerate(st["ids"], 1):
        count += first <= t <= last
        if count == frame:
            break
    if count != frame:
        raise ValueError(f"cut frame {frame} not inside token prefix ({count})")
    st["ids"] = st["ids"][:pos]
    st["music_tokens"] = st["music_tokens"][:frame]
    st["metadata"] = dict(st["metadata"], duration=dur)
    st["condition"] = dict(st["condition"], duration_seconds=float(dur))

    tl = Timeline(opts.get("redo", 16), fixed_window=opts.get("fixed_window", False))
    tl.latent = src["latent"].copy()
    if len(src["first_packet_latent"]):
        tl.first_packet_latent = src["first_packet_latent"].copy()
    tl.committed = src["committed"]
    branch_tl = tl.fork(frame, src["pcm"])

    s = Session(P2 / "library" / "versions", opts)
    s.timeline = branch_tl
    s.state = st
    s.append(0, src["pcm"][:sample], retained=True)
    s.emit("plan", text=st.get("plan", ""))
    s.emit("metadata", metadata=st.get("metadata", {}), condition=st.get("condition", {}))
    s.emit("fork", source=src["id"], cut_frame=frame, seconds=frame / FRAME_RATE, seed=seed)
    s.save()
    return s, dict(kind="extend", source=src["id"], cut_requested=cut, cut_frame=frame,
                   retained_seconds=frame / FRAME_RATE, retained_samples=sample,
                   duration_requested=dur, seed=seed)


def prep_fresh(name, spec, src, tok):
    dur = float(spec["duration"])
    seed = int(spec.get("seed", src["options"]["seed"]))
    base = dict(src["options"])
    if "caption" in spec:
        base["caption"] = spec["caption"]
    if "plan_caption" in spec:
        base["plan_caption"] = spec["plan_caption"]
    opts = validate_options({**base, "duration": dur, "seed": seed})
    s = Session(P2 / "library" / "versions", opts)
    return s, dict(kind="fresh", duration_requested=dur, seed=seed, reused_options=True)


def prep_outline(name, spec, src, tok):
    dur = float(spec["duration"])
    seed = int(spec.get("seed", src["options"]["seed"]))
    abc_text = (ROOT / spec["abc_file"]).read_text(encoding="utf-8")
    base = {
        "caption": spec.get("caption", src["options"]["caption"]),
        "lyrics": "",
        "seed": seed,
        "duration": dur,
        "score": abc_text,
        "music": True,
        "abc": True,
        "plan_caption": spec.get("plan_caption", src["options"].get("plan_caption", "")),
        "bpm": spec.get("bpm"),
        "keyscale": spec.get("keyscale"),
        "timesignature": spec.get("timesignature"),
        "language": "zxx",
        "cfg_scale": 1.0,
        "fixed_window": True,
        "streaming": True,
        "redo": 16,
        "sampler": "midpoint",
        "steps": 16,
    }
    opts = validate_options({k: v for k, v in base.items() if v is not None})
    s = Session(P2 / "library" / "versions", opts)
    return s, dict(kind="outline", duration_requested=dur, seed=seed, abc_file=spec["abc_file"],
                   abc_bars=None, plan_caption=base["plan_caption"][:120])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["run"])
    ap.add_argument("names", nargs="+")
    ap.add_argument("--jobs", type=Path, default=P2 / "scripts" / "jobs.json")
    a = ap.parse_args()
    jobs = json.loads(a.jobs.read_text(encoding="utf-8"))
    src = load_g2b()
    tok = tokenizer()
    args = model_args()
    commands = worker_commands(args)
    (P2 / "logs").mkdir(parents=True, exist_ok=True)
    (P2 / "library" / "versions").mkdir(parents=True, exist_ok=True)
    print(f"[p2_run] starting pipeline (workers launch on first job) ...", flush=True)
    t_pipe = time.time()
    pipeline = Pipeline(commands, P2 / "logs" / "pipeline", staged=False, quiet=True)
    try:
        for name in a.names:
            spec = jobs[name]
            jobtype = spec["type"]
            if jobtype == "extend":
                sess, info = prep_extend(name, spec, src, tok)
            elif jobtype == "fresh":
                sess, info = prep_fresh(name, spec, src, tok)
            elif jobtype == "outline":
                sess, info = prep_outline(name, spec, src, tok)
            else:
                raise ValueError(jobtype)
            t0 = time.time()
            print(f"[p2_run] {name}: {jobtype} -> session {sess.id} ...", flush=True)
            try:
                pipeline.run(sess)
            except Exception as e:
                print(f"[p2_run] {name} ERROR: {e}", flush=True)
                info["error"] = str(e)
            wall = round(time.time() - t0, 2)
            audio = committed_pcm(sess.pcm)
            wav = P2 / "audio" / f"{name}.wav"
            gain = 0.0
            if len(audio):
                gain = write_wav(audio, wav)
            # save records
            ev_src = sess.directory / "events.jsonl"
            ev_dst = P2 / "logs" / f"{name}.events.jsonl"
            if ev_src.exists():
                shutil.copyfile(ev_src, ev_dst)
            info.update(
                name=name, session_id=sess.id, status=sess.status, wall_seconds=wall,
                samples=int(len(audio)), audio_seconds=round(len(audio) / SAMPLE_RATE, 3),
                wav=str(wav.relative_to(ROOT)) if wav.exists() else None, wav_gain=gain,
                session_dir=str(sess.directory.relative_to(ROOT)),
                options={k: v for k, v in sess.options.items() if k not in ("score",)},
                music_tokens=len((sess.state or {}).get("music_tokens", [])),
                has_abc=bool((sess.state or {}).get("abc")),
            )
            (P2 / "logs" / f"{name}.meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
            print(f"[p2_run] {name} done: status={sess.status} {info['audio_seconds']}s wall={wall}s tokens={info['music_tokens']}", flush=True)
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
