#!/usr/bin/env python3
"""P3.7 common: load P2.5 S46 baseline + G2b source, manual LM continuation conditions."""
import argparse, copy, json, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
P37 = ROOT / "p3.7"
MODELS = ROOT / "models"
sys.path.insert(0, str(ROOT / "ace-music"))

from acemusic.backend import add_model_arguments, worker_commands  # noqa: E402
from acemusic.options import validate_options  # noqa: E402
from acemusic.session import Session  # noqa: E402
from acemusic.timeline import FRAME_RATE, SAMPLE_RATE, SAMPLES_PER_FRAME, Timeline  # noqa: E402
from acemusic.pipeline import Pipeline  # noqa: E402
from acemusic.lm import contract  # noqa: E402
from acemusic.audio_output import committed_pcm, write_wav  # noqa: E402

S46_DIR = ROOT / "p2.5/library/versions/0a8464b6717b43329710ad5a2bfdda9f"
S46_WAV = ROOT / "p2.5/audio/S46.wav"
G2B_ID = json.loads((ROOT / "p1.5/logs/G2b-31220.result.json").read_text())["id"]
CUT = 46.16
FRAME = int(CUT * FRAME_RATE) // 2 * 2   # 1154
SEED = 31220

# P3.7 manual LM condition (bypasses Qwen4). Keeps original BPM 78 / D major / 4/4 /
# warm chamber core, changes continuation direction: light bouncy woodwind-led new theme,
# livelier rhythm, sustained cello bass weakened/removed, return to warm quiet original mood.
NEW_CAPTION = (
    "Instrumental warm chamber music, 78 BPM in D major, no vocals, no drums. "
    "The opening felt piano and fingerpicked nylon guitar phrase returns, then the music "
    "turns lighter and more playful: a solo wooden flute leads a new, clear, slightly "
    "bouncy melody with dotted rhythms, grace notes and short staccato leaps, answered by "
    "a clarinet in playful call-and-response, while the rhythmic pulse becomes more lively "
    "and gently dancing. The sustained cello drone fades into the background and drops "
    "out; the bass stays light and airy. In the middle section a distinct new woodwind "
    "theme is clearly stated and developed, then the piece calms down and returns to the "
    "original warm, quiet, tender mood with felt piano and nylon guitar, gentle fade-out ending."
)

VARIANTS = {
    "W2": {
        "caption": (
            "Instrumental warm chamber music, 78 BPM in D major, no vocals, no drums. "
            "The opening felt piano and fingerpicked nylon guitar phrase returns, then the "
            "continuation becomes warmer, calmer and more introspective, staying mainly in the "
            "middle and lower register: soft, connected sustained strings (viola and cello) and "
            "restrained felt piano carry long, flowing, gently unfolding melodic phrases with "
            "sparse, unhurried note events and much air between them. Keep the original theme "
            "recognizable in a slow, smooth development; avoid bouncy woodwinds, bright "
            "percussion, active syncopation and short dense melodies. The piece gradually "
            "settles back into a quiet, peaceful ending, gentle fade-out."
        ),
        "note": "manual LM condition (reverse contrast): warm calm introspective, mid-low register, connected strings + restrained piano, long phrases, sparse events, no bouncy woodwind, quiet ending (78 BPM / D major kept)",
    },

    "W1": {
        "caption": NEW_CAPTION,
        "note": "manual LM condition: woodwind-led lively new theme, less cello, return to warm quiet ending (78 BPM / D major kept)",
    },
}


def model_args():
    p = argparse.ArgumentParser(add_help=False)
    add_model_arguments(p)
    args = p.parse_args(["--models", str(MODELS), "--backend", "mlx"])
    args.lm_backend = None
    args.staged = False
    return args


def commands():
    return worker_commands(model_args())


def tokenizer():
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(str(MODELS / "lm-mlx-4bit"), trust_remote_code=True)


def load_s46():
    z = np.load(S46_DIR / "state.npz", allow_pickle=False)
    meta = json.loads(z["metadata"].item())
    opts = json.loads((ROOT / "p2.5/logs/S46.meta.json").read_text())["options"]
    return {"options": opts, "state": meta["state"], "meta": meta}


def load_g2b():
    d = ROOT / "p1.5/library/versions" / G2B_ID
    job = json.loads((d / "session.json").read_text())
    z = np.load(d / job["checkpoint"], allow_pickle=False)
    meta = json.loads(z["metadata"].item())
    pcm = np.memmap(d / "audio.f32", dtype="<f4", mode="r", shape=(meta["committed"], 2))
    return {"id": G2B_ID, "dir": d, "job": job, "options": job["options"], "state": meta["state"],
            "latent": z["latent"], "first_packet_latent": z["first_packet_latent"],
            "committed": meta["committed"], "pcm": pcm}


def cut_ids_position(state):
    first, last = state["music_id_range"]
    count, pos = 0, 0
    for pos, t in enumerate(state["ids"], 1):
        count += first <= t <= last
        if count == FRAME:
            break
    if count != FRAME:
        raise ValueError(f"cut frame {FRAME} not inside token prefix ({count})")
    return pos


def build_state(variant, tok):
    """S46 的 options 原样复用（seed 31220 / duration 180 / 同采样配置），
    只重建 LM 文本条件（chat caption + plan caption），并把音乐 token 前缀截回切点帧。"""
    base = load_s46()
    opts = validate_options({**base["options"], "duration": 180.0, "seed": SEED})
    st0 = base["state"]
    v = VARIANTS[variant]
    caption = v["caption"]
    plan = contract.replace_cot_duration(st0["plan"], 180.0, units_per_second=1)
    plan = contract.replace_cot_caption(plan, caption)
    assert "duration: 180" in plan, plan
    # sanity: plan fields kept
    meta = contract.parse_cot_metadata(plan)
    assert meta.get("bpm") == 78 and meta.get("keyscale") == "D major" and str(meta.get("timesignature")) == "4", meta
    user = contract.prepare_user_prompt(caption, st0.get("condition", {}).get("lyrics", ""))
    chat = contract.build_chat_prompt(user + "\n\n# Reference\nnone\nuse_abc: false")
    prefix = tok.encode(chat + plan + "\n\n", add_special_tokens=False)
    pos = cut_ids_position(st0)
    ids_pre = list(st0["ids"][:pos])
    mt_pre = list(st0["music_tokens"][:FRAME])
    assert len(mt_pre) == FRAME and all(
        st0["music_id_range"][0] <= t <= st0["music_id_range"][1] for t in ids_pre
    ), "prefix ids mix non-music tokens"
    condition = {
        "caption": caption, "lyrics": st0["condition"].get("lyrics", ""),
        "duration_seconds": 180.0, "bpm": 78, "timesignature": "4", "keyscale": "D major",
        "vocal_language": "zxx", "caption_source": "manual_p37",
    }
    metadata = dict(meta, duration=180.0, caption=caption)
    state = {
        "stage": "music", "prefix": list(map(int, prefix)), "ids": ids_pre, "music_tokens": mt_pre,
        "plan": plan, "metadata": metadata, "condition": condition,
        "music_limit": st0["music_limit"], "music_id_range": st0["music_id_range"],
    }
    return opts, state, {"variant": variant, "cut_frame": FRAME, "ids_pos": pos,
                         "prefix_len": len(prefix), "prefix_text": chat + plan + "\n\n",
                         "old_prefix_text": tok.decode(st0["prefix"], skip_special_tokens=False),
                         "old_plan": st0["plan"], "new_plan": plan, "caption": caption}


def trim_state_for_fork(tok_prefix_state):
    return tok_prefix_state
