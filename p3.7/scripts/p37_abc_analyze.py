#!/usr/bin/env python3
"""P3.7 §4 · ABC 结构对比：P2 Route C outline.abc vs P3.5《暮光信笺》Qwen4 ABC（只读已有文件）。"""
import json, re, sys, collections
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent.parent
P37 = ROOT / "p3.7"

NOTE_RE = re.compile(r'([A-Ga-gzZ])([,]*)(\'*)(\d*)(/*)')
PITCH_BASE = {'C':60,'D':62,'E':64,'F':65,'G':67,'A':69,'B':71}

def parse_abc(text):
    lines = text.splitlines()
    hdr = {}
    body_lines = []
    for ln in lines:
        s = ln.strip()
        if not s: continue
        if s.startswith('%'): continue
        m = re.match(r'^([A-Za-z]):\s*(.*)$', s)
        if m and m.group(1) in ('X','T','M','L','Q','K'):
            hdr[m.group(1)] = m.group(2).strip(); continue
        body_lines.append(s)
    body = ' '.join(body_lines)
    body = re.sub(r'"[^"]*"', ' ', body)          # chord symbols
    body = body.replace('|:', '|').replace(':|', '|').replace('||', '|').replace('|]', '|')
    raw_bars = [b.strip() for b in body.split('|') if b.strip()]
    bars, events_all = [], []
    for b in raw_bars:
        evs = []
        for m in NOTE_RE.finditer(b):
            letter, comma, apos, digits, slash = m.groups()
            units = int(digits) if digits else 1
            if '/' in slash: units = 1.0 / (2 ** len(slash))
            if letter in 'zZ':
                evs.append(dict(kind='rest', units=units))
            else:
                midi = PITCH_BASE[letter.upper()] + (12 if letter.islower() else 0) - 12 * len(comma) + 12 * len(apos)
                evs.append(dict(kind='note', letter=letter, midi=midi, units=units))
        bars.append(evs); events_all.extend(evs)
    return hdr, bars

def analyze(name, text, audio_sec, requested_sec, extra):
    hdr, bars = parse_abc(text)
    events_all = [e for b in bars for e in b]
    L = int(hdr.get('L', '1/8').split('/')[1]); M = hdr.get('M', '4/4'); num, den = map(int, M.split('/'))
    q = hdr.get('Q', '1/4=80'); bpm = float(re.search(r'=\s*([\d.]+)', q).group(1))
    bar_units = L * num * 4 // den  # units per bar (in L units)
    # rhythm signature per bar
    def sig(b): return tuple(round(e['units'], 2) for e in b)
    def body_sig(b): return tuple((e['kind'], e.get('midi', 0), round(e['units'], 2)) for e in b)
    rhythms = [sig(b) for b in bars]; bodies = [body_sig(b) for b in bars]
    dur_hist = collections.Counter()
    for e in events_all:
        dur_hist[(e['kind'], e['units'])] += 1
    midis = [e['midi'] for e in events_all if e['kind'] == 'note']
    # repeated bars (same body as an earlier bar)
    seen = set(); repeated = 0
    for b in bodies:
        if b in seen: repeated += 1
        seen.add(b)
    # distinct bars/phrases
    unique_bodies = len(set(bodies)); unique_rhythms = len(set(rhythms))
    # repeated 2-bar / 4-bar cells
    def repeated_ngrams(n):
        grams = [tuple(bodies[i:i+n]) for i in range(0, len(bodies) - n + 1, n)]
        c = collections.Counter(grams)
        return dict(cells=len(grams), distinct=len(c), repeated_cells=sum(v - 1 for v in c.values() if v > 1),
                    max_repeat=max(c.values()) if c else 0)
    # melodic intervals (consecutive notes within bar, ignoring rests)
    intervals = []
    for b in bars:
        ns = [e['midi'] for e in b if e['kind'] == 'note']
        intervals += [ns[i+1] - ns[i] for i in range(len(ns) - 1)]
    stepwise = sum(1 for d in intervals if abs(d) <= 2); leaps = sum(1 for d in intervals if abs(d) > 2)
    # distinct pitch classes and range
    pcs = sorted(set(m % 12 for m in midis))
    # coverage
    total_units = sum(sum(e['units'] for e in b) for b in bars)
    beats = total_units * 4 / L
    coverage_sec = beats * 60 / bpm
    # per-section (split by section headers found in original text)
    sections = []
    cur = None
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith('%') and ('Section' in s or re.match(r'% \[', s) or '[' in s):
            cur = s.lstrip('% ').strip(); sections.append(dict(header=cur, bars=0))
        elif cur is not None and s and not s.startswith('%') and not re.match(r'^[A-Za-z]:', s):
            sections[-1]['bars'] += len([x for x in s.replace('|:', '|').replace(':|', '|').split('|') if x.strip()])
    out = dict(name=name, header=dict(M=M, L=L, Q=q, K=hdr.get('K'), bpm=bpm, bar_units=bar_units),
               total_bars=len(bars), sections=[dict(h=s['header'], bars=s['bars']) for s in sections],
               distinct_bars=unique_bodies, repeated_bars=repeated,
               repeated_bar_ratio=round(repeated / len(bars), 3),
               distinct_rhythm_patterns=unique_rhythms, total_notes=len(midis), total_rests=len([e for e in events_all if e['kind']=='rest']),
               rest_ratio=round(len([e for e in events_all if e['kind']=='rest']) / len(events_all), 3),
               note_duration_hist={f"{k[0]}:{k[1]}": v for k, v in sorted(dur_hist.items(), key=lambda kv: str(kv[0]))},
               distinct_pitch_classes=len(pcs), distinct_pitches=len(set(midis)),
               range_midi=[min(midis), max(midis)] if midis else None,
               range_semitones=(max(midis) - min(midis)) if midis else None,
               distinct_pitches_list=sorted(set(midis)),
               intervals=dict(stepwise=stepwise, leaps=leaps),
               repeated_2bar=repeated_ngrams(2), repeated_4bar=repeated_ngrams(4),
               score_coverage_seconds=round(coverage_sec, 2), audio_seconds=audio_sec,
               requested_seconds=requested_sec,
               coverage_vs_requested=round(coverage_sec / requested_sec, 3) if requested_sec else None,
               audio_vs_requested=round(audio_sec / requested_sec, 3) if requested_sec else None,
               **extra)
    return out

def main():
    p2 = (ROOT / 'p2/plans/outline.abc').read_text(encoding='utf-8')
    p2meta = json.loads((ROOT / 'p2/logs/C.meta.json').read_text())
    qwen = json.loads((ROOT / 'p3/data/real_sdn_1.json').read_text())['plan']['abc']
    a = analyze('P2 Route C 《旧日来信》 outline.abc', p2, p2meta['audio_seconds'], p2meta['duration_requested'], dict(source='p2/plans/outline.abc'))
    # find rendered duration of 暮光信笺 work
    work_sec = None
    for wf in (ROOT / 'p3/data').glob('*.json'):
        pass
    try:
        import soundfile as sf
        info = sf.info(str(ROOT / 'p3/works/work_9280527d27.wav')); work_sec = round(info.frames / info.samplerate, 2)
    except Exception:
        work_sec = 59.88
    b = analyze('P3.5 《暮光信笺》 Qwen4 ABC', qwen, work_sec, 60.0, dict(source='p3/data/real_sdn_1.json plan.abc'))
    out = dict(p2_c=a, p35_qwen4=b)
    (P37 / 'data/abc_analysis.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    for k in ('p2_c', 'p35_qwen4'):
        d = out[k]
        print(f"\n== {d['name']} ==")
        for f in ('total_bars','distinct_bars','repeated_bars','repeated_bar_ratio','distinct_rhythm_patterns','total_notes','total_rests','rest_ratio',
                  'distinct_pitch_classes','distinct_pitches','range_midi','range_semitones','intervals','repeated_2bar','repeated_4bar',
                  'score_coverage_seconds','audio_seconds','coverage_vs_requested'):
            print(f"  {f}: {d[f]}")
        print("  note_hist:", d['note_duration_hist'])
        print("  sections:", d['sections'])
    print("\nwrote p3.7/data/abc_analysis.json")

if __name__ == '__main__':
    main()
