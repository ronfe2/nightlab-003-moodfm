#!/usr/bin/env python3
"""P3.7 · 仅跑 LM 阶段：重建文本/plan prefix + 原始切点前 music tokens 作为 ids 前缀，继续采样。
不渲染音频；输出 p3.7/data/tokens_<variant>.json。"""
import json, sys, time, uuid
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import p37_common as C
from acemusic.process import Worker

def main():
    variant = sys.argv[1] if len(sys.argv) > 1 else "W1"
    tok = C.tokenizer()
    opts, state, info = C.build_state(variant, tok)
    s46 = C.load_s46()
    s46_mt = list(s46["state"]["music_tokens"])
    s46_ids = list(s46["state"]["ids"])
    print(f"[p37_tokens] variant={variant} prefix len {len(state['prefix'])} (was {len(s46['state']['prefix'])}) ids prefix {len(state['ids'])} mt prefix {len(state['music_tokens'])}", flush=True)
    job = {"options": opts, "state": state, "cancel": str(C.P37 / "logs" / f"cancel_{variant}.flag"), "job_id": uuid.uuid4().hex}
    t0 = time.time()
    w = Worker(C.commands()["lm"], C.P37 / "logs" / f"lm_{variant}.log", quiet=True, name="lm")
    try:
        w.wait_ready()
        t_ready = time.time() - t0
        print(f"[p37_tokens] LM ready in {t_ready:.1f}s; sampling...", flush=True)
        w.send(job)
        packets, reader = w.stream()
        ids, mt, stage_end, result, err = [], [], None, None, None
        while True:
            msg = packets.get()
            if isinstance(msg, Exception):
                err = str(msg); break
            ev = msg.get("event")
            if ev == "delta" and msg.get("stage") == "music":
                ids.extend(msg.get("ids", []))
                mt.extend(msg.get("music_tokens", []))
            elif ev == "stage_end" and msg.get("stage") == "music":
                stage_end = msg
            elif ev == "error":
                err = msg.get("message"); break
            elif ev == "result":
                result = msg; break
        reader.join(timeout=2)
    finally:
        w.close()
    wall = round(time.time() - t0, 2)
    if err:
        print("[p37_tokens] ERROR:", err); raise SystemExit(1)
    full_mt = list(state["music_tokens"]) + mt
    full_ids = list(state["ids"]) + ids
    # --- diff vs S46 ---
    pre = list(state["music_tokens"])
    prefix_ok = full_mt[:C.FRAME] == s46_mt[:C.FRAME]
    cut_tokens = full_mt[C.FRAME:]
    s46_post = s46_mt[C.FRAME:]
    first_diff = None
    for i, (a, b) in enumerate(zip(cut_tokens, s46_post)):
        if a != b:
            first_diff = i; break
    if first_diff is None:
        first_diff = min(len(cut_tokens), len(s46_post)) if len(cut_tokens) != len(s46_post) else None
    agree = sum(1 for a, b in zip(cut_tokens, s46_post) if a == b)
    n_cmp = max(len(cut_tokens), len(s46_post))
    stats = {
        "prefix_mt_preserved": prefix_ok, "prefix_len_mt": len(pre),
        "new_total_mt": len(full_mt), "s46_total_mt": len(s46_mt),
        "post_cut_tokens": len(cut_tokens), "s46_post_cut_tokens": len(s46_post),
        "first_diff_offset_after_cut": first_diff,
        "first_diff_frame": (C.FRAME + first_diff) if first_diff is not None else None,
        "first_diff_sec": round((C.FRAME + first_diff) / 25.0, 3) if first_diff is not None else None,
        "post_cut_same_tokens": agree, "post_cut_agreement_rate": round(agree / n_cmp, 4) if n_cmp else None,
        "distinct_tokens_post_cut": len(set(cut_tokens)),
        "s46_distinct_tokens_post_cut": len(set(s46_post)),
        "first_diff_pair": [cut_tokens[first_diff], s46_post[first_diff]] if first_diff is not None and first_diff < min(len(cut_tokens), len(s46_post)) else None,
    }
    out = dict(info, variant=variant, lm_ready_seconds=round(t_ready, 2), wall_seconds=wall,
               stage_end=stage_end, result=result,
               tokens={"ids_new": ids, "music_tokens_new": mt},
               full_ids=[int(x) for x in full_ids], full_music_tokens=[int(x) for x in full_mt],
               condition=state["condition"], metadata=state["metadata"], plan=state["plan"],
               prefix=state["prefix"], stats=stats)
    p = C.P37 / "data" / f"tokens_{variant}.json"
    p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("[p37_tokens] wall", wall, "s | stats:", json.dumps(stats, ensure_ascii=False), flush=True)
    print("[p37_tokens] saved", p, flush=True)

if __name__ == "__main__":
    main()
