"""Optional stem separation (vocals / drums / bass / other) with Demucs, cached per song.

Demucs is a large optional install (pip install demucs, pulls in PyTorch). Without it the app falls back to
frequency-band layering. Stems made elsewhere (e.g. Ultimate Vocal Remover) can be imported too.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np

STEM_NAMES = ("vocals", "drums", "bass", "other")
_LOCK = threading.Lock()          # one separation at a time: it uses all cores / the GPU


def demucs_available():
    return importlib.util.find_spec("demucs") is not None and importlib.util.find_spec("torch") is not None


class StemStore:
    def __init__(self, data_dir):
        self.root = Path(data_dir) / "stems"
        self.root.mkdir(parents=True, exist_ok=True)

    def dir(self, tid):
        return self.root / tid

    def has(self, tid):
        d = self.dir(tid)
        return all((d / f"{n}.wav").is_file() for n in STEM_NAMES)

    def paths(self, tid):
        return {n: str(self.dir(tid) / f"{n}.wav") for n in STEM_NAMES} if self.has(tid) else None

    def remove(self, tid):
        shutil.rmtree(self.dir(tid), ignore_errors=True)

    def import_dir(self, tid, folder):
        """Use four stem files (vocals/drums/bass/other, any common audio format) made by another tool."""
        folder = Path(folder)
        found = {}
        for n in STEM_NAMES:
            hit = next((f for f in sorted(folder.iterdir()) if f.stem.lower() == n and f.suffix.lower() in
                        (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".aiff", ".aif")), None)
            if hit is None:
                raise ValueError(f"The folder needs a file called {n} (for example {n}.wav).")
            found[n] = hit
        d = self.dir(tid)
        d.mkdir(parents=True, exist_ok=True)
        for n, f in found.items():
            if f.suffix.lower() == ".wav":
                shutil.copyfile(f, d / f"{n}.wav")
            else:
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(f), str(d / f"{n}.wav")], check=True)
        self._drop_cache(tid)

    def separate(self, tid, audio_path, model="htdemucs"):
        if not demucs_available():
            raise RuntimeError("Demucs isn't installed. Run:  pip install demucs  (it is a large download), then restart the app.")
        with _LOCK:
            with tempfile.TemporaryDirectory() as tmp:
                cmd = [sys.executable, "-m", "demucs", "-n", model, "-o", tmp, str(audio_path)]
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
                if r.returncode != 0:
                    raise RuntimeError("Demucs failed: " + (r.stderr or r.stdout).strip().splitlines()[-1][:300])
                d = self.dir(tid)
                d.mkdir(parents=True, exist_ok=True)
                for n in STEM_NAMES:
                    hit = next(Path(tmp).rglob(f"{n}.wav"), None)
                    if hit is None:
                        raise RuntimeError(f"Demucs finished but produced no {n} stem.")
                    shutil.move(str(hit), d / f"{n}.wav")
        self._drop_cache(tid)

    # ---- vocal activity per bar (from the vocals stem), used for hook choice and join points
    def _drop_cache(self, tid):
        (self.dir(tid) / "vocal_bars.json").unlink(missing_ok=True)

    def vocal_bars(self, tid, an):
        """Vocal level per source bar of the analysed grid, 0..1.5 (1 = typical sung bar)."""
        f = self.dir(tid) / "vocal_bars.json"
        if f.is_file():
            try:
                d = json.loads(f.read_text())
                if d.get("n") == len(an["bar_energy"]) and abs(d.get("bpm", 0) - an["bpm"]) < 1e-6:
                    return d["v"]
            except Exception:
                pass
        if not self.has(tid):
            return None
        import analysis
        y = analysis.decode_mono(self.dir(tid) / "vocals.wav")
        P = an["period"]
        t0 = an["first_beat"] + an["downbeat_index"] * P
        rms = []
        for b in range(len(an["bar_energy"])):
            s, e = int((t0 + 4 * P * b) * analysis.SR), int((t0 + 4 * P * (b + 1)) * analysis.SR)
            seg = y[max(0, s):max(0, e)]
            rms.append(float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0)
        rms = np.array(rms)
        ref = np.percentile(rms, 95) + 1e-9
        v = [round(float(min(1.5, x / ref)), 3) for x in rms]
        f.write_text(json.dumps({"n": len(v), "bpm": an["bpm"], "v": v}))
        return v
