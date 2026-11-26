"""Dev server for UI tests: temp data dir, a fake music folder, and a mocked Spotify API."""
import os, sys, subprocess, tempfile, json
from pathlib import Path
root = Path(__file__).resolve().parent.parent
tmp = Path(os.environ.get("FAKE_DIR") or tempfile.mkdtemp(prefix="mashup_ui_"))
os.environ["MASHUP_DATA"] = str(tmp / "data"); (tmp / "Music" / "extra").mkdir(parents=True, exist_ok=True)
src = root / "tests" / "songs"
def mk(dst, wav, **tags):
    if dst.exists(): return
    subprocess.run(["ffmpeg","-y","-v","error","-i",str(src/wav)] + sum([["-metadata",f"{k}={v}"] for k,v in tags.items()],[]) + ["-t","150",str(dst)], check=True)
mk(tmp/"Music"/"01 whatever.mp3", "s1_100bpm_Am.wav", title="Midnight Drive", artist="Nova Lane")
mk(tmp/"Music"/"Heat Wave.mp3", "s2_126bpm_Em.wav")
mk(tmp/"Music"/"extra"/"Glass Rooms (Acoustic).mp3", "s3_118bpm_Fsm.wav", title="Glass Rooms (Acoustic)", artist="Other Band")
sys.path.insert(0, str(root / "backend"))
import app as A
def fake(path, params=None):
    if path == "/me": return {"id": "me"}
    if path == "/me/playlists": return {"items": [{"id":"p1","name":"Mashup picks","owner":{"id":"me"},"items":{"total":4}}, {"id":"p2","name":"Daily Mix 1","owner":{"id":"spotify"},"tracks":{"total":50}}]}
    if path == "/playlists/p1/items": return {"items": [{"item":{"name":n,"artists":[{"name":a}],"duration_ms":200000}} for n,a in
        [("Midnight Drive","Nova Lane"),("Heat Wave","Glass Animals"),("Glass Rooms","Other Band"),("Paper Planes","Someone Else")]]}
    if path == "/me/tracks": return {"items": []}
    raise RuntimeError(path)
A.sp_api = fake
print("music folder:", tmp / "Music", flush=True)
A.app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5056)), threaded=True)
