"""P4.1 · 音频静音信息（leading/trailing silence，缓存）+ track_gap 计算辅助。"""
import math
from pathlib import Path
from functools import lru_cache

ROOT = Path(__file__).resolve().parent.parent.parent


@lru_cache(maxsize=512)
def _silence_cached(path_str: str, mtime: float):
    try:
        import numpy as np
        import soundfile as sf
        x, sr = sf.read(path_str, always_2d=True)
        m = np.abs(x).mean(axis=1)
        thr = 10 ** (-50 / 20.0)  # -50 dBFS
        idx = np.where(m > thr)[0]
        if len(idx) == 0:
            return {"leading_silence_sec": 0.0, "trailing_silence_sec": round(len(m) / sr, 2), "known": True}
        lead = float(idx[0]) / sr
        trail = float(len(m) - 1 - idx[-1]) / sr
        # 忽略极短的阈值抖动；超过 12s 视为异常未知
        if trail > 12 or lead > 12:
            return {"leading_silence_sec": round(min(lead, 12.0), 2), "trailing_silence_sec": round(min(trail, 12.0), 2), "known": True}
        return {"leading_silence_sec": round(lead, 2), "trailing_silence_sec": round(trail, 2), "known": True}
    except Exception:
        return {"leading_silence_sec": None, "trailing_silence_sec": None, "known": False}


def silence_info_for_path(fp):
    p = Path(fp)
    if not p.is_absolute():
        p = ROOT / fp
    if not p.exists():
        return {"leading_silence_sec": None, "trailing_silence_sec": None, "known": False}
    try:
        st = p.stat()
        return _silence_cached(str(p), st.st_mtime)
    except Exception:
        return {"leading_silence_sec": None, "trailing_silence_sec": None, "known": False}


def compute_gap_sec(prev_trailing, next_leading, target=2.5, default_trailing=0.3, default_leading=0.1):
    """额外等待时间 = max(0, target - prev尾静音 - next头静音)；未知用合理默认。"""
    pt = default_trailing if prev_trailing is None else float(prev_trailing)
    nl = default_leading if next_leading is None else float(next_leading)
    return round(max(0.0, float(target) - pt - nl), 2)
