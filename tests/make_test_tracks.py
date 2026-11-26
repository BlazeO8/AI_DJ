"""Synthesise two test tracks with known BPM / key / first-beat for verifying the engine."""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile

SR = 44100
rng = np.random.default_rng(7)


def midi_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def kick(n):
    t = np.arange(n) / SR
    f = 50 + 110 * np.exp(-t * 30)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-t * 11) * 1.0


def snare(n):
    t = np.arange(n) / SR
    return (rng.standard_normal(n) * 0.5 + np.sin(2 * np.pi * 190 * t) * 0.3) * np.exp(-t * 22) * 0.6


def hat(n):
    t = np.arange(n) / SR
    x = rng.standard_normal(n)
    x = np.diff(x, prepend=0)  # crude highpass
    return x * np.exp(-t * 70) * 0.25


def tone(freq, n, harmonics=(1, 0.5, 0.25), decay=0.0):
    t = np.arange(n) / SR
    y = sum(a * np.sin(2 * np.pi * freq * (i + 1) * t) for i, a in enumerate(harmonics))
    if decay:
        y = y * np.exp(-t * decay)
    return y


def add(buf, sig, start):
    s = int(round(start * SR))
    if s >= len(buf):
        return
    e = min(len(buf), s + len(sig))
    buf[s:e] += sig[: e - s]


def make_track(path, bpm, chords, bars, intro_bars, offset, seed_lead):
    """chords: list of (root_midi, [intervals]) one per bar, looped."""
    beat = 60.0 / bpm
    total = offset + bars * 4 * beat + 1.0
    buf = np.zeros(int(total * SR))
    bar_len = 4 * beat
    k = kick(int(0.35 * SR))
    s = snare(int(0.3 * SR))
    h = hat(int(0.08 * SR))
    for b in range(bars):
        t_bar = offset + b * bar_len
        root, ints = chords[b % len(chords)]
        # pad (always)
        for iv in ints:
            add(buf, tone(midi_hz(root + 12 + iv), int(bar_len * SR), (1, 0.3), 0.0) * 0.07
                * np.hanning(int(bar_len * SR)) ** 0.3, t_bar)
        if b >= intro_bars:
            for q in range(4):
                add(buf, k, t_bar + q * beat)
                if q in (1, 3):
                    add(buf, s, t_bar + q * beat)
            for e in range(8):
                add(buf, h, t_bar + e * beat / 2 + (beat / 4 if False else 0))
            # bass on 8ths
            for e in range(8):
                nlen = int(beat / 2 * SR)
                add(buf, tone(midi_hz(root - 12), nlen, (1, 0.4), 6) * 0.35, t_bar + e * beat / 2)
            # arpeggio lead on 16ths
            order = [0, 1, 2, 1]
            for x in range(16):
                iv = ints[order[x % 4] % len(ints)]
                add(buf, tone(midi_hz(root + 24 + iv), int(beat / 4 * SR), (1, 0.2), 14) * 0.12, t_bar + x * beat / 4)
    buf /= np.abs(buf).max() * 1.05
    wavfile.write(path, SR, (buf * 32767).astype(np.int16))


MIN = [0, 3, 7]
MAJ = [0, 4, 7]

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/audio")
    out.mkdir(parents=True, exist_ok=True)
    truth = {}
    # A: 100 BPM, A minor (Am F C E)
    make_track(out / "track_a_100bpm_Aminor.wav", 100, [(57, MIN), (53, MAJ), (48, MAJ), (52, MAJ)], 40, 4, 0.0, 1)
    truth["track_a_100bpm_Aminor.wav"] = {"bpm": 100, "first_beat": 0.0, "key": "A minor", "intro_bars": 4}
    # B: 126 BPM, E minor (Em C G B), first beat at 0.37 s
    make_track(out / "track_b_126bpm_Eminor.wav", 126, [(52, MIN), (48, MAJ), (55, MAJ), (59, MAJ)], 48, 4, 0.37, 2)
    truth["track_b_126bpm_Eminor.wav"] = {"bpm": 126, "first_beat": 0.37, "key": "E minor", "intro_bars": 4}
    # C: 118 BPM, F# minor (distant key from A minor -> forces a pitch shift)
    make_track(out / "track_c_118bpm_Fsminor.wav", 118, [(54, MIN), (50, MAJ), (57, MAJ), (61, MAJ)], 40, 2, 0.12, 3)
    truth["track_c_118bpm_Fsminor.wav"] = {"bpm": 118, "first_beat": 0.12, "key": "F# minor", "intro_bars": 2}
    (out / "truth.json").write_text(json.dumps(truth, indent=2))
    print("wrote", out)
