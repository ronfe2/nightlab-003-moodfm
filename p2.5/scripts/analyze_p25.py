#!/usr/bin/env python3
"""NL-003 P2.5 · 切点实验客观分析（辅助；接缝听感仍由人判断）。

读取 p2.5/logs/<name>.meta.json 与 p2.5/library/versions/<id>/state.npz，对 A1/S37/S46/S52 计算：
  - 保留前缀长度 & 与 G2b 原曲 PCM 是否逐采样一致
  - 前缀 music tokens 是否复用
  - 接缝处：RMS 阶跃、相邻采样差 vs 全曲 p99.9（爆音）、前后 10 s chroma 连续性
  - 续写段与 A1 的相似度（1 s chroma 序列，仅作参考）
  - 主题回归（0-8 s 主题指纹滑窗 top）、曲内重复度、ending quality flag
写 p2.5/metrics.json，并把辅助文字注入 p2.5/seams.html 的 SEAM_METRICS。
"""
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent.parent
P25 = ROOT / "p2.5"
SRC = ROOT / "p1.5/library/versions/8577ee419e4546978a64ffe61cd0bcb3"
SRC_WAV = ROOT / "p1.5/audio/G2b-31220.wav"
NAMES = ["A1", "S37", "S46", "S52"]
CUTS = {"A1": 56.0, "S37": 36.96, "S46": 46.16, "S52": 52.32}


def _load(mod, path):
    spec = importlib.util.spec_from_file_location(mod, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


Q = _load("p15_quality", ROOT / "p1.5/quality.py")


def chroma_blocks(mono, sr):
    nfft, hop = 4096, 2048
    win = np.hanning(nfft)
    n = 1 + (len(mono) - nfft) // hop
    idx = np.arange(nfft)[None, :] + hop * np.arange(n)[:, None]
    S = np.abs(np.fft.rfft(mono[idx] * win, axis=1)) ** 2
    f = np.fft.rfftfreq(nfft, 1 / sr)
    mk = (f >= 65) & (f <= 2000); f = f[mk]; p = S[:, mk]
    pc = np.round(69 + 12 * np.log2(f / 440.0)).astype(int) % 12
    fps = sr / hop; blk = int(round(fps)); nb = p.shape[0] // blk
    C = np.zeros((nb, 12))
    for i in range(nb):
        seg = p[i * blk:(i + 1) * blk]
        for k in range(12):
            C[i, k] = seg[:, pc == k].sum()
    return C / (np.linalg.norm(C, axis=1, keepdims=True) + 1e-12)


def norm(v):
    return v / (np.linalg.norm(v) + 1e-12)


def main():
    src_pcm = np.memmap(SRC / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
    src_state = json.loads(np.load(sorted(SRC.glob("compute-*.npz"))[0], allow_pickle=False)["metadata"].item())["state"]
    src_wav, sr = sf.read(str(SRC_WAV), always_2d=True)
    src_mono = src_wav.mean(axis=1)
    out = {}
    for name in NAMES:
        meta = json.loads((P25 / "logs" / f"{name}.meta.json").read_text())
        cut = CUTS[name]
        frame = int(cut * 25) // 2 * 2
        n = frame * 1920
        d = ROOT / meta["session_dir"]
        a = np.memmap(d / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
        z = np.load(d / "state.npz", allow_pickle=False)
        st = json.loads(z["metadata"].item())["state"]
        tokens = st["music_tokens"]
        # 前缀 PCM 一致
        same_pcm = bool(np.array_equal(a[:n], src_pcm[:n]))
        maxdiff = float(np.max(np.abs(a[:n] - src_pcm[:n])))
        # 前缀 tokens 复用
        tok_same = tokens[:frame] == src_state["music_tokens"][:frame]
        # 接缝（stereo mean mono）
        mono = a.mean(axis=1)
        i = n
        d_abs = np.abs(np.diff(mono))
        near = float(d_abs[max(0, i - 4800):i + 4800].max())
        p999 = float(np.percentile(d_abs, 99.9))
        rms_b = 20 * math.log10(float(np.sqrt(np.mean(mono[i - 2400:i] ** 2))) + 1e-12)
        rms_a = 20 * math.log10(float(np.sqrt(np.mean(mono[i:i + 2400] ** 2))) + 1e-12)
        C = chroma_blocks(mono, 48000)
        cb = max(1, int(cut / (2048 / 48000 * 23)))  # approx block index helper (unused precise)
        # 1s-ish blocks: ~0.981s per block
        def blkidx(t): return int(round(t / 0.981))
        c_before = norm(C[max(0, blkidx(cut) - 10):blkidx(cut)].mean(axis=0))
        c_after = norm(C[blkidx(cut):blkidx(cut) + 10].mean(axis=0))
        seam_chroma = float(np.dot(c_before, c_after))
        # 续写段与 A1 的相似（同 seed、不同切点）
        a1_meta = json.loads((P25 / "logs" / "A1.meta.json").read_text()) if name != "A1" else meta
        # theme returns
        theme = norm(C[:8].mean(axis=0))
        scores = []
        for t in range(8, len(C) - 8, 2):
            w = norm(C[t:t + 8].mean(axis=0))
            scores.append((t, round(float(np.dot(theme, w)), 3)))
        top = []
        for t, v in sorted(scores, key=lambda x: -x[1]):
            if all(abs(t - q[0]) >= 10 for q in top):
                top.append((t, v))
            if len(top) >= 4:
                break
        top.sort()
        # intra repetition
        sims = C @ C.T
        rep = float(np.mean([np.max(sims[k, :k - 2]) for k in range(3, len(C))]))
        qual = Q.analyze(Path(meta["wav"]))
        out[name] = {
            "cut_sec": cut, "retained_sec": frame / 25, "retained_samples": n,
            "prefix_pcm_identical": same_pcm, "prefix_max_diff": maxdiff,
            "prefix_tokens_reused": bool(tok_same), "total_tokens": len(tokens),
            "duration_sec": meta["audio_seconds"], "wall_seconds": meta["wall_seconds"],
            "seam_rms_before_db": round(rms_b, 1), "seam_rms_after_db": round(rms_a, 1),
            "seam_rms_step_db": round(rms_a - rms_b, 1),
            "seam_max_diff_near": round(near, 4), "p999_diff": round(p999, 4),
            "seam_click_suspected": bool(near > p999 * 1.5),
            "seam_chroma_continuity_10s": round(seam_chroma, 3),
            "theme_returns_top": top, "intra_repetition": round(rep, 3),
            "quality_flags": qual["flags"], "tail_resurgence": qual["tail_resurgence"],
            "tail_resurgence_db": qual["tail_resurgence_db"], "tail_resurgence_at": qual["tail_resurgence_at_sec"],
        }
        print(name, json.dumps(out[name], ensure_ascii=False))
    (P25 / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # 注入 seams.html 辅助指标文字
    page = (P25 / "seams.html").read_text(encoding="utf-8")
    data = {}
    for name, m in out.items():
        txt = (f"保留前 {m['retained_sec']:.2f} s（PCM 逐采样一致：{m['prefix_pcm_identical']}，tokens 复用：{m['prefix_tokens_reused']}）；"
               f"接缝 RMS 阶跃 {m['seam_rms_step_db']:+.1f} dB；接缝处最大相邻采样差 {m['seam_max_diff_near']:.4f}（全曲 99.9 分位 {m['p999_diff']:.4f}，"
               f"爆音线索：{'有' if m['seam_click_suspected'] else '无'}）；前后 10 s chroma 连续性 {m['seam_chroma_continuity_10s']:.3f}；"
               f"曲内重复度 {m['intra_repetition']:.3f}；尾部风险：{'；'.join(m['quality_flags']) or '无'}")
        data[name] = {"text": txt, "cut": m["cut_sec"]}
    import re
    page = re.sub(r"var SEAM_METRICS = /\*SEAM_DATA\*/.*?;\n", "var SEAM_METRICS = " + json.dumps(data, ensure_ascii=False) + ";\n", page, count=1, flags=re.S)
    (P25 / "seams.html").write_text(page, encoding="utf-8")
    print("wrote p2.5/metrics.json and injected SEAM_METRICS into p2.5/seams.html")


if __name__ == "__main__":
    main()
