#!/usr/bin/env python3
"""P3.7 · 用 tokens_<variant>.json 中已采样的新 music tokens 完整渲染（复用原有 PCM 前缀 + Timeline.fork 交叉淡化）。"""
import json, shutil, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import p37_common as C
from acemusic.options import validate_options
from acemusic.session import Session
from acemusic.timeline import Timeline
from acemusic.pipeline import Pipeline
from acemusic.audio_output import committed_pcm, write_wav

def main():
    variant = sys.argv[1] if len(sys.argv) > 1 else "W1"
    tk = json.loads((C.P37 / "data" / f"tokens_{variant}.json").read_text())
    base = C.load_s46()
    opts = validate_options({**base["options"], "duration": 180.0, "seed": C.SEED})
    st = {
        "stage": "music", "prefix": tk["prefix"], "ids": tk["full_ids"], "music_tokens": tk["full_music_tokens"],
        "plan": tk["plan"], "metadata": tk["metadata"], "condition": tk["condition"],
        "music_limit": 4500, "music_id_range": base["state"]["music_id_range"], "lm_complete": True,
    }
    src = C.load_g2b()
    frame = C.FRAME
    sample = frame * C.SAMPLES_PER_FRAME
    tl = Timeline(opts.get("redo", 16), fixed_window=opts.get("fixed_window", False))
    tl.latent = src["latent"].copy()
    if len(src["first_packet_latent"]):
        tl.first_packet_latent = src["first_packet_latent"].copy()
    tl.committed = src["committed"]
    branch_tl = tl.fork(frame, src["pcm"])
    s = Session(C.P37 / "library" / "versions", opts)
    s.timeline = branch_tl
    s.state = st
    s.append(0, src["pcm"][:sample], retained=True)
    s.emit("plan", text=st.get("plan", ""))
    s.emit("metadata", metadata=st.get("metadata", {}), condition=st.get("condition", {}))
    s.emit("fork", source=src["id"], cut_frame=frame, seconds=frame / C.FRAME_RATE, seed=C.SEED,
           p37_variant=variant, lm_condition="manual_p37")
    s.save()
    print(f"[p37_render] session {s.id} dir {s.directory} tokens {len(st['music_tokens'])}", flush=True)
    t0 = time.time()
    pipeline = Pipeline(C.commands(), C.P37 / "logs" / "pipeline", staged=False, quiet=True)
    try:
        pipeline.run(s)
    finally:
        pipeline.close()
    wall = round(time.time() - t0, 2)
    audio = committed_pcm(s.pcm)
    wav = C.P37 / "audio" / f"p37_{variant}.wav"
    gain = write_wav(audio, wav) if len(audio) else 0.0
    ev_dst = C.P37 / "logs" / f"{variant}.events.jsonl"
    if (s.directory / "events.jsonl").exists():
        shutil.copyfile(s.directory / "events.jsonl", ev_dst)
    meta = dict(variant=variant, session_id=s.id, session_dir=str(s.directory.relative_to(C.ROOT)),
                status=s.status, wall_seconds=wall, samples=int(len(audio)),
                audio_seconds=round(len(audio) / C.SAMPLE_RATE, 3), wav=str(wav.relative_to(C.ROOT)),
                wav_gain=gain, music_tokens=len(st["music_tokens"]),
                options={k: v for k, v in s.options.items() if k != "score"})
    (C.P37 / "logs" / f"{variant}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print(f"[p37_render] done status={s.status} audio={meta['audio_seconds']}s wall={wall}s gain={gain}", flush=True)

if __name__ == "__main__":
    main()
