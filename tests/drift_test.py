"""Drifting song (live drummer) + steady song: local grid anchoring must keep rendered beats on the tempo map."""
import sys; sys.path.insert(0, "backend")
from pathlib import Path
import numpy as np, analysis, director, mixer
import os
if os.environ.get("NOANCHOR"): mixer._grid_offset = lambda an, t: 0.0
names = ["s7_110bpm_drift", "s1_120bpm_Am"]
import glob
fs = {Path(f).stem: f for f in glob.glob("tests/songs/*.wav")}
names = [n for n in fs if n.startswith("s7")] + [n for n in fs if n.startswith("s1")][:1]
tracks, paths, ans = [], {}, {}
for n in names:
    fid, a = analysis.analyze_cached(fs[n], "tests/cache")
    tracks.append({"id": fid, "name": n[:2], "analysis": a}); paths[fid] = fs[n]; ans[fid] = a
    print(n, "bpm", a["bpm"], "drift", a["grid_drift_ms"])
plan = director.plan_arrangement(tracks, {"creativity": "creative", "order": "keep"})
print([(m["type"], m["bars"]) for m in plan["moves"]], [(i["name"], i.get("drift_ms")) for i in plan["items"]])
mix, bs, lanes, info = mixer.render_plan(plan, paths, ans)
y = mix if mix.ndim == 1 else mix.mean(1)
import tempfile, os
p = Path("tests/out/drift.wav"); mixer.encode(mix, p)
y = analysis.decode_mono(p); flux, fr = analysis.fine_flux(y)
offs = []
for k in range(plan["total_bars"]):
    s, e = bs[k] / mixer.SR, bs[k + 1] / mixer.SR
    r = []
    for q in range(4):
        tb = s + (e - s) * q / 4
        i0, i1 = int((tb - .05) * fr), int((tb + .05) * fr)
        if i0 < 0 or i1 >= len(flux): continue
        w = flux[i0:i1]
        if w.max() > 2 * flux.mean(): r.append((np.argmax(w) / fr - .05) * 1000)
    if r: offs.append(np.median(r))
offs = np.abs(offs); print("bars %d, mean |off| %.1f ms, p90 %.1f, >25ms: %d" % (len(offs), offs.mean(), np.percentile(offs, 90), (offs > 25).sum()))
print("bar offsets:", [round(v) for v in offs])
