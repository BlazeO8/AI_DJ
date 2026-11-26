import io, os, sys, time, json, shutil, subprocess, tempfile
from pathlib import Path
tmp = Path(tempfile.mkdtemp(prefix="mashup_fold_")); os.environ["MASHUP_DATA"] = str(tmp / "data")
sys.path.insert(0, "backend")
import app as A
c = A.app.test_client()
src = Path("tests/audio")
music = tmp / "Music"; (music / "extra").mkdir(parents=True)
def mk(dst, wav, **tags):
    cmd = ["ffmpeg","-y","-v","error","-i",str(src/wav)] + sum([["-metadata",f"{k}={v}"] for k,v in tags.items()],[]) + ["-t","40",str(dst)]
    subprocess.run(cmd, check=True)
mk(music/"01 whatever.mp3", "track_a_100bpm_Aminor.wav", title="Alpha Song", artist="DJ Test")
mk(music/"Beta Tune.mp3", "track_b_126bpm_Eminor.wav")                       # no tags, name only
mk(music/"extra"/"Gamma Groove (Acoustic).mp3", "track_c_118bpm_Fsminor.wav", title="Gamma Groove (Acoustic)", artist="Nobody")
(music/"extra"/"notes.txt").write_text("not audio")

# ---- link folder
r = c.post("/api/folder", json={"path": str(music)}); print("link:", r.status_code)
t0 = time.time()
while c.get("/api/folder").get_json()["scanning"]: time.sleep(0.1)
st = c.get("/api/folder").get_json(); print("scan:", {k: st[k] for k in ("count","scanned","total","error")}, "in %.1fs" % (time.time()-t0))
print("bad path:", c.post("/api/folder", json={"path": "/definitely/not/here"}).status_code, c.post("/api/folder", json={"path": "/definitely/not/here"}).get_json()["error"])
fl = c.get("/api/folder/files").get_json(); print("files:", [(f["title"], f["artist"]) for f in fl["files"]])
fs = c.get("/api/fs", query_string={"path": str(music)}).get_json(); print("fs:", fs["dirs"], "audio files here:", fs["audio_files"], "| parent ok:", bool(fs["parent"]))

# ---- mocked spotify playlist
A.sp_api = lambda path, params=None: {"id":"me"} if path=="/me" else {"items":[{"item":{"name":n,"artists":[{"name":a}],"duration_ms":1}} for n,a in
   [("Alpha Song","DJ Test"),("Beta Tune","Someone Else"),("Gamma Groove","Nobody"),("Unknown Song","Nobody")]]}
pl = c.get("/api/spotify/playlist/p1").get_json()
for t in pl: print("  spotify:", t["title"].ljust(14), t["status"].ljust(8), t.get("file",""), t["score"])

# ---- import the matched ones
items = [{"folder_id": t["folder_id"], "title": t["title"], "artist": t["artist"]} for t in pl if t["status"]=="folder"]
job = c.post("/api/import", json={"items": items}).get_json()
while True:
    j = c.get(f"/api/job/{job['id']}").get_json()
    if j["status"] != "running": break
    time.sleep(0.2)
print("import:", j["status"], [(t["title"], round(t["bpm"],1), t["key"]["camelot"], "linked" if t["linked"] else "copy") for t in j["added"]], "errors:", j["errors"])
pl = c.get("/api/spotify/playlist/p1").get_json(); print("after import:", [(t["title"], t["status"]) for t in pl])

# ---- original files must survive removing a linked track
tid = j["added"][0]["id"]; orig = next(Path(x["file"]) for x in [A.LIB[tid]])
c.delete(f"/api/tracks/{tid}"); print("linked file still on disk after remove:", orig.exists(), "| in library:", tid in A.LIB)

# ---- manual attach by dropping a file onto a 'missing' song
up = c.post("/api/upload", data={"files": [(open(src/"track_c_118bpm_Fsminor.wav","rb"), "whatever_export.wav")], "alias_title": "Gamma Groove", "alias_artist": "Nobody"}, content_type="multipart/form-data").get_json()
print("upload w/ alias:", [t["title"] for t in up["added"]], up["errors"])
print("gamma now:", [(t["title"], t["status"]) for t in c.get("/api/spotify/playlist/p1").get_json() if t["title"]=="Gamma Groove"])
upd = up["added"][0]["id"]; c.delete(f"/api/tracks/{upd}"); print("uploaded copy removed from app folder:", not any(Path(A.UP).glob(f"{upd}*")))

# ---- colour waveform data
tid2 = j["added"][1]["id"]; t0=time.time(); w = c.get(f"/api/wave/{tid2}").get_json()
import numpy as np
print("wave: fps %.1f t0 %.4f frames %d  (%.1fs) | band means low/mid/high: %.0f/%.0f/%.0f | max %d" % (w["fps"], w["t0"], len(w["low"]), time.time()-t0, np.mean(w["low"]), np.mean(w["mid"]), np.mean(w["high"]), max(w["low"])))
print("wave cached:", (Path(A.CACHE)/f"{tid2}.wave.json").exists())

# ---- persistence: a new process remembers the folder
idx = A.fold.FolderIndex(A.DATA); 
while idx.state["scanning"]: time.sleep(0.1)
time.sleep(0.5)
print("restart remembers folder:", idx.path == str(music.resolve()), "| files:", len(idx.items))
