"""'Merge here': a time the user points at becomes the hook start (bar-snapped) and the join is built around it."""
import sys, glob; sys.path.insert(0, "backend")
from pathlib import Path
import analysis, director
fs = sorted(glob.glob("tests/songs/s[123]*.wav"))
tracks = []
for f in fs:
    fid, a = analysis.analyze_cached(f, "tests/cache"); tracks.append({"id": fid, "name": Path(f).stem, "analysis": a})
base = director.plan_arrangement(tracks, {"creativity": "creative", "order": "keep"})
it0 = base["items"][0]; print("auto hook bar", it0["hook_bar"], "time", it0["hook_time"])
# point at a spot in the middle of some section (not on a section start)
sec = next(s for s in it0["sections"] if s["bars"] >= 6 and s["start"] != it0["hook_bar"])
bar_s = (sec["t"] - it0["sections"][0]["t"]) / max(1, sec["start"] - it0["sections"][0]["start"]) if sec["start"] != it0["sections"][0]["start"] else 2.0
want_t = sec["t"] + 3 * bar_s + 0.3          # 3 bars into that section, slightly late
pl = director.plan_arrangement(tracks, {"creativity": "creative", "order": "keep", "overrides": {"hook_times": {tracks[0]["id"]: want_t}}})
i0 = pl["items"][0]
print("pointed", round(want_t, 2), "-> hook bar", i0["hook_bar"], "time", i0["hook_time"], "pointed flag", i0.get("hook_pointed"))
assert i0.get("hook_pointed") and abs(i0["hook_time"] - want_t) <= bar_s / 2 + 0.05, "hook not at the pointed bar"
assert i0["hook_bar"] == sec["start"] + 3
assert pl["total_bars"] > 0 and all(m["bars"] >= 0 for m in pl["moves"])
print("OK")
