"""Plan + render sectioned songs with the director; verify duration, grid lock and tempo limits."""
import sys, time, glob
sys.path.insert(0, "backend")
from pathlib import Path
import numpy as np
import analysis, director, mixer

cre = sys.argv[1] if len(sys.argv) > 1 else "creative"
out = Path("tests/out"); out.mkdir(exist_ok=True)
tracks, paths, ans = [], {}, {}
for f in sorted(glob.glob("tests/songs/*.wav")):
    fid, a = analysis.analyze_cached(f, "tests/cache")
    tracks.append({"id": fid, "name": Path(f).stem[:2], "analysis": a}); paths[fid] = f; ans[fid] = a
plan = director.plan_arrangement(tracks, {"creativity": cre})
print(cre, "moves", [(m["type"], m["bars"]) for m in plan["moves"]], "bars", plan["total_bars"], "planned %.1fs" % plan["duration"])
t = time.time()
mix, bar_start, lanes, info = mixer.render_plan(plan, paths, ans)
print("rendered %.1fs of audio in %.1fs, peak %.3f" % (len(mix) / mixer.SR, time.time() - t, np.abs(mix).max()))
assert abs(len(mix) / mixer.SR - plan["duration"]) < 0.05, "length mismatch"
mixer.encode(mix, out / f"mix_{cre}.wav"); mixer.encode(mix, out / f"mix_{cre}.mp3")
assert len(lanes) == len(plan["clips"])

# grid lock: expected beat times from the tempo map; flux peak offset near each beat
y = analysis.decode_mono(out / f"mix_{cre}.wav")
flux, fr = analysis.fine_flux(y)
beats = []
for k in range(plan["total_bars"]):
    s, e = bar_start[k] / mixer.SR, bar_start[k + 1] / mixer.SR
    beats += [s + (e - s) * q / 4 for q in range(4)]
beats = np.array(beats)
offs = []
for tb in beats:
    i0, i1 = int((tb - 0.05) * fr), int((tb + 0.05) * fr)
    if i0 < 0 or i1 >= len(flux): offs.append(np.nan); continue
    w = flux[i0:i1]
    offs.append((np.argmax(w) / fr - 0.05) * 1000 if w.max() > 2 * flux.mean() else np.nan)
offs = np.array(offs).reshape(-1, 4)
per_bar = np.nanmedian(offs, axis=1)
print("beat offset vs tempo map, median |ms| per bar: mean %.1f, 90%% %.1f" % (np.nanmean(np.abs(per_bar)), np.nanpercentile(np.abs(per_bar), 90)))
bad = [(k + 1, round(v, 1)) for k, v in enumerate(per_bar) if abs(v) > 25]
print("bars off by >25 ms:", bad[:20], len(bad))
for it in plan["items"]:
    assert it["max_tempo_change"] < 0.15, it
print("OK")
