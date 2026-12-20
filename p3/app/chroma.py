"""P3.6 · Welch-based chroma/pitch-class analysis (fixed implementation; see p3/scripts/chroma_welch.py for unit tests)."""
import math
import numpy as np
from scipy.signal import welch

NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
FMIN, FMAX = 60.0, 1600.0


def chroma_from_mono(mono, sr=48000, nperseg=24000, nfft=96000):
    f, Pxx = welch(mono, fs=sr, nperseg=nperseg, noverlap=nperseg // 2, nfft=nfft, detrend=False, scaling="density")
    mask = (f >= FMIN) & (f <= FMAX)
    f = f[mask]; P = Pxx[mask]
    pc = np.round(69 + 12 * np.log2(f / 440.0)).astype(int) % 12
    c = np.array([P[pc == k].sum() for k in range(12)], dtype=float)
    return c / (c.sum() + 1e-30)


def chroma_window_wav(wav_path, t0, t1):
    import soundfile as sf
    x, sr = sf.read(str(wav_path), always_2d=True)
    mono = x.mean(axis=1)
    if sr != 48000:
        from scipy.signal import resample_poly
        g = math.gcd(sr, 48000); mono = resample_poly(mono, 48000 // g, sr // g); sr = 48000
    return chroma_from_mono(mono[int(t0 * sr): int(t1 * sr)], sr)
