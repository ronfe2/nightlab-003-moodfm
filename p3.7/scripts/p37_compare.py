#!/usr/bin/env python3
"""P3.7 · 对照指标：tokens / latent / PCM / 淡化 / 音乐维度（chroma、onset、音色代理、能量、结构、估计 BPM）。"""
import json, math, sys
from pathlib import Path
import numpy as np, soundfile as sf
from scipy.signal import welch, find_peaks
sys.path.insert(0, str(Path(__file__).resolve().parent))
import p37_common as C

NAMES = ["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"]
CUT = C.CUT; SR = 48000

def corr(a, b):
    a = np.asarray(a, dtype=np.float64); b = np.asarray(b, dtype=np.float64)
    if a.std() == 0 or b.std() == 0: return float("nan")
    return float(np.corrcoef(a, b)[0, 1])

def chroma_welch(m, sr=SR, nperseg=48000, nfft=96000):
    n = min(nperseg, len(m))
    f, P = welch(m, fs=sr, nperseg=n, noverlap=n//2, nfft=nfft, detrend=False, scaling="density")
    mk = (f >= 60) & (f <= 1600); f=f[mk]; P=P[mk]
    pc = np.round(69 + 12*np.log2(f/440)).astype(int) % 12
    c = np.array([P[pc==k].sum() for k in range(12)], dtype=float)
    return c/(c.sum()+1e-30)

def chroma_frames(m, sr=SR, t0=0.0, t1=None, step=1.0):
    t1 = min(t1 or len(m)/sr, len(m)/sr)
    out = []
    t = t0
    while t + step <= t1 + 1e-6:
        out.append(chroma_welch(m[int(t*sr):int((t+step)*sr)], sr))
        t += step
    return np.array(out) if out else np.zeros((0,12))

def onset_flux(m, sr=SR, nfft=2048, hop=512):
    win = np.hanning(nfft); n = 1 + (len(m)-nfft)//hop
    idx = np.arange(nfft)[None,:] + hop*np.arange(n)[:,None]
    S = np.abs(np.fft.rfft(m[idx]*win, axis=1)); f = np.fft.rfftfreq(nfft, 1/sr)
    band = (f >= 80) & (f <= 6000)
    flux = np.maximum(0, np.diff(np.log1p(10*S[:,band]), axis=0)).sum(axis=1)
    return flux, sr/hop

def onset_rate(m, sr=SR):
    flux, fps = onset_flux(m, sr)
    # normalise by local median
    k = int(fps*0.25); ker = np.ones(max(3,k))/max(3,k)
    sm = np.convolve(flux, ker, mode='same')
    thr = np.median(flux) + 0.8*flux.std()
    pk, _ = find_peaks(flux, height=thr, distance=int(fps*0.09))
    return len(pk)/(len(m)/sr), float(flux.mean())

def band_ratio(m, sr=SR, lo=60, hi=250):
    f, P = welch(m, fs=sr, nperseg=16384, nfft=32768)
    tot = P[(f>=40)&(f<=10000)].sum()+1e-30
    return float(P[(f>=lo)&(f<hi)].sum()/tot)

def hf_ratio(m, sr=SR):
    f, P = welch(m, fs=sr, nperseg=16384, nfft=32768)
    tot = P[(f>=40)&(f<=10000)].sum()+1e-30
    return float(P[(f>=2000)&(f<=8000)].sum()/tot)

def centroid(m, sr=SR):
    f, P = welch(m, fs=sr, nperseg=16384, nfft=32768)
    mk = (f>=40)&(f<=10000)
    return float((f[mk]*P[mk]).sum()/(P[mk].sum()+1e-30))

def estimate_bpm(m, sr=SR, lo=50, hi=200):
    flux, fps = onset_flux(m, sr)
    x = flux - flux.mean(); F = np.fft.rfft(x, n=len(x)*2); ac = np.fft.irfft(F*np.conj(F))[:len(x)]
    lags = np.arange(len(ac))/fps
    best, bestv = None, -1e9
    for bpm in np.arange(lo, hi, 0.5):
        lag = 60.0/bpm
        i = int(round(lag*fps))
        if i < len(ac) and ac[i] > bestv: bestv, best = ac[i], bpm
    return float(best)

def rms_db(m, a, b, sr=SR):
    seg = m[int(a*sr):int(b*sr)]
    return float(20*np.log10(np.sqrt(np.mean(seg**2))+1e-12)) if len(seg) else float('nan')

def main():
    variant = sys.argv[1] if len(sys.argv) > 1 else "W1"
    tk = json.loads((C.P37 / "data" / f"tokens_{variant}.json").read_text())
    meta = json.loads((C.P37 / "logs" / f"{variant}.meta.json").read_text())
    s46 = C.load_s46()
    s46_mt = s46["state"]["music_tokens"]; s46_ids = s46["state"]["ids"]
    new_mt = tk["full_music_tokens"]; new_ids = tk["full_ids"]
    # --- token comparison ---
    pre_ok = new_mt[:C.FRAME] == s46_mt[:C.FRAME]
    pre_ids_ok = new_ids[:C.FRAME] == s46_ids[:C.FRAME]
    post_a = new_mt[C.FRAME:]; post_b = s46_mt[C.FRAME:]
    n = min(len(post_a), len(post_b))
    agree = sum(1 for i in range(n) if post_a[i] == post_b[i])
    first_diff = next((i for i in range(n) if post_a[i] != post_b[i]), n)
    # token distribution similarity (unigram normalized entropy / histogram cosine) post-cut
    from collections import Counter
    ca, cb = Counter(post_a[:n]), Counter(post_b[:n])
    keys = set(ca)|set(cb)
    va = np.array([ca.get(k,0) for k in keys], float); vb = np.array([cb.get(k,0) for k in keys], float)
    hist_cos = float(va@vb/(np.linalg.norm(va)*np.linalg.norm(vb)))
    def entropy(c):
        tot = sum(c.values()); return float(-sum(v/tot*math.log2(v/tot) for v in c.values() if v))
    tokens_stats = dict(prefix_mt_preserved=pre_ok, prefix_ids_preserved=pre_ids_ok,
                        prefix_frames=C.FRAME, new_total_mt=len(new_mt), s46_total_mt=len(s46_mt),
                        first_diff_offset_after_cut=first_diff, first_diff_frame=C.FRAME+first_diff,
                        first_diff_sec=round((C.FRAME+first_diff)/25.0,3), first_diff_pair=[post_a[first_diff], post_b[first_diff]],
                        shared_prefix_after_cut_tokens=(first_diff), post_cut_same_tokens=agree, post_cut_compared=n,
                        post_cut_agreement_rate=round(agree/n,4) if n else None,
                        token_hist_cosine=round(hist_cos,4), new_entropy_bits=round(entropy(Counter(post_a)),3), s46_entropy_bits=round(entropy(Counter(post_b)),3),
                        new_distinct=len(set(post_a)), s46_distinct=len(set(post_b)))
    # --- latent ---
    sd = C.ROOT / meta["session_dir"]
    z = np.load(sd / "state.npz", allow_pickle=False)
    lnew = z["latent"]; z46 = np.load(C.S46_DIR / "state.npz", allow_pickle=False)
    meta46 = json.loads(z46["metadata"].item())
    # S46 latent is in stored checkpoint? check keys
    lat_stats = dict(new_latent_shape=list(lnew.shape))
    try:
        lat46 = z46["latent"]
        m = min(len(lnew), len(lat46))
        d = np.abs(lnew[:m] - lat46[:m])
        lat_stats.update(s46_shape=list(lat46.shape), prefix_maxdiff=float(d[:C.FRAME].max()),
                         post_meanabs=float(d[C.FRAME:].mean()), post_max=float(d[C.FRAME:].max()))
    except Exception as e:
        lat_stats["s46_latent_note"] = str(e)
    # --- PCM f32 ---
    p_new = np.memmap(sd / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
    p_46 = np.memmap(C.S46_DIR / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
    p_g2b = np.memmap(C.ROOT / "p1.5/library/versions" / C.G2B_ID / "audio.f32", dtype="<f4", mode="r").reshape(-1, 2)
    cut_s = C.FRAME * C.SAMPLES_PER_FRAME
    m = min(len(p_new), len(p_46))
    pcm_stats = dict(new_samples=int(len(p_new)), s46_samples=int(len(p_46)),
                     prefix_samples=cut_s, prefix_max_abs_diff_vs_s46=float(np.abs(np.asarray(p_new[:cut_s])-np.asarray(p_46[:cut_s])).max()),
                     prefix_max_abs_diff_vs_g2b=float(np.abs(np.asarray(p_new[:cut_s])-np.asarray(p_g2b[:cut_s])).max()))
    for a,b in [(46.16,48),(48,49.4),(49.4,52),(52,55),(55,65),(65,110),(110,180)]:
        i0=int(a*SR); i1=min(int(b*SR), m)
        xa = np.asarray(p_new[i0:i1]).mean(axis=1); xb = np.asarray(p_46[i0:i1]).mean(axis=1)
        i1g = min(int(b*SR), len(p_g2b))
        xg = np.asarray(p_g2b[i0:i1g]).mean(axis=1); xag = np.asarray(p_new[i0:i1g]).mean(axis=1)
        pcm_stats[f"win_{a}_{b}"] = dict(corr_vs_s46=corr(xa, xb), max_abs_diff_vs_s46=float(np.abs(np.asarray(p_new[i0:i1])-np.asarray(p_46[i0:i1])).max()),
                                         corr_vs_g2b=corr(xag, xg))
    # --- WAV level analysis ---
    xn, sr = sf.read(str(C.ROOT / meta["wav"]), always_2d=True); mn = xn.mean(axis=1)
    x46, _ = sf.read(str(C.S46_WAV), always_2d=True); m46 = x46.mean(axis=1)
    xg, _ = sf.read(str(C.ROOT / "p1.5/audio/G2b-31220.wav"), always_2d=True); mg = xg.mean(axis=1)
    segs = [(0, 46.16), (46.16, 56.4), (56.4, 110), (110, 180)]
    def region_stats(x):
        if len(x) < 4096: return {}
        return dict(chroma=[NAMES[i] for i in np.argsort(-chroma_welch(x))[:4]],
                    chroma_vec={NAMES[i]: round(float(v),3) for i,v in enumerate(chroma_welch(x)) if v>0.03},
                    onset_rate=round(onset_rate(x)[0],2), rms_db=round(rms_db(x,0,len(x)/SR),2),
                    low_ratio=round(band_ratio(x),3), hf_ratio=round(hf_ratio(x),3), centroid_hz=round(centroid(x),0),
                    bpm_est=round(estimate_bpm(x),1))
    music = {}
    for a,b in segs:
        bn = min(b, len(mn)/SR); b4 = min(b, len(m46)/SR)
        an = region_stats(mn[int(a*SR):int(bn*SR)]); a4 = region_stats(m46[int(a*SR):int(b4*SR)])
        # chroma per-second cosine
        ca = chroma_frames(mn, SR, a, b); cb = chroma_frames(m46, SR, a, b)
        dots = [float(np.dot(x,y)/(np.linalg.norm(x)*np.linalg.norm(y)+1e-30)) for x,y in zip(ca, cb)]
        # onset flux corr
        fa, _ = onset_flux(mn[int(a*SR):int(b*SR)]); fb, _ = onset_flux(m46[int(a*SR):int(b*SR)])
        L = min(len(fa), len(fb))
        music[f"{a}-{b}"] = dict(new=an, s46=a4,
            chroma_cos_mean=round(float(np.mean(dots)), 4) if dots else None,
            chroma_cos_min=round(float(np.min(dots)), 4) if dots else None,
            onset_flux_corr=round(corr(fa[:L], fb[:L]), 4),
            rms_env_corr=round(corr([rms_db(mn, t, t+1) for t in range(int(a), int(min(b, len(mn)/SR))-1)], [rms_db(m46, t, t+1) for t in range(int(a), int(min(b, len(m46)/SR))-1)]), 4))
    timing = {}
    evp = C.P37 / "logs" / f"{variant}.events.jsonl"
    if evp.exists():
        ev = [json.loads(l) for l in evp.open()]
        dits = [e for e in ev if e.get("event") == "dit"]; decs = [e for e in ev if e.get("event") == "decoder"]
        conds = [e for e in ev if e.get("event") == "dit_condition"]
        st = [e for e in ev if e.get("event") == "status" and e.get("status") == "complete"]
        timing = dict(dit_windows=len(dits), dit_seconds_sum=round(sum(e["seconds"] for e in dits),2),
                      decoder_windows=len(decs), decoder_seconds_sum=round(sum(e["seconds"] for e in decs),2),
                      dit_condition_seconds=[round(e.get("seconds",0),2) for e in conds],
                      first_dit_elapsed=round(dits[0]["elapsed"],2) if dits else None,
                      total_elapsed=round(st[-1]["elapsed"],2) if st else None,
                      mlx_peak_mib=max(((e.get("mlx_memory_mib") or {}).get("peak") or 0) for e in dits) if dits else None)
    out = dict(variant=variant, tokens=tokens_stats, latent=lat_stats, pcm=pcm_stats, music=music,
               timing=dict(session_wall=meta["wall_seconds"], **timing),
               audio_seconds=meta["audio_seconds"], wav=meta["wav"])
    (C.P37 / "data" / f"compare_{variant}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("tokens","latent","pcm","timing")}, ensure_ascii=False, indent=1))
    for k,v in music.items():
        print(f"\n[{k}] chroma_cos_mean={v['chroma_cos_mean']} onset_corr={v['onset_flux_corr']} rms_corr={v['rms_env_corr']}")
        for side in ('new','s46'):
            z = v[side]; print(f"  {side}: chroma={z['chroma']} onset_rate={z['onset_rate']}/s rms={z['rms_db']}dB low={z['low_ratio']} hf={z['hf_ratio']} centroid={z['centroid_hz']}Hz bpm={z['bpm_est']}")
    print("\nwrote", C.P37 / "data" / f"compare_{variant}.json")

if __name__ == "__main__":
    main()
