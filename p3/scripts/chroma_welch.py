#!/usr/bin/env python3
"""P3.6 · 独立复算的 chroma 分析（Welch PSD 方法）+ 音级单元测试。
方法（与 GPT 给的口径一致）：48 kHz mono → Welch(nperseg=24000, nfft=96000) → 60–1600 Hz →
每个 FFT bin 按最近十二平均律音级归类功率（MIDI = round(69 + 12*log2(f/440))，pc = MIDI % 12，0=C）→ 归一化为比例。"""
import json, math, sys
from pathlib import Path
import numpy as np
from scipy.signal import welch

NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
FMIN, FMAX = 60.0, 1600.0


def chroma_from_mono(mono, sr=48000, nperseg=24000, nfft=96000):
    f, Pxx = welch(mono, fs=sr, nperseg=nperseg, noverlap=nperseg // 2, nfft=nfft, detrend=False, scaling="density")
    mask = (f >= FMIN) & (f <= FMAX)
    f = f[mask]; P = Pxx[mask]
    midi = np.round(69 + 12 * np.log2(f / 440.0)).astype(int)
    pc = midi % 12
    c = np.zeros(12)
    for k in range(12):
        c[k] = P[pc == k].sum()
    c = c / (c.sum() + 1e-30)
    return {NAMES[i]: round(float(c[i]), 4) for i in range(12)}, c


def chroma_window(wav_path, t0, t1):
    import soundfile as sf
    x, sr = sf.read(str(wav_path), always_2d=True)
    mono = x.mean(axis=1)
    if sr != 48000:
        from scipy.signal import resample_poly
        g = math.gcd(sr, 48000); mono = resample_poly(mono, 48000 // g, sr // g); sr = 48000
    seg = mono[int(t0 * sr): int(t1 * sr)]
    return chroma_from_mono(seg, sr)


def unit_tests():
    sr = 48000; dur = 4.0; t = np.arange(int(sr * dur)) / sr
    res = {}
    # 1) pure tones: expected pitch class dominant (>99.5%)
    for name, freq in [("A4", 440.0), ("D4", 293.6648), ("E4", 329.6276), ("F#4", 369.9944), ("C#4", 277.1826), ("C4", 261.6256)]:
        c, v = chroma_from_mono(np.sin(2 * math.pi * freq * t), sr)
        top = max(c, key=c.get)
        res[f"pure_{name}"] = {"expected": name[0] if len(name) == 2 else name, "top": top, "fraction": c[top], "pass": top == name.rstrip("4") and c[top] > 0.99}
    # 2) major triad D4 + F#4 + A4 (equal amplitude) → D/F#/A each ~1/3
    tri = np.sin(2 * math.pi * 293.6648 * t) + np.sin(2 * math.pi * 369.9944 * t) + np.sin(2 * math.pi * 440.0 * t)
    c, v = chroma_from_mono(tri, sr)
    res["triad_D_major"] = {"chroma": c, "pass": all(c[k] > 0.32 for k in ("D", "F#", "A")) and sum(c.values()) > 0.99, "sum": round(sum(c.values()), 3)}
    # 3) normalization: sum of fractions == 1
    res["normalization"] = {"sum": round(float(sum(chroma_from_mono(np.random.RandomState(0).randn(sr * 2), sr)[1])), 6), "pass": abs(float(chroma_from_mono(np.random.RandomState(0).randn(sr * 2), sr)[1].sum()) - 1) < 1e-6}
    # 4) close note resolution: D4 (293.66) vs Eb4 (311.13) separated
    cD, _ = chroma_from_mono(np.sin(2 * math.pi * 293.6648 * t), sr)
    cEb, _ = chroma_from_mono(np.sin(2 * math.pi * 311.127 * t), sr)
    res["semitone_resolution"] = {"D_dominant_D": cD["D"] > 0.99, "Eb_dominant_Eb": cEb["Eb"] > 0.99, "pass": cD["D"] > 0.99 and cEb["Eb"] > 0.99}
    return res


def main():
    out = {}
    tests = unit_tests()
    out["unit_tests"] = tests
    print("== unit tests =="); [print(" ", k, v) for k, v in tests.items()]
    allpass = all(v.get("pass") for v in tests.values())
    print("ALL UNIT TESTS PASS:", allpass)
    wav = sys.argv[1] if len(sys.argv) > 1 else "p1.5/audio/G2b-31220.wav"
    cut = 46.16
    for label, (a, b) in [("before_2s", (cut - 2, cut)), ("after_2s", (cut, cut + 2))]:
        c, v = chroma_window(wav, a, b)
        out[label] = {"window": [round(a, 2), round(b, 2)], "chroma": c, "top3": sorted(c.items(), key=lambda kv: -kv[1])[:4]}
        print(f"== {label} [{a:.2f},{b:.2f}] ==", {k: f"{v*100:.1f}%" for k, v in sorted(c.items(), key=lambda kv: -kv[1])[:6]})
    out["wav"] = wav
    Path("p3/data/p36_chroma_recheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote p3/data/p36_chroma_recheck.json")

if __name__ == "__main__":
    main()
