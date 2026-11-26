"""Audio analysis using only numpy, scipy and ffmpeg.

Produces, per track: tempo, a precise beat grid, downbeat phase, musical key
(with Camelot code), per-bar energy and waveform peaks for the UI.
"""
import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

SR = 22050
N_FFT = 2048
HOP = 512
FR = SR / HOP  # coarse onset-envelope frame rate
ANALYSIS_VERSION = 8
KICK_WEIGHT = 2.0

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


# ---------------------------------------------------------------- decoding
def decode_mono(path, sr=SR):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32).copy()


def stft_mag(y, n_fft=N_FFT, hop=HOP):
    win = np.hanning(n_fft).astype(np.float32)
    n = 1 + (len(y) - n_fft) // hop
    if n < 8:
        raise ValueError("audio too short to analyse")
    out = np.empty((n_fft // 2 + 1, n), dtype=np.float32)
    block = 1024
    ar = np.arange(n_fft)[None, :]
    for s in range(0, n, block):
        e = min(n, s + block)
        idx = ar + hop * np.arange(s, e)[:, None]
        out[:, s:e] = np.abs(np.fft.rfft(y[idx] * win, axis=1)).T
    return out


# ------------------------------------------------------------------- tempo
def onset_envelope(S):
    L = np.log1p(100.0 * S)
    edges = np.unique(np.round(np.geomspace(2, S.shape[0] - 1, 49)).astype(int))
    bands = np.add.reduceat(L, edges[:-1], axis=0)
    flux = np.maximum(0.0, np.diff(bands, axis=1, prepend=bands[:, :1]))
    env = flux.sum(0)
    env = env - np.convolve(env, np.ones(43) / 43, mode="same")
    env = np.maximum(env, 0.0)
    return env / (env.std() + 1e-9)


def estimate_tempo(env, lo=70.0, hi=180.0):
    n = len(env)
    f = np.fft.rfft(env, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:n]
    ac = ac / (ac[0] + 1e-9)
    xs = np.arange(n)
    bpms = np.arange(lo, hi, 0.25)
    lags = 60.0 * FR / bpms
    v = np.interp(lags, xs, ac) + 0.5 * np.interp(2 * lags, xs, ac) + 0.25 * np.interp(4 * lags, xs, ac)
    prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 1.0) ** 2)
    return float(bpms[np.argmax(v * prior)])


def fine_flux(y):
    """Onset strength at ~172 Hz (hop 128) for sub-10ms grid accuracy."""
    nfft, hop = 512, 128
    S2 = stft_mag(y, nfft, hop)
    L = np.log1p(100.0 * S2)
    flux = np.maximum(0.0, np.diff(L, axis=1, prepend=L[:, :1])).sum(0)
    flux = flux - np.convolve(flux, np.ones(129) / 129, mode="same")
    flux = np.maximum(flux, 0.0)
    flux = flux / (flux.mean() + 1e-9)
    # kick-weighted term: grids should lock to the bass drum, not to hats/arpeggios
    lo = sosfiltfilt(butter(4, 150.0, "low", fs=SR, output="sos"), y)
    k = int(0.004 * SR)
    env = np.convolve(np.abs(lo), np.ones(k) / k, mode="same")
    d = np.maximum(0.0, np.diff(env, prepend=env[0]))
    d = d[256 - 64:]  # frame i represents an onset at i*hop + nfft/2 (see analyze)
    nfr = len(flux)
    d = np.pad(d, (0, max(0, nfr * hop - len(d))))[: nfr * hop]
    low = d.reshape(nfr, hop).sum(1)
    low = low - np.convolve(low, np.ones(129) / 129, mode="same")
    low = np.maximum(low, 0.0)
    low = low / (low.mean() + 1e-9)
    return flux + KICK_WEIGHT * low, SR / hop


def fit_grid_comb(flux, fr, bpm0, span=0.03, step=0.01, nbins=192):
    """Global tempo + phase fit: fold the onset envelope at each candidate period and
    keep the (period, phase) whose folded histogram is the most peaked."""
    times = np.arange(len(flux)) / fr
    best = (-1.0, bpm0, 0.0)
    for bpm in np.arange(bpm0 * (1 - span), bpm0 * (1 + span) + 1e-9, bpm0 * step / 100.0 * 10):
        P = 60.0 / bpm
        ph = (times % P) / P
        h = np.bincount((ph * nbins).astype(int) % nbins, weights=flux, minlength=nbins)
        hs = np.convolve(np.r_[h[-2:], h, h[:2]], np.ones(5) / 5, mode="valid")
        score = hs.max() / (hs.mean() + 1e-9)
        if score > best[0]:
            k = int(np.argmax(hs))
            best = (score, bpm, (k + 0.5) / nbins * P)
    _, bpm, t0 = best
    # local refinement: finer bpm sweep + sub-bin phase via weighted centroid
    best2 = (-1.0, bpm, t0)
    for b2 in np.arange(bpm - 0.12, bpm + 0.1201, 0.01):
        P = 60.0 / b2
        ph = (times % P) / P
        h = np.bincount((ph * 384).astype(int) % 384, weights=flux, minlength=384)
        hs = np.convolve(np.r_[h[-3:], h, h[:3]], np.ones(7) / 7, mode="valid")
        sc = hs.max() / (hs.mean() + 1e-9)
        if sc > best2[0]:
            k = int(np.argmax(hs))
            best2 = (sc, b2, (k + 0.5) / 384 * P)
    sc, bpm, t0 = best2
    return bpm, t0, sc


# --------------------------------------------------------------------- key
def camelot(pc, minor):
    if minor:
        rel_major = (pc + 3) % 12
        num = ((rel_major * 7) % 12 + 7) % 12 + 1
        return num, "A"
    num = ((pc * 7) % 12 + 7) % 12 + 1
    return num, "B"


def estimate_key(y):
    S = stft_mag(y, 8192, 4096)
    freqs = np.arange(S.shape[0]) * SR / 8192
    sel = (freqs >= 80) & (freqs <= 2000)
    f = freqs[sel]
    pc = (np.round(12 * np.log2(f / 440.0)).astype(int) + 9) % 12
    mag = S[sel]
    chroma = np.zeros((12, mag.shape[1]))
    for k in range(12):
        chroma[k] = mag[pc == k].sum(0)
    chroma /= chroma.sum(0, keepdims=True) + 1e-9
    c = chroma.mean(1)
    best = (-2.0, 0, False)
    second = -2.0
    scores = []
    for tonic in range(12):
        for minor, prof in ((False, KS_MAJOR), (True, KS_MINOR)):
            r = float(np.corrcoef(c, np.roll(prof, tonic))[0, 1])
            scores.append((r, tonic, minor))
    scores.sort(reverse=True)
    r, tonic, minor = scores[0]
    conf = r - scores[1][0]
    num, letter = camelot(tonic, minor)
    return {
        "pc": int(tonic),
        "minor": bool(minor),
        "name": f"{NOTE_NAMES[tonic]} {'minor' if minor else 'major'}",
        "camelot": f"{num}{letter}",
        "confidence": round(float(conf), 3),
    }


def bar_features(S, beat_times, db, nb):
    """Per-bar low/mid/high level and chroma, used for section (intro/verse/hook/break) detection."""
    P2 = S.astype(np.float64) ** 2
    bands = np.stack([P2[1:19].sum(0), P2[19:233].sum(0), P2[233:].sum(0)])
    freqs = np.arange(S.shape[0]) * SR / N_FFT
    sel = np.where((freqs >= 100) & (freqs <= 2000))[0]
    pc = (np.round(12 * np.log2(freqs[sel] / 440.0)).astype(int) + 9) % 12
    chroma = np.zeros((12, S.shape[1]))
    for k in range(12):
        chroma[k] = S[sel[pc == k]].sum(0)
    tf = (np.arange(S.shape[1]) * HOP + N_FFT / 2) / SR
    edges = np.array([30, 100, 200, 400, 800, 1600, 3200, 6400, 16000.0])
    spec = np.stack([P2[(freqs >= lo_) & (freqs < hi_)].sum(0) for lo_, hi_ in zip(edges[:-1], edges[1:])])
    bb, cc, ss = [], [], []
    for b in range(db, nb - 4, 4):
        i0, i1 = np.searchsorted(tf, [beat_times[b], beat_times[b + 4]])
        i1 = max(i1, i0 + 1)
        bb.append([round(float(np.sqrt(x)), 4) for x in bands[:, i0:i1].mean(1)])
        ss.append([round(float(10 * np.log10(v + 1e-3)), 2) for v in spec[:, i0:i1].mean(1)])
        c = chroma[:, i0:i1].mean(1)
        cc.append([round(float(v), 4) for v in c / (c.sum() + 1e-9)])
    return bb, cc, ss


# ----------------------------------------------------------------- driver
def grid_offsets(flux, fr, t0_fit, P, win_beats=16, hop_beats=8):
    """How far the real beats sit from the global grid over time (live drummers drift).
    Returns [[centre time s, offset ms]] for windows with a clear pulse; positive = beats are late."""
    times = np.arange(len(flux)) / fr
    ph = 2 * np.pi * (times - t0_fit) / P
    w, h = win_beats * P, hop_beats * P
    out, t = [], 0.0
    while t + w <= times[-1]:
        i0, i1 = int(t * fr), int((t + w) * fr)
        f = flux[i0:i1]
        tot = f.sum()
        if tot > 0:
            z = (f * np.exp(-1j * ph[i0:i1])).sum()
            if abs(z) / tot > 0.35:
                off = float(np.angle(z) / (2 * np.pi) * P * 1000.0)
                out.append([round(t + w / 2, 2), round(off, 2)])
        t += h
    if out:   # relative to the typical offset (the common part is just how the fit places the grid)
        med = float(np.median([o[1] for o in out]))
        out = [[o[0], round(o[1] - med, 2)] for o in out]
    return out


def downbeat_phase(S, beat_times, period):
    """Pick which beat (mod 4) starts the bar: bass-onset emphasis + harmonic change."""
    nb = len(beat_times)
    fidx = np.clip(np.round(beat_times * FR).astype(int), 0, S.shape[1] - 1)
    low = S[1:14].sum(0)
    lowflux = np.maximum(0.0, np.diff(low, prepend=low[0]))
    lowv = lowflux[fidx]
    # beat-synchronous spectra (80-2000 Hz) -> novelty between consecutive beats
    cols = []
    for b in range(nb):
        a0 = int((beat_times[b] + 0.1 * period) * FR)
        a1 = max(a0 + 1, int((beat_times[b] + 0.9 * period) * FR))
        a1 = min(a1, S.shape[1])
        a0 = min(a0, a1 - 1)
        cols.append(np.log1p(100 * S[7:190, a0:a1].mean(1)))
    B = np.array(cols)
    B = B - B.mean(0, keepdims=True)
    B /= np.linalg.norm(B, axis=1, keepdims=True) + 1e-9
    nov = np.r_[0.0, 1.0 - np.sum(B[1:] * B[:-1], axis=1)]
    def z(v):
        return (v - v.mean()) / (v.std() + 1e-9)
    score = z(lowv) + 1.5 * z(nov)
    ps = [float(score[p::4].mean()) if len(score[p::4]) else -9.0 for p in range(4)]
    return int(np.argmax(ps)), ps


def analyze(path):
    y = decode_mono(path)
    dur = len(y) / SR
    S = stft_mag(y)
    env = onset_envelope(S)
    bpm0 = estimate_tempo(env)
    flux, fr2 = fine_flux(y)
    bpm, t0, sc0 = fit_grid_comb(flux, fr2, bpm0)
    # 3:2 confusions (e.g. 150 read as 100): a wrong tempo spreads kicks over several phases, so the
    # folded histogram is flatter; prefer the 1.5x / 0.67x reading only when clearly more peaked.
    for mult in (1.5, 2 / 3):
        cand = bpm0 * mult
        if 70 <= cand <= 180:
            b2, p2, s2 = fit_grid_comb(flux, fr2, cand)
            if s2 > 1.25 * sc0:
                bpm, t0, sc0 = b2, p2, s2
    P = 60.0 / bpm
    offs = grid_offsets(flux, fr2, t0, P)
    t0 = (t0 + 0.5 * 512 / SR) % P  # onset frames are timed at window start; shift to window centre
    nb = int((dur - t0) / P)
    beat_times = t0 + P * np.arange(nb)
    db, phase_scores = downbeat_phase(S, beat_times, P)

    # energy per bar
    bars = []
    for b in range(db, nb - 4, 4):
        s, e = int(beat_times[b] * SR), int(beat_times[b + 4] * SR)
        bars.append(float(np.sqrt(np.mean(y[s:e] ** 2))))
    bar_bands, bar_chroma, bar_spec = bar_features(S, beat_times, db, nb)
    nbuckets = 1200
    step = max(1, len(y) // nbuckets)
    peaks = np.abs(y[: step * nbuckets]).reshape(-1, step).max(1) if len(y) >= step * nbuckets else np.abs(y)
    peaks = (peaks / (peaks.max() + 1e-9)).round(3).tolist()

    return {
        "version": ANALYSIS_VERSION,
        "duration": round(dur, 3),
        "bpm": round(float(60.0 / P), 3),
        "period": float(P),
        "first_beat": float(t0),
        "n_beats": nb,
        "downbeat_index": db,
        "downbeat_scores": [round(v, 3) for v in phase_scores],
        "key": estimate_key(y),
        "bar_energy": [round(b, 5) for b in bars],
        "bar_bands": bar_bands,
        "bar_chroma": bar_chroma,
        "bar_spec": bar_spec,
        "grid_offsets": offs,
        "grid_drift_ms": round(float(np.percentile([o[1] for o in offs], 90) - np.percentile([o[1] for o in offs], 10)), 1) if len(offs) > 3 else 0.0,
        "peaks": peaks,
    }


def file_id(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def analyze_cached(path, cache_dir):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    fid = file_id(path)
    cf = cache_dir / f"{fid}.json"
    if cf.exists():
        data = json.loads(cf.read_text())
        if data.get("version") == ANALYSIS_VERSION:
            return fid, data
    data = analyze(path)
    cf.write_text(json.dumps(data))
    return fid, data


def wave_bands(path, n_fft=2048, hop=256):
    """Per-frame low/mid/high energy (0-255) for the scrolling colour waveform (~86 frames/s)."""
    y = decode_mono(path)
    if len(y) < n_fft + hop:
        raise ValueError("audio too short")
    win = np.hanning(n_fft).astype(np.float32)
    n = 1 + (len(y) - n_fft) // hop
    out = [np.empty(n, np.float32) for _ in range(3)]
    ar = np.arange(n_fft)[None, :]
    for s0 in range(0, n, 512):
        e0 = min(n, s0 + 512)
        M = np.abs(np.fft.rfft(y[ar + hop * np.arange(s0, e0)[:, None]] * win, axis=1))
        out[0][s0:e0] = np.sqrt((M[:, 1:19] ** 2).mean(1))      # < ~200 Hz
        out[1][s0:e0] = np.sqrt((M[:, 19:233] ** 2).mean(1))    # 200 Hz - 2.5 kHz
        out[2][s0:e0] = np.sqrt((M[:, 233:] ** 2).mean(1))      # > 2.5 kHz
    res = {"fps": SR / hop, "t0": (n_fft / 2) / SR}
    for name, b in zip(("low", "mid", "high"), out):
        b = np.convolve(b, np.ones(3) / 3, mode="same")
        b = np.clip(b / (np.percentile(b, 99.5) + 1e-9), 0, 1) ** 0.6
        res[name] = (b * 255).astype(np.uint8).tolist()
    return res
