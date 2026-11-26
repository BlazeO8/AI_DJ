"""Synthesise songs with real structure (intro / verse / chorus / break / chorus / outro)
so the section detector and the arrangement engine can be tested."""
import json, sys
from pathlib import Path
import numpy as np
from scipy.io import wavfile
sys.path.insert(0, str(Path(__file__).parent))
from make_test_tracks import SR, kick, snare, hat, tone, add, midi_hz, MIN, MAJ

# name, bars, drums, bass, lead, vocal, level
SECTIONS = [("intro", 8, 0, 0, 0, 0), ("verse", 16, 1, 1, 0, 0), ("chorus", 8, 1, 1, 1, 1),
            ("break", 8, 0, 0, 0, 0), ("chorus", 16, 1, 1, 1, 1), ("outro", 8, 1, 0, 0, 0)]


POP = [("intro", 8, 1, 0, 0, 0), ("verse", 16, 1, 1, 0, 0.35), ("pre", 8, 1, 1, 0, 0.5), ("chorus", 16, 1, 1, 1, 1.0),
       ("verse", 16, 1, 1, 0, 0.35), ("chorus", 16, 1, 1, 1, 1.0), ("bridge", 8, 0, 1, 0, 0.5), ("chorus", 16, 1, 1, 1, 1.0),
       ("outro", 8, 1, 0, 0, 0)]


ODD = [("intro", 6, 0, 0, 0, 0), ("verse", 12, 1, 1, 0, 0.35), ("chorus", 10, 1, 1, 1, 1.0), ("break", 5, 0, 0, 0, 0),
       ("chorus", 10, 1, 1, 1, 1.0), ("verse", 7, 1, 1, 0, 0.35), ("chorus", 10, 1, 1, 1, 1.0), ("outro", 6, 1, 0, 0, 0)]


def make_song(path, bpm, chords, offset, sections=SECTIONS, melody=(0, 2, 4, 2, 5, 4, 2, 0), drift=0.0):
    beat = 60.0 / bpm; bar_len = 4 * beat
    nbars = sum(s[1] for s in sections)
    N = int((offset + nbars * bar_len * (1 + abs(drift)) + 2.0) * SR)
    cursor = offset
    stems = {k_: np.zeros(N) for k_ in ('vocals', 'drums', 'bass', 'other')}
    k, s, h = kick(int(0.35 * SR)), snare(int(0.3 * SR)), hat(int(0.08 * SR))
    b = 0
    for name, n, drums, bass, lead, vocal in sections:
        for i in range(n):
            bar_len = 240.0 / (bpm * (1 + drift * (b / nbars - 0.5)))   # a live drummer: tempo wanders
            beat = bar_len / 4
            t0 = cursor
            cursor += bar_len
            root, ints = chords[(b // 1) % len(chords)]
            for iv in ints:
                add(stems['other'], tone(midi_hz(root + 12 + iv), int(bar_len * SR), (1, 0.3), 0.0) * 0.07 * np.hanning(int(bar_len * SR)) ** 0.3, t0)
            if drums:
                for q in range(4):
                    add(stems['drums'], k, t0 + q * beat)
                    if q in (1, 3): add(stems['drums'], s, t0 + q * beat)
                for e in range(8): add(stems['drums'], h, t0 + e * beat / 2)
            if bass:
                for e in range(8):
                    add(stems['bass'], tone(midi_hz(root - 12), int(beat / 2 * SR), (1, 0.4), 6) * 0.35, t0 + e * beat / 2)
            if lead:
                order = [0, 1, 2, 1]
                for x in range(16):
                    add(stems['other'], tone(midi_hz(root + 24 + ints[order[x % 4] % 3]), int(beat / 4 * SR), (1, 0.2), 14) * 0.12, t0 + x * beat / 4)
            if vocal:   # mid-range "vocal" melody, one note per half bar, with vibrato
                for j in range(2):
                    mel = melody if name == 'chorus' else (0, 0, 1, 1, 0, 0, 3, 3)
                    note = root + 12 + [0, 3, 7, 10, 12][mel[(b * 2 + j) % len(mel)] % 5]
                    n_s = int(bar_len / 2 * SR); t = np.arange(n_s) / SR
                    f = midi_hz(note) * (1 + 0.006 * np.sin(2 * np.pi * 5.5 * t))
                    y = np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.4 * np.sin(4 * np.pi * np.cumsum(f) / SR)
                    add(stems['vocals'], y * np.hanning(n_s) ** 0.5 * 0.22 * float(vocal), t0 + j * bar_len / 2)
            b += 1
    buf = sum(stems.values())
    scale = 1.0 / (np.abs(buf).max() * 1.05)
    wavfile.write(path, SR, (buf * scale * 32767).astype(np.int16))
    sd = Path(path).with_suffix(".stems"); sd.mkdir(exist_ok=True)   # ground-truth stems for testing the stem engine
    for name, x in stems.items():
        wavfile.write(sd / f"{name}.wav", SR, (x * scale * 32767).astype(np.int16))


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/songs"); out.mkdir(parents=True, exist_ok=True)
    make_song(out / "s1_100bpm_Am.wav", 100, [(57, MIN), (53, MAJ), (48, MAJ), (52, MAJ)], 0.0)
    make_song(out / "s2_126bpm_Em.wav", 126, [(52, MIN), (48, MAJ), (55, MAJ), (59, MAJ)], 0.37)
    make_song(out / "s3_118bpm_Fsm.wav", 118, [(54, MIN), (50, MAJ), (57, MAJ), (61, MAJ)], 0.12)
    make_song(out / "s4_150bpm_Dm.wav", 150, [(50, MIN), (46, MAJ), (53, MAJ), (57, MAJ)], 0.2)
    make_song(out / "s5_122bpm_Gm.wav", 122, [(55, MIN), (51, MAJ), (58, MAJ), (53, MAJ)], 0.1, POP)
    make_song(out / "s7_110bpm_drift.wav", 110, [(52, MIN), (48, MAJ), (55, MAJ), (59, MAJ)], 0.2, POP, drift=0.006)
    make_song(out / "s6_96bpm_Bm.wav", 96, [(59, MIN), (55, MAJ), (62, MAJ), (57, MAJ)], 0.3, ODD)
    print("wrote", out)
