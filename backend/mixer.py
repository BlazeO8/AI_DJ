"""Mashup renderer.

The director (director.py) produces a plan: items (songs, with tempo/key adjustments), clips (which
bars of which song are played where on the timeline), moves (how consecutive songs are joined),
FX events and a per-bar tempo map. render_plan() turns that into audio:

  * every clip is time-stretched bar by bar to follow the tempo map (Rubber Band via ffmpeg) and
    pitch-shifted for key matching, so all songs stay locked to one beat grid;
  * clips are split into low / mid / high bands and joined with band-wise gain curves
    (bass swap, hook layering, drop), plus risers, loop rolls, impacts and echo tails;
  * the sum is loudness matched and limited.
"""
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import butter, fftconvolve, sosfilt, sosfiltfilt

SR = 44100
LOW_X, HIGH_X = 200.0, 2500.0
STYLE_BARS = {"quick": 4, "blend": 8, "long": 16}


# ------------------------------------------------------------- compatibility
def camelot_parts(code):
    return int(code[:-1]), code[-1]


def camelot_distance(a, b):
    na, la = camelot_parts(a)
    nb, lb = camelot_parts(b)
    d = abs(na - nb)
    d = min(d, 12 - d)
    return d if la == lb else d + 1


def shifted_camelot(key, semis):
    """Camelot code after transposing a key by `semis` semitones."""
    pc = (key["pc"] + semis) % 12
    n = ((pc * 7) % 12 + 7) % 12 + 1 if not key["minor"] else ((((pc + 3) % 12) * 7) % 12 + 7) % 12 + 1
    return f"{n}{'A' if key['minor'] else 'B'}"


def pair_score(a, b):
    """0-100 how well two analysed tracks mix before any adjustment (tempo may use half/double time)."""
    ba, bb = a["bpm"], b["bpm"]
    best = min(abs(ba - bb * m) / ba for m in (1.0, 2.0, 0.5))
    tempo = max(0.0, 1.0 - best / 0.12)
    kd = camelot_distance(a["key"]["camelot"], b["key"]["camelot"])
    key = max(0.0, 1.0 - kd / 4.0)
    return round(100 * (0.55 * tempo + 0.45 * key), 1)


# ------------------------------------------------------------------ DSP
def load_stereo(path, sr=SR):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(sr), "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def stretch_shift(x, tempo, semitones, sr=SR):
    """Rubber Band: tempo>1 plays faster. Pitch is independent of tempo."""
    if abs(tempo - 1) < 1e-4 and semitones == 0:
        return x
    pitch = 2 ** (semitones / 12.0)
    af = f"rubberband=tempo={tempo:.6f}:pitch={pitch:.6f}:transients=crisp:pitchq=quality"
    cmd = ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "-",
           "-af", af, "-f", "f32le", "-ar", str(sr), "-ac", "2", "-"]
    out = subprocess.run(cmd, input=x.astype(np.float32).tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32).reshape(-1, 2).copy()


def split_bands(x, sr=SR):
    lo = sosfiltfilt(butter(2, LOW_X, "low", fs=sr, output="sos"), x, axis=0)
    hi = sosfiltfilt(butter(2, HIGH_X, "high", fs=sr, output="sos"), x, axis=0)
    return lo.astype(np.float32), (x - lo - hi).astype(np.float32), hi.astype(np.float32)


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def fit_len(x, n):
    if len(x) >= n:
        return x[:n]
    return np.pad(x, ((0, n - len(x)), (0, 0)))


# ------------------------------------------------------------ transitions

def _limit(x, ceiling, sr=SR):
    """Look-ahead peak limiter: only the loud moments are turned down (no more scaling the whole mix by one stray peak)."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    look = int(0.006 * sr)
    env = np.max(np.abs(x), axis=1) if x.ndim == 2 else np.abs(x)
    need = np.minimum(1.0, ceiling / (env + 1e-9))
    g = minimum_filter1d(need, size=2 * look + 1)
    g = uniform_filter1d(g, size=2 * look + 1)
    # slow release so the gain doesn't flutter on dense material
    rel = np.exp(-1.0 / (0.08 * sr))
    from scipy.signal import lfilter
    g_slow = 1.0 - lfilter([1 - rel], [1, -rel], 1.0 - g)             # smoothed reduction, never less than the instantaneous one
    g = np.minimum(g, np.clip(g_slow, 0, 1))
    y = x * (g[:, None] if x.ndim == 2 else g)
    return np.clip(y, -ceiling, ceiling).astype(np.float32)


def _cut_gate(n, beat):
    """Gate for a cut-up: 1 while the outgoing song plays, 0 while the incoming one does.  The two songs trade phrases of
    8, 4, 2, 1 beats; the incoming song always gets the last word.  Edges are ~6 ms so there are no clicks."""
    total = n / beat
    seqs = [[8, 8, 4, 4, 2, 2, 1, 1], [4, 4, 2, 2, 1, 1], [2, 2, 1, 1], [1, 1]]
    seq = next((q for q in seqs if sum(q) <= total + 1e-6), seqs[-1])
    lens = [int(round(x * beat)) for x in seq]
    lens[0] += max(0, n - sum(lens))
    g = np.zeros(n)
    pos = 0
    for i, L in enumerate(lens):
        g[pos:pos + L] = 1.0 if i % 2 == 0 else 0.0
        pos += L
    g[pos:] = 0.0
    k = max(3, int(0.006 * SR))
    ker = np.hanning(k + 2)[1:-1]
    ker /= ker.sum()
    g = np.convolve(np.pad(g, (k, k), mode="edge"), ker, mode="same")[k:-k]
    return g.astype(np.float32)


def transition_env(kind, n, beat):
    """Band gain curves over n samples for a join.  Returns (out, in), each (lo, mid, hi)."""
    u = np.linspace(0, 1, n, endpoint=False)
    if kind == "cutup":
        g = _cut_gate(n, beat)
        return (g, g, g), (1 - g, 1 - g, 1 - g)
    if kind == "layer":
        # the incoming song's mids/highs ride on top of the outgoing groove, then the bass swaps
        sw_at = 0.62
        w = min(0.25, beat / n)
        swap = smoothstep((u - (sw_at - w / 2)) / w)
        late = smoothstep((u - sw_at) / (1 - sw_at))
        enter = smoothstep(u / 0.1)
        duck = 1 - 0.5 * smoothstep(u / 0.12)
        fade = np.cos(0.5 * np.pi * late)
        out = (1 - swap, duck * fade, duck * fade)
        inn = (swap, enter * (0.9 + 0.1 * late), enter * (0.6 + 0.4 * late))
        return out, inn
    # blend: equal-power crossfade with a one-beat bass swap in the middle
    eq_out = np.cos(0.5 * np.pi * smoothstep(u))
    eq_in = np.sin(0.5 * np.pi * smoothstep(u))
    w = min(0.5, beat / n)
    sw = smoothstep((u - (0.5 - w / 2)) / w)
    hu = smoothstep(np.clip(u * 1.15, 0, 1))
    out = (1 - sw, eq_out, np.cos(0.5 * np.pi * hu))
    inn = (sw, eq_in, np.sin(0.5 * np.pi * hu))
    return out, inn


# ------------------------------------------------------------------- FX
_RNG = np.random.default_rng(11)


def fx_riser(n, sr=SR):
    """Rising filtered-noise sweep."""
    noise = _RNG.standard_normal((n, 2)).astype(np.float32)
    centres = np.geomspace(400, 9000, 8)
    t = np.linspace(0, 1, n)
    pos = np.log(centres / 400) / np.log(9000 / 400)
    out = np.zeros_like(noise)
    for c, pz in zip(centres, pos):
        sos = butter(2, [c / 1.5, min(c * 1.5, sr / 2 - 100)], "band", fs=sr, output="sos")
        g = np.exp(-0.5 * ((t ** 1.3 - pz) / 0.16) ** 2)
        out += sosfilt(sos, noise, axis=0) * g[:, None]
    amp = (0.03 + 0.97 * t ** 2.2) * 0.9
    out *= amp[:, None]
    out[-int(0.01 * sr):] *= np.linspace(1, 0, int(0.01 * sr))[:, None]
    return out


def fx_impact(sr=SR):
    n = int(0.9 * sr)
    t = np.arange(n) / sr
    f = 36 + 60 * np.exp(-t * 14)
    boom = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t * 4.5)
    hi = sosfilt(butter(2, 3000, "high", fs=sr, output="sos"), _RNG.standard_normal(n)) * np.exp(-t * 18) * 0.3
    y = (boom * 0.9 + hi)[:, None].repeat(2, 1).astype(np.float32)
    return y


def fx_echo_tail(src, beat, n_tail, sr=SR):
    """Feedback echo of `src` (dotted-eighth taps, progressively darker)."""
    out = np.zeros((n_tail, 2), np.float32)
    delay = int(beat * 0.75)
    for i in range(1, 8):
        o = i * delay
        if o >= n_tail:
            break
        piece = src[: n_tail - o]
        if i > 1:
            piece = sosfilt(butter(1, max(800, 6000 * 0.7 ** i), "low", fs=sr, output="sos"), piece, axis=0)
        out[o:o + len(piece)] += piece * (0.62 ** i)
    return out


def fx_loop_roll(bar_audio, beat):
    """Stutter: replace one bar with repeats of its first beat, then half-beat, then quarter-beat slices."""
    n = len(bar_audio)
    out = np.zeros_like(bar_audio)
    pos = 0
    for length, reps in ((beat, 2), (beat // 2, 2), (beat // 4, 4)):
        sl = bar_audio[:length].copy()
        f = min(len(sl) // 8, int(0.004 * SR))
        if f > 1:
            sl[:f] *= np.linspace(0, 1, f)[:, None]
            sl[-f:] *= np.linspace(1, 0, f)[:, None]
        for _ in range(reps):
            e = min(n, pos + length)
            out[pos:e] = sl[: e - pos]
            pos = e
    return out


def fx_reverb_tail(src, n_tail, sr=SR, rt=1.8):
    """Dark synthetic-room reverb of `src`, n_tail samples long."""
    n_ir = int(rt * sr)
    t = np.arange(n_ir) / sr
    ir = _RNG.standard_normal((n_ir, 2)) * np.exp(-6.9 * t / rt)[:, None]
    ir = sosfilt(butter(1, 5000, "low", fs=sr, output="sos"), ir, axis=0)
    ramp = int(0.02 * sr)
    ir[:ramp] *= np.linspace(0, 1, ramp)[:, None]
    wet = np.stack([fftconvolve(src[:, c], ir[:, c]) for c in (0, 1)], 1)[:n_tail]
    wet = np.pad(wet, ((0, max(0, n_tail - len(wet))), (0, 0)))
    wet *= 0.75 * (np.abs(src).max() + 1e-9) / (np.abs(wet).max() + 1e-9)
    return wet.astype(np.float32)


def fx_tape_stop(seg):
    """The record slows to a halt over the length of `seg`."""
    n = len(seg)
    t = np.linspace(0, 1, n)
    pos = np.cumsum((1 - t) ** 1.6)
    pos = np.clip(pos, 0, n - 1)
    out = np.stack([np.interp(pos, np.arange(n), seg[:, c]) for c in (0, 1)], 1)
    return (out * ((1 - t) ** 0.4)[:, None]).astype(np.float32)


def fx_backspin(src, n_out):
    """Spin the last bit of `src` backwards, fast then slowing, over n_out samples."""
    n = len(src)
    t = np.linspace(0, 1, n_out)
    pos = (n - 1) * (1 - (1 - (1 - t) ** 2.2))      # from the end back to the start
    out = np.stack([np.interp(pos, np.arange(n), src[:, c]) for c in (0, 1)], 1)
    env = np.minimum(1, t * 30) * np.minimum(1, (1 - t) * 6)
    return (sosfilt(butter(1, 6000, "low", fs=SR, output="sos"), out, axis=0) * env[:, None]).astype(np.float32)


def fx_sweep(x, kind, f0, f1, sr=SR, blocks=48):
    """High- or low-pass filter whose cutoff glides exponentially from f0 to f1 over x."""
    out = np.empty_like(x)
    edges = np.linspace(0, len(x), blocks + 1).astype(int)
    zi = np.zeros((1, 2, 2))
    for i in range(blocks):
        fc = min(f0 * (f1 / f0) ** ((i + 0.5) / blocks), sr / 2 - 300)
        sos = butter(2, fc, kind, fs=sr, output="sos")
        out[edges[i]:edges[i + 1]], zi = sosfilt(sos, x[edges[i]:edges[i + 1]], axis=0, zi=zi)
    return out


def stem_env(kind, n, beat):
    """Per-stem gain curves for a join with real stems. Returns (out, in): dicts stem -> curve."""
    u = np.linspace(0, 1, n, endpoint=False)
    if kind == "cutup":
        g = _cut_gate(n, beat)
        return {k: g for k in ("vocals", "drums", "bass", "other")}, {k: 1 - g for k in ("vocals", "drums", "bass", "other")}
    if kind == "layer":
        # the incoming vocal sings over the outgoing instrumental, then drums and bass swap, then its instruments
        sw_at = 0.62
        w = min(0.25, beat / n)
        swap = smoothstep((u - (sw_at - w / 2)) / w)
        late = smoothstep((u - sw_at) / (1 - sw_at))
        out = {"vocals": 1 - smoothstep(u / 0.06), "drums": 1 - swap, "bass": 1 - swap, "other": 0.92 * np.cos(0.5 * np.pi * late)}
        inn = {"vocals": smoothstep(u / 0.08), "drums": swap, "bass": swap, "other": late}
        return out, inn
    eq_out = np.cos(0.5 * np.pi * smoothstep(u))
    eq_in = np.sin(0.5 * np.pi * smoothstep(u))
    w = min(0.5, beat / n)
    sw = smoothstep((u - (0.5 - w / 2)) / w)
    out = {"vocals": 1 - smoothstep(u / 0.5), "drums": eq_out, "bass": 1 - sw, "other": eq_out}
    inn = {"vocals": smoothstep((u - 0.5) / 0.5), "drums": eq_in, "bass": sw, "other": eq_in}
    return out, inn


# ------------------------------------------------------------- rendering
def _edge_fade(x, ms=3):
    f = min(len(x) // 2, int(ms * SR / 1000))
    if f > 1:
        x[:f] *= np.linspace(0, 1, f)[:, None]
        x[-f:] *= np.linspace(1, 0, f)[:, None]
    return x


def _grid_offset(an, t):
    """Local beat-grid offset (s) for songs whose tempo drifts; 0 for steady songs."""
    offs = an.get("grid_offsets") or []
    if len(offs) < 4 or an.get("grid_drift_ms", 0) < 25:
        return 0.0
    ts = np.array([o[0] for o in offs])
    v = median_filter(np.array([o[1] for o in offs]), size=5, mode="nearest")
    return float(np.interp(t, ts, v)) / 1000.0


def _clip_audio(x, an, item, clip, bar_start, bar_bpm, pool):
    """Stretch/shift one clip bar by bar onto the tempo map. Returns stereo audio of the exact output length."""
    P = an["period"]
    m = item["mult"]
    eff = an["bpm"] * m
    src_bar = 4 * P / m                      # seconds of source per (effective) bar
    t_db = an["first_beat"] + an["downbeat_index"] * P
    o, L, s = clip["out_bar"], clip["bars"], clip["src_bar"]
    semis = item["semitones"]
    drifting = an.get("grid_drift_ms", 0) >= 25
    runs, j = [], 0
    while j < L:
        rho = bar_bpm[o + j] / eff
        k = j + 1
        while k < L and abs(bar_bpm[o + k] / eff - rho) < 1e-4 and not (drifting and (k - j) >= 8):
            k += 1
        runs.append((j, k, rho))
        j = k

    def do(run):
        j0, j1, rho = run
        nominal = t_db + (s + (j0 + j1) / 2) * src_bar
        shift = _grid_offset(an, nominal)      # follow a drifting drummer: anchor each stretch to the local beat grid
        a = int(round((t_db + (s + j0) * src_bar + shift) * SR))
        b = int(round((t_db + (s + j1) * src_bar + shift) * SR))
        target = bar_start[o + j1] - bar_start[o + j0]
        if abs(rho - 1) < 1e-4 and semis == 0:
            piece = fit_len(x[max(a, 0):max(b, 0)] if a >= 0 else np.pad(x[:max(b, 0)], ((-a, 0), (0, 0))), target)
        else:
            pad = int(round(src_bar * SR))
            a0 = a - pad
            chunk = x[max(a0, 0): b + pad]
            if a0 < 0:
                chunk = np.pad(chunk, ((-a0, 0), (0, 0)))
            if len(chunk) < 4096:
                return np.zeros((target, 2), np.float32)
            y = stretch_shift(chunk, rho, semis)
            lead = int(round(pad / rho))
            piece = fit_len(y[lead:], target)
        return _edge_fade(piece.copy(), 2) if drifting else piece

    pieces = list(pool.map(do, runs))
    return np.concatenate(pieces) if pieces else np.zeros((0, 2), np.float32)


def render_plan(plan, track_paths, analyses, sr=SR, progress=None, stem_paths=None):
    """Returns (audio, bar_start_samples, lanes, info). stem_paths: {track_id: {stem: path}} for songs with stems."""
    bar_bpm = plan["bar_bpm"]
    bar_start = [0]
    for b in bar_bpm:
        bar_start.append(bar_start[-1] + int(round(4 * 60.0 / b * sr)))
    total = bar_start[-1]
    items, clips, moves = plan["items"], plan["clips"], plan["moves"]
    tail = 4 * (bar_start[1] - bar_start[0])
    out = np.zeros((total + tail, 2), np.float32)
    use_stems = (plan.get("params") or {}).get("use_stems", True) is not False
    stem_paths = stem_paths if use_stems else {}
    audio_cache = {}
    first_clip_of, last_clip_of = {}, {}
    for ci, c in enumerate(clips):
        first_clip_of.setdefault(c["item"], ci)
        last_clip_of[c["item"]] = ci
    processed, is_stem = [], []
    with ThreadPoolExecutor(4) as pool:
        for ci, c in enumerate(clips):
            it = items[c["item"]]
            if progress:
                progress(ci, len(clips), f"processing {it['name']}")
            tid = it["track_id"]
            an = analyses[tid]
            bar_n = bar_start[c["out_bar"] + c["bars"]] - bar_start[c["out_bar"] + c["bars"] - 1]
            beat = bar_n // 4
            sp = (stem_paths or {}).get(tid)
            if sp:
                seg = {}
                for name, path in sp.items():
                    if (tid, name) not in audio_cache:
                        audio_cache[(tid, name)] = load_stereo(path, sr)
                    seg[name] = _clip_audio(audio_cache[(tid, name)], an, it, c, bar_start, bar_bpm, pool).copy()
                    if c.get("roll"):
                        seg[name][-bar_n:] = fx_loop_roll(seg[name][-bar_n:], beat)
            else:
                if tid not in audio_cache:
                    audio_cache[tid] = load_stereo(track_paths[tid], sr)
                seg = _clip_audio(audio_cache[tid], an, it, c, bar_start, bar_bpm, pool).copy()
                if c.get("roll"):
                    seg[-bar_n:] = fx_loop_roll(seg[-bar_n:], beat)
            processed.append(seg)
            is_stem.append(bool(sp))

    full = lambda seg: sum(seg.values()) if isinstance(seg, dict) else seg
    # Match the loudness of the songs themselves: modern masters sit around -8 LUFS, and a mashup that plays 6 dB quieter sounds flat.
    def _src_rms(tid):
        if tid in audio_cache:
            return float(np.sqrt(np.mean(audio_cache[tid] ** 2)))
        st = [a for (t, _), a in ((k, v) for k, v in audio_cache.items() if isinstance(k, tuple)) if t == tid]
        return float(np.sqrt(np.mean(sum(st) ** 2))) if st else None
    src_rms = [r for r in (_src_rms(it["track_id"]) for it in items) if r]
    target_rms = float(np.clip(np.median(src_rms), 0.10, 0.26)) if src_rms else 0.12
    gain = {}
    for ii in range(len(items)):
        parts = [full(processed[ci]) for ci, c in enumerate(clips) if c["item"] == ii]
        r = float(np.sqrt(np.mean(np.concatenate(parts) ** 2))) + 1e-9
        gain[ii] = min(target_rms / r, 8.0)

    peaks_all = []
    for ci, c in enumerate(clips):
        ii = c["item"]
        n = len(full(processed[ci]))
        o = c["out_bar"]
        t0 = bar_start[o]
        beat = (bar_start[o + 1] - bar_start[o]) // 4
        in_mv = moves[ii - 1] if (ci == first_clip_of[ii] and ii > 0) else None
        out_mv = moves[ii] if (ci == last_clip_of[ii] and ii < len(items) - 1) else None
        tn_in = (bar_start[o + in_mv["bars"]] - t0) if in_mv and in_mv["bars"] else 0
        tn_out = (bar_start[o + c["bars"]] - bar_start[o + c["bars"] - out_mv["bars"]]) if out_mv and out_mv["bars"] else 0
        fxs = (out_mv or {}).get("fx", []) if out_mv else []
        drop = bool(out_mv and out_mv["type"] == "drop")
        gap = beat if drop and not ("tapestop" in fxs) else 0
        end_fade = 0
        if ii == len(items) - 1 and ci == last_clip_of[ii]:
            end_fade = min(n, 2 * (bar_start[o + c["bars"]] - bar_start[o + c["bars"] - 1]))
        if is_stem[ci]:
            seg = processed[ci]
            env = {k: np.ones(n, np.float32) for k in seg}
            if in_mv and in_mv["type"] in ("blend", "layer") and tn_in:
                _, e_in = stem_env("cutup" if in_mv.get("cut") else in_mv["type"], tn_in, beat)
                for k in env:
                    env[k][:tn_in] = e_in[k]
            if out_mv and out_mv["type"] in ("blend", "layer") and tn_out:
                e_out, _ = stem_env("cutup" if out_mv.get("cut") else out_mv["type"], tn_out, beat)
                for k in env:
                    env[k][-tn_out:] *= e_out[k]
            if gap:
                for k in env:
                    env[k][-gap:] = 0.0
            if end_fade:
                f = np.linspace(1, 0, end_fade) ** 2
                for k in env:
                    env[k][-end_fade:] *= f
            mixed = sum(seg[k] * gain[ii] * env[k][:, None] for k in seg)
        else:
            lo, mid, hi = split_bands(processed[ci] * gain[ii], sr)
            env = [np.ones(n, np.float32) for _ in range(3)]
            if in_mv and in_mv["type"] in ("blend", "layer") and tn_in:
                _, inn = transition_env("cutup" if in_mv.get("cut") else in_mv["type"], tn_in, beat)
                for b in range(3):
                    env[b][:tn_in] = inn[b]
            if out_mv and out_mv["type"] in ("blend", "layer") and tn_out:
                o_env, _ = transition_env("cutup" if out_mv.get("cut") else out_mv["type"], tn_out, beat)
                for b in range(3):
                    env[b][-tn_out:] *= o_env[b]
            if gap:
                for b in range(3):
                    env[b][-gap:] = 0.0
            if end_fade:
                f = np.linspace(1, 0, end_fade) ** 2
                for b in range(3):
                    env[b][-end_fade:] *= f
            mixed = lo * env[0][:, None] + mid * env[1][:, None] + hi * env[2][:, None]
        mixed = mixed.astype(np.float32)
        # --- join effects
        if in_mv and in_mv["type"] == "blend" and "sweep" in (in_mv.get("fx") or []) and tn_in:
            k = int(0.7 * tn_in)
            mixed[:k] = fx_sweep(mixed[:k], "low", 350, 16000)
        if out_mv and out_mv["type"] == "blend" and "sweep" in fxs and tn_out:
            k0 = n - tn_out + int(0.3 * tn_out)
            mixed[k0:] = fx_sweep(mixed[k0:], "high", 60, 3500)
        if drop:
            bar_len = bar_start[o + c["bars"]] - bar_start[o + c["bars"] - 1]
            if "tapestop" in fxs:
                mixed[-2 * beat:] = fx_tape_stop(mixed[-2 * beat:])
            elif "backspin" in fxs:
                mixed[-gap:] = fx_backspin(mixed[-gap - 2 * beat:-gap].copy(), gap)
            else:
                src = _edge_fade(mixed[n - gap - 2 * beat: n - gap].copy(), 6)
                tl = (fx_reverb_tail(src, 3 * bar_len, sr) if "reverb" in fxs else fx_echo_tail(src, beat, 3 * bar_len))
                s0 = t0 + n - gap
                out[s0:s0 + len(tl)] += tl[: len(out) - s0]
        mixed = _edge_fade(mixed, 3)
        w = max(1, beat // 4)
        lo2, mid2, hi2 = split_bands(mixed, sr)
        pk = []
        for band in (lo2, mid2, hi2):
            m_ = len(band) // w
            pk.append(np.sqrt((band[: m_ * w] ** 2).reshape(m_, w, 2).mean((1, 2))))
        peaks_all.append(pk)
        out[t0:t0 + n] += mixed

    for f in plan.get("fx", []):
        o = f["out_bar"]
        if f["type"] == "riser":
            n = bar_start[o + f["bars"]] - bar_start[o]
            out[bar_start[o]:bar_start[o] + n] += fx_riser(n, sr) * 0.3
        elif f["type"] == "impact":
            im = fx_impact(sr)
            s0 = bar_start[o]
            out[s0:s0 + len(im)] += im[: len(out) - s0] * 0.7

    out = out[:total]
    out = _limit(out, 10 ** (-1.0 / 20), sr)

    scale = []
    for b in range(3):
        allv = np.concatenate([pk[b] for pk in peaks_all]) if peaks_all else np.array([1.0])
        scale.append(np.percentile(allv, 99.5) + 1e-9)
    lanes = [{"low": [int(v) for v in 255 * np.clip(pk[0] / scale[0], 0, 1) ** 0.6],
              "mid": [int(v) for v in 255 * np.clip(pk[1] / scale[1], 0, 1) ** 0.6],
              "high": [int(v) for v in 255 * np.clip(pk[2] / scale[2], 0, 1) ** 0.6]} for pk in peaks_all]
    info = {"stems_used": sorted({items[c["item"]]["track_id"] for ci, c in enumerate(clips) if is_stem[ci]})}
    return out.astype(np.float32), bar_start, lanes, info


def encode(audio, path, sr=SR):
    path = str(path)
    codec = (["-c:a", "libmp3lame", "-q:a", "2"] if path.endswith(".mp3")
             else ["-c:a", "flac", "-sample_fmt", "s32"] if path.endswith(".flac") else ["-c:a", "pcm_s16le"])
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "-"] + codec + [path]
    subprocess.run(cmd, input=audio.astype(np.float32).tobytes(), check=True)
