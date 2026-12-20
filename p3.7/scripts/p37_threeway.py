#!/usr/bin/env python3
"""P3.7/P4 · S46 / W1 / W2 三向对照（token、PCM、音乐维度、结构、能量）。"""
import json, sys, math
from pathlib import Path
import numpy as np, soundfile as sf
from scipy.signal import welch, find_peaks
sys.path.insert(0, str(Path(__file__).resolve().parent))
import p37_common as C

SR = 48000; CUT = C.CUT
NAMES = ["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"]
tracks = {
  "S46": {"wav": C.S46_WAV, "tokens": C.load_s46()["state"]["music_tokens"], "tags": "原 LM 条件（对照）"},
  "W1": {"wav": C.P37/"audio/p37_W1.wav", "tokens": json.loads((C.P37/"data/tokens_W1.json").read_text())["full_music_tokens"], "tags": "轻盈跳跃明亮木管主导"},
  "W2": {"wav": C.P37/"audio/p37_W2.wav", "tokens": json.loads((C.P37/"data/tokens_W2.json").read_text())["full_music_tokens"], "tags": "温暖沉静内省 中低音区 弦乐+克制钢琴 长乐句稀疏"},
}
def corr(a,b):
    a=np.asarray(a,float); b=np.asarray(b,float)
    if a.std()==0 or b.std()==0: return float('nan')
    return float(np.corrcoef(a,b)[0,1])
def chroma_welch(m, nperseg=48000):
    n=min(nperseg,len(m)); f,P=welch(m,fs=SR,nperseg=n,noverlap=n//2,nfft=96000,detrend=False,scaling='density')
    mk=(f>=60)&(f<=1600); f=f[mk]; P=P[mk]; pc=np.round(69+12*np.log2(f/440)).astype(int)%12
    c=np.array([P[pc==k].sum() for k in range(12)],float); return c/(c.sum()+1e-30)
def chroma_frames(m,a,b,step=2.0):
    t=a; out=[]
    while t+step<=min(b,len(m)/SR)+1e-6:
        out.append(chroma_welch(m[int(t*SR):int((t+step)*SR)])); t+=step
    return out
def onset_flux(m):
    nfft,hop=2048,512; win=np.hanning(nfft); n=1+(len(m)-nfft)//hop
    idx=np.arange(nfft)[None,:]+hop*np.arange(n)[:,None]
    S=np.abs(np.fft.rfft(m[idx]*win,axis=1)); f=np.fft.rfftfreq(nfft,1/SR); band=(f>=80)&(f<=6000)
    return np.maximum(0,np.diff(np.log1p(10*S[:,band]),axis=0)).sum(axis=1)
def onset_rate(m):
    fl=onset_flux(m); fps=SR/512; thr=np.median(fl)+0.8*fl.std()
    pk,_=find_peaks(fl,height=thr,distance=int(fps*0.09)); return round(len(pk)/(len(m)/SR),2)
def band(m,lo,hi):
    f,P=welch(m,fs=SR,nperseg=16384,nfft=32768); tot=P[(f>=40)&(f<=10000)].sum()+1e-30
    return round(float(P[(f>=lo)&(f<hi)].sum()/tot),3)
def centroid(m):
    f,P=welch(m,fs=SR,nperseg=16384,nfft=32768); mk=(f>=40)&(f<=10000)
    return round(float((f[mk]*P[mk]).sum()/(P[mk].sum()+1e-30)),0)
def rmsdb(m,a,b):
    seg=m[int(a*SR):int(b*SR)]
    return round(float(20*np.log10(np.sqrt(np.mean(seg**2))+1e-12)),1) if len(seg) else None
def est_bpm(m):
    fl=onset_flux(m); x=fl-fl.mean(); F=np.fft.rfft(x,n=len(x)*2); ac=np.fft.irfft(F*np.conj(F))[:len(x)]
    fps=SR/512; best,bv=0,-1e9
    for bpm in np.arange(50,200,0.5):
        i=int(round(60/bpm*fps))
        if i<len(ac) and ac[i]>bv: bv,ac_i=ac[i],bpm; best=bpm
    return float(best)

monos={}
for k,v in tracks.items():
    x,sr=sf.read(str(v["wav"]),always_2d=True); monos[k]=x.mean(axis=1)

out={"tracks":{},"pairwise":{},"sections":{}}
for k,v in tracks.items():
    m=monos[k]; n=len(v["tokens"])
    out["tracks"][k]={"tags":v["tags"],"wav":str(v["wav"]),"duration_sec":round(len(m)/SR,2),"music_tokens":n,
        "post_cut_tokens":n-C.FRAME}
for a,b in [("S46","W1"),("S46","W2"),("W1","W2")]:
    ta,tb=tracks[a]["tokens"],tracks[b]["tokens"]; n=min(len(ta),len(tb))-C.FRAME
    pa,pb=ta[C.FRAME:C.FRAME+n],tb[C.FRAME:C.FRAME+n]
    agree=sum(1 for i in range(n) if pa[i]==pb[i]); fd=next((i for i in range(n) if pa[i]!=pb[i]),n)
    ma,mb=monos[a],monos[b]; L=min(len(ma),len(mb))
    pw={"post_cut_token_agreement":round(agree/n,4),"first_diff_frame":C.FRAME+fd,"first_diff_sec":round((C.FRAME+fd)/25,2)}
    for x0,y0 in [(46.16,56.4),(56.4,110),(110,180)]:
        i0=int(x0*SR); i1=min(int(y0*SR),L)
        pw[f"pcm_corr_{x0}_{y0}"]=round(corr(ma[i0:i1],mb[i0:i1]),4)
    out["pairwise"][f"{a}_vs_{b}"]=pw
for seg in [(0,46.16),(56.4,110),(110,180)]:
    a,b=seg; row={}
    for k in tracks:
        m=monos[k]; s=m[int(a*SR):int(b*SR)]
        row[k]={"onset_rate_per_s":onset_rate(s),"centroid_hz":centroid(s),"low_60_250_ratio":band(s,60,250),
                "hf_2k_8k_ratio":band(s,2000,8000),"rms_db":rmsdb(m,a,b),"bpm_est":est_bpm(s),
                "chroma_top4":[NAMES[i] for i in np.argsort(-chroma_welch(s))[:4]]}
    out["sections"][f"{a}-{b}"]=row
# structure: 18s-block RMS (energy curve) + chroma sequence similarity vs S46
blocks=[]
for t in range(0,176,18):
    blk={k: rmsdb(monos[k],t,min(t+18,len(monos[k])/SR)) for k in tracks}; blocks.append({"start":t,**blk})
out["energy_blocks_18s"]=blocks
# chroma trajectory novelty between consecutive 18s blocks for each
def chroma_block(m,t0,t1):
    s=m[int(t0*SR):int(t1*SR)]; return chroma_welch(s)
nov={}
for k in tracks:
    m=monos[k]; vals=[]
    for t in range(0,162,18):
        c1,c2=chroma_block(m,t,t+18),chroma_block(m,t+18,t+36)
        vals.append(round(float(np.dot(c1,c2)/(np.linalg.norm(c1)*np.linalg.norm(c2)+1e-30)),3))
    nov[k]={"chroma_adjacent_block_cos":vals,"mean":round(float(np.mean(vals)),3)}
out["structure_chroma_novelty"]=nov
(C.P37/"data/w2_compare3.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps({"pairwise":out["pairwise"],"sections":out["sections"]},ensure_ascii=False,indent=1))
print("novelty:", json.dumps(nov))
print("blocks:", json.dumps(blocks))
