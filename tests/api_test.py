import io, os, sys, time, json, tempfile
tmp = tempfile.mkdtemp(prefix="mashup_api_")
os.environ["MASHUP_DATA"] = tmp
sys.path.insert(0, "backend")
import app as A
c = A.app.test_client()
from pathlib import Path

files = sorted(Path("tests/songs").glob("*.wav"))[:3]
r = c.post("/api/upload", data={"files": [(open(f, "rb"), f.name) for f in files] + [(io.BytesIO(b"x"), "notes.txt"), (io.BytesIO(b"not audio"), "bad.mp3")]},
           content_type="multipart/form-data")
j = r.get_json(); print("upload", r.status_code, [(t["name"], t["bpm"], t["key"]["camelot"]) for t in j["added"]], "errors:", j["errors"])
ids = [t["id"] for t in j["added"]]
print("tracks:", len(c.get("/api/tracks").get_json()))

r = c.post("/api/plan", json={"track_ids": ids, "requirements": "make it blow my mind, repeat the hook, about 3 minutes"})
pj = r.get_json(); print("plan", r.status_code, "parsed", pj["parsed"], "by", pj["parsed_by"])
p = pj["plan"]; print(" order:", [i["name"][:8] for i in p["items"]], "moves", [(m["type"], m["bars"]) for m in p["moves"]], "dur", p["duration"], "warn", p["warnings"])
assert pj["parsed"].get("creativity") == "wild" and p["creativity"] == "wild", pj["parsed"]
assert p["events"] and p["notes"] and len(p["bar_bpm"]) == p["total_bars"]
print(" bad plan ->", c.post("/api/plan", json={"track_ids": ids[:1]}).status_code, c.post("/api/plan", json={"track_ids": ["nope", ids[0]]}).status_code)

r = c.post("/api/render", json={"plan": p}); job = r.get_json(); print("render", r.status_code, job["status"])
t0 = time.time()
while True:
    s = c.get(f"/api/job/{job['id']}").get_json()
    if s["status"] != "running": break
    time.sleep(0.5)
print(" job:", {k: s[k] for k in ("status", "message", "duration") if k in s}, "in %.1fs" % (time.time() - t0))
assert s["status"] == "done", s
assert len(s["lanes"]) == len(p["clips"]) and len(s["bar_starts"]) == p["total_bars"] + 1 and abs(s["duration"] - p["duration"]) < 0.1
# history / export / cue / projects / health
h = c.get("/api/history").get_json()["history"]; assert h and h[0]["id"] == job["id"], h
hg = c.get(f"/api/history/{job['id']}").get_json(); assert hg["plan"]["items"] and hg["bar_starts"], "history get"
for fmt, mag in (("wav", b"RIFF"), ("flac", b"fLaC"), ("mp3", None)):
    e = c.get(f"/api/export/{job['id']}?format={fmt}"); assert e.status_code == 200 and (mag is None or e.data[:4] == mag), (fmt, e.status_code)
    print(" export", fmt, len(e.data) // 1024, "KB")
cue = c.get(f"/api/export/{job['id']}?format=cue").data.decode(); assert cue.count("TRACK") == len(p["items"]), cue; print(" cue tracks", cue.count("TRACK"))
assert c.get("/api/export/../x?format=wav").status_code == 404 and c.get("/api/export/zzz?format=wav").status_code == 404
sv = c.post("/api/projects", json={"name": "My set", "track_ids": ids + ["gone"], "requirements": "wild"}).get_json()
ld = c.get(f"/api/projects/{sv['id']}").get_json(); assert ld["track_ids"] == ids and ld["requirements"] == "wild"
assert c.get("/api/projects").get_json()["projects"][0]["name"] == "My set"; c.delete(f"/api/projects/{sv['id']}")
assert c.get("/api/projects").get_json()["projects"] == []
hl = c.get("/api/health").get_json(); assert hl["ok"] and any(x["name"] == "ffmpeg" for x in hl["checks"]); print(" health ok")
fxo = c.post("/api/plan", json={"track_ids": ids, "overrides": {"moves": [{"type": "drop", "fx": ["tapestop"]}]}}).get_json()["plan"]
assert fxo["moves"][0]["fx"] == ["tapestop"], fxo["moves"][0]
ov = c.post("/api/plan", json={"track_ids": ids, "requirements": "", "overrides": {"moves": [{"type": "drop"}, {"type": "blend", "bars": 4}]}}).get_json()["plan"]
print(" overrides ->", [(m["type"], m["bars"]) for m in ov["moves"]]); assert [m["type"] for m in ov["moves"]] == ["drop", "blend"]
m = c.get(s["url"]); print(" mix fetch", m.status_code, m.mimetype, len(m.data) // 1024, "KB")
a = c.get(f"/api/audio/{ids[0]}", headers={"Range": "bytes=0-99"}); print(" audio range", a.status_code, len(a.data))

# spotify scaffold behaviour with no client id / not logged in
print("spotify status", c.get("/api/spotify/status").get_json(), "| login", c.get("/auth/spotify/login").status_code, "| playlists", c.get("/api/spotify/playlists").status_code)
print("pick match:", A.match_pick("track a 100bpm Aminor", "x")["status"], A.match_pick("Totally Different Song", "Nobody")["status"])
c.delete(f"/api/tracks/{ids[0]}"); print("after delete:", len(c.get("/api/tracks").get_json()))
