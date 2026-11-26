"""MashupAI backend (Flask).

Run:  python backend/app.py      ->  http://127.0.0.1:5000
Env:  SPOTIFY_CLIENT_ID  (enables Spotify login; PKCE, no client secret needed)
      SPOTIFY_REDIRECT_URI (default http://127.0.0.1:5000/auth/spotify/callback)
      ANTHROPIC_API_KEY  (optional: lets Claude interpret the requirements text)
"""
import base64
import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory, session

import analysis
import director
import folder as fold
import mixer
import stems as stemlib
from requirements_parser import choose_hooks_llm, parse_requirements

import sys
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))      # PyInstaller unpacks the bundle here
DATA = Path(os.environ.get("MASHUP_DATA", ROOT / "data"))
if os.environ.get("MASHUP_FFMPEG_DIR"):                                             # packaged app ships its own ffmpeg
    os.environ["PATH"] = os.environ["MASHUP_FFMPEG_DIR"] + os.pathsep + os.environ.get("PATH", "")
UP, CACHE, MIXES = DATA / "uploads", DATA / "cache", DATA / "mixes"
for d in (UP, CACHE, MIXES):
    d.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, static_folder=str(ROOT / "frontend"), static_url_path="")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024 * 1024
# Cookies are shared across ports on 127.0.0.1, so give ours a unique name (other local apps also use "session")
app.config["SESSION_COOKIE_NAME"] = "mashupai_session"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
ALLOWED = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aiff", ".aif"}

LIB = {}            # id -> {id, name, tags, file, analysis}
JOBS = {}           # job id -> status dict
LOCK = threading.Lock()
FOLDER = fold.FolderIndex(DATA)
STEMS = stemlib.StemStore(DATA)


def tags_of(path):
    return fold.read_tags(path)


def display(t):
    """(title, artist) from tags, else from the file name ('Artist - Title')."""
    tg = t.get("tags", {})
    if tg.get("title"):
        return tg["title"], tg.get("artist", "")
    if t.get("aliases"):                     # a file the user linked to a Spotify song takes that song's name
        return t["aliases"][0]["title"], t["aliases"][0].get("artist", "")
    return fold.guess_from_name(t["name"])


def load_library():
    for meta in sorted(CACHE.glob("*.meta.json")):
        try:
            m = json.loads(meta.read_text())
            if Path(m["file"]).exists() and (CACHE / f"{m['id']}.json").exists():
                m["analysis"] = json.loads((CACHE / f"{m['id']}.json").read_text())
                LIB[m["id"]] = m
        except Exception:
            pass


def public(t):
    a = t["analysis"]
    title, artist = display(t)
    return {"id": t["id"], "name": t["name"], "title": title, "artist": artist, "linked": bool(t.get("external")), "path_id": hashlib.sha1(t["file"].encode()).hexdigest()[:12],
            "tags": t.get("tags", {}), "duration": a["duration"],
            "bpm": a["bpm"], "key": a["key"], "first_beat": a["first_beat"], "period": a["period"],
            "downbeat_index": a["downbeat_index"], "peaks": a["peaks"], "bar_energy": a["bar_energy"],
            "stems": STEMS.has(t["id"]), "drift_ms": a.get("grid_drift_ms", 0.0)}


# ----------------------------------------------------------------- library
def friendly(e):
    """Turn a raw exception into something a DJ can act on."""
    t = str(e)
    if isinstance(e, FileNotFoundError) and "ffmpeg" in t.lower():
        return "ffmpeg is not installed or not on PATH. Install it (the packaged app bundles it) and restart. See the setup check in the app."
    if isinstance(e, subprocess.CalledProcessError):
        return "ffmpeg could not read or write that audio (the file may be corrupt, or your ffmpeg lacks rubberband/MP3 support)."
    return t


def ingest(path, name, external=False, alias=None):
    """Analyse a file (cached by content hash) and put it in the library. Returns the library entry."""
    fid, a = analysis.analyze_cached(path, CACHE)
    mf = CACHE / f"{fid}.meta.json"
    if mf.exists():
        meta = json.loads(mf.read_text())
        if not Path(meta["file"]).exists():
            meta["file"], meta["external"] = str(path), external
    else:
        meta = {"id": fid, "name": name, "file": str(path), "tags": tags_of(path), "external": external, "aliases": []}
    if alias and alias.get("title"):
        key = (tuple(fold.title_tokens(alias["title"])), tuple(fold.tokens(alias.get("artist", "").split(",")[0])))
        if not any((tuple(fold.title_tokens(x["title"])), tuple(fold.tokens(x.get("artist", "").split(",")[0]))) == key
                   for x in meta.setdefault("aliases", [])):
            meta["aliases"].append({"title": alias["title"], "artist": alias.get("artist", "")})
    mf.write_text(json.dumps(meta))
    meta["analysis"] = a
    LIB[fid] = meta
    return meta


@app.post("/api/upload")
def upload():
    added, errors = [], []
    alias = {"title": request.form.get("alias_title", ""), "artist": request.form.get("alias_artist", "")}
    for f in request.files.getlist("files"):
        ext = Path(f.filename).suffix.lower()
        if ext not in ALLOWED:
            errors.append({"file": f.filename, "error": f"unsupported type {ext or '(none)'}"})
            continue
        tmp = UP / f"tmp_{secrets.token_hex(4)}{ext}"
        f.save(tmp)
        dest = None
        try:
            fid = analysis.file_id(tmp)
            dest = UP / f"{fid}{ext}"
            if dest.exists():
                tmp.unlink()
            else:
                tmp.rename(dest)
            added.append(public(ingest(dest, Path(f.filename).stem, False, alias)))
        except Exception as e:
            tmp.unlink(missing_ok=True)
            if dest is not None and not (CACHE / f"{analysis.file_id(dest)}.meta.json").exists():
                Path(dest).unlink(missing_ok=True)  # don't keep unreadable files around
            why = "not a readable audio file" if isinstance(e, subprocess.CalledProcessError) else str(e)
            errors.append({"file": f.filename, "error": why})
    return jsonify({"added": added, "errors": errors})


@app.get("/api/tracks")
def tracks():
    return jsonify([public(t) for t in LIB.values()])


@app.delete("/api/tracks/<tid>")
def delete_track(tid):
    t = LIB.pop(tid, None)
    if t:
        fp = Path(t["file"]).resolve()
        if fp.parent == UP.resolve():      # only delete the app's own copies, never files linked from the user's folders
            fp.unlink(missing_ok=True)
        (CACHE / f"{tid}.json").unlink(missing_ok=True)
        (CACHE / f"{tid}.meta.json").unlink(missing_ok=True)
    return jsonify({"ok": True})


@app.get("/api/audio/<tid>")
def audio(tid):
    t = LIB.get(tid)
    if not t:
        return jsonify({"error": "not found"}), 404
    return send_file(t["file"], conditional=True)


# ------------------------------------------------------- folder / import / wave
@app.get("/api/folder")
def folder_state():
    return jsonify(FOLDER.public_state())


@app.post("/api/folder")
def folder_set():
    try:
        FOLDER.set((request.get_json(force=True) or {}).get("path", ""))
        return jsonify(FOLDER.public_state())
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.delete("/api/folder")
def folder_clear():
    FOLDER.clear()
    return jsonify(FOLDER.public_state())


@app.get("/api/folder/files")
def folder_files():
    rows, total = FOLDER.listing(request.args.get("q", ""), int(request.args.get("limit", 1000)))
    return jsonify({"files": rows, "total": total})


@app.get("/api/fs")
def fs_list():
    try:
        return jsonify(fold.list_dirs(request.args.get("path", "")))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/wave/<tid>")
def wave(tid):
    t = LIB.get(tid)
    if not t:
        return jsonify({"error": "not found"}), 404
    cf = CACHE / f"{tid}.wave.json"
    if cf.exists():
        return app.response_class(cf.read_text(), mimetype="application/json")
    try:
        w = analysis.wave_bands(t["file"])
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    cf.write_text(json.dumps(w))
    return jsonify(w)


@app.post("/api/alias")
def alias_set():
    """Tell the app that library track `track_id` is the Spotify song (title, artist)."""
    b = request.get_json(force=True)
    t = LIB.get(b.get("track_id"))
    if not t or not b.get("title"):
        return jsonify({"error": "unknown track or missing title"}), 400
    ingest(t["file"], t["name"], bool(t.get("external")), {"title": b["title"], "artist": b.get("artist", "")})
    return jsonify({"ok": True})


def _import_job(job_id, items):
    from concurrent.futures import ThreadPoolExecutor
    job = JOBS[job_id]
    added, errors, done = [], [], [0]

    def one(it):
        f = FOLDER.get(it.get("folder_id", ""))
        if not f:
            return None, {"file": it.get("title", "?"), "error": "file is no longer in the linked folder"}
        try:
            alias = {"title": it.get("title", ""), "artist": it.get("artist", "")} if it.get("title") else None
            return public(ingest(f["path"], f["stem"], True, alias)), None
        except Exception as e:
            why = "not a readable audio file" if isinstance(e, subprocess.CalledProcessError) else friendly(e)
            return None, {"file": f["stem"], "error": why}

    with ThreadPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2) - 1))) as ex:      # ffmpeg + numpy release the GIL
        for r, e in ex.map(one, items):
            done[0] += 1
            job.update(progress=round(done[0] / max(1, len(items)), 3), message=f"analysed {done[0]} of {len(items)}")
            (added if r else errors).append(r or e)
    job.update(status="done", progress=1.0, message="done", added=added, errors=errors)


@app.post("/api/import")
def import_files():
    items = (request.get_json(force=True) or {}).get("items", [])
    if not items:
        return jsonify({"error": "nothing to import"}), 400
    job_id = secrets.token_hex(6)
    JOBS[job_id] = {"id": job_id, "status": "running", "progress": 0.0, "message": "starting"}
    threading.Thread(target=_import_job, args=(job_id, items), daemon=True).start()
    return jsonify(JOBS[job_id])


# -------------------------------------------------------------- plan/render
def _selected(ids, use_stems=True):
    out = []
    for i in ids:
        if i not in LIB:
            raise KeyError(i)
        an = LIB[i]["analysis"]
        has = STEMS.has(i)
        if has and use_stems:
            vb = STEMS.vocal_bars(i, an)
            if vb:
                an = {**an, "vocal_bars": vb}
        out.append({"id": i, "name": display(LIB[i])[0] or LIB[i]["name"], "analysis": an, "stems": has})
    return out


@app.post("/api/plan")
def plan():
    body = request.get_json(force=True)
    ids = body.get("track_ids", [])
    if len(ids) < 2:
        return jsonify({"error": "select at least two tracks"}), 400
    try:
        sel = _selected(ids, (body.get("params") or {}).get("use_stems", True) is not False)
        songs = [{"name": t["name"], "bpm": t["analysis"]["bpm"], "key": t["analysis"]["key"]["camelot"]} for t in sel]
        text = body.get("requirements", "")
        parsed, source = parse_requirements(text, songs)
        params = {**parsed, **{k: v for k, v in (body.get("params") or {}).items() if v not in (None, "")}}
        if body.get("overrides"):
            params["overrides"] = body["overrides"]
        p = director.plan_arrangement(sel, params)
        reviewed = False
        key = os.environ.get("ANTHROPIC_API_KEY")
        if key and not ((params.get("overrides") or {}).get("hooks") or (params.get("overrides") or {}).get("hook_times")):
            try:   # a second opinion on which sections are the hooks
                picks = choose_hooks_llm(p, text, key)
                diff = {t: b for t, b in picks.items() if next(i for i in p["items"] if i["track_id"] == t)["hook_bar"] != b}
                if diff:
                    ov2 = dict(params.get("overrides") or {})
                    ov2["hooks"] = diff
                    p = director.plan_arrangement(sel, {**params, "overrides": ov2})
                    p["notes"].append("The AI re-checked the song structure and changed the hook for " + ", ".join(
                        i["name"] for i in p["items"] if i["track_id"] in diff) + ".")
                reviewed = True
            except Exception:
                pass
        hint = None
        if source == "rules" and len(text.split()) > 6 and not os.environ.get("ANTHROPIC_API_KEY"):
            hint = ("Free-form requests are understood best with an Anthropic API key (set ANTHROPIC_API_KEY). "
                    "Without it only common phrases are picked up.")
        return jsonify({"plan": p, "parsed": parsed, "parsed_by": source, "hint": hint})
    except KeyError as e:
        return jsonify({"error": f"unknown track {e}"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 400


def _render_job(job_id, plan_):
    job = JOBS[job_id]
    try:
        paths = {i["track_id"]: LIB[i["track_id"]]["file"] for i in plan_["items"]}
        stem_paths = {i["track_id"]: STEMS.paths(i["track_id"]) for i in plan_["items"] if i.get("stems") and STEMS.has(i["track_id"])}
        ans = {i["track_id"]: LIB[i["track_id"]]["analysis"] for i in plan_["items"]}

        def prog(k, n, msg):
            job.update(progress=round(0.9 * k / n, 3), message=msg)

        mix, bar_start, lanes, info = mixer.render_plan(plan_, paths, ans, progress=prog, stem_paths=stem_paths)
        job.update(progress=0.93, message="encoding")
        mixer.encode(mix, MIXES / f"{job_id}.mp3")
        mixer.encode(mix, MIXES / f"{job_id}.flac")          # lossless master for exports
        job.update(status="done", progress=1.0, message="done", url=f"/api/mix/{job_id}.mp3",
                   duration=len(mix) / mixer.SR, bar_starts=[b / mixer.SR for b in bar_start], lanes=lanes, plan=plan_)
        meta = {k: job[k] for k in ("id", "url", "duration", "bar_starts", "lanes", "plan")}
        meta["created"] = time.time()
        meta["title"] = " + ".join(i["name"] for i in plan_["items"])[:90]
        (MIXES / f"{job_id}.json").write_text(json.dumps(meta))
    except Exception as e:
        job.update(status="error", message=friendly(e))


# ----------------------------------------------------------------- stems
@app.get("/api/stems/status")
def stems_status():
    return jsonify({"demucs": stemlib.demucs_available(), "have": [i for i in LIB if STEMS.has(i)]})


def _stems_job(job_id, ids):
    job = JOBS[job_id]
    try:
        todo = [i for i in ids if i in LIB and not STEMS.has(i)]
        for k, i in enumerate(todo):
            job.update(progress=round(k / max(1, len(todo)), 3), message=f"separating {k + 1}/{len(todo)}: {display(LIB[i])[0] or LIB[i]['name']} (a few minutes per song)")
            STEMS.separate(i, LIB[i]["file"])
        job.update(status="done", progress=1.0, message="done", have=[i for i in ids if STEMS.has(i)])
    except Exception as e:
        job.update(status="error", message=str(e))


@app.post("/api/stems/separate")
def stems_separate():
    ids = request.get_json(force=True).get("track_ids", [])
    if not stemlib.demucs_available():
        return jsonify({"error": "Demucs isn't installed. Run  pip install demucs  (large download), restart the app, and try again. "
                                 "You can also import stems made with another tool."}), 400
    job_id = secrets.token_hex(6)
    JOBS[job_id] = {"id": job_id, "status": "running", "progress": 0.0, "message": "starting"}
    threading.Thread(target=_stems_job, args=(job_id, ids), daemon=True).start()
    return jsonify(JOBS[job_id])


@app.post("/api/stems/import")
def stems_import():
    b = request.get_json(force=True)
    tid, folder = b.get("track_id"), b.get("folder", "")
    if tid not in LIB:
        return jsonify({"error": "unknown track"}), 404
    try:
        STEMS.import_dir(tid, folder)
        return jsonify({"ok": True, "have": True})
    except (ValueError, OSError) as e:
        return jsonify({"error": str(e)}), 400


@app.delete("/api/stems/<tid>")
def stems_delete(tid):
    STEMS.remove(tid)
    return jsonify({"ok": True})


@app.post("/api/render")
def render():
    plan_ = request.get_json(force=True).get("plan")
    if not plan_ or not plan_.get("items"):
        return jsonify({"error": "no plan"}), 400
    for it in plan_["items"]:
        if it["track_id"] not in LIB:
            return jsonify({"error": f"unknown track {it['track_id']}"}), 404
    job_id = secrets.token_hex(6)
    JOBS[job_id] = {"id": job_id, "status": "running", "progress": 0.0, "message": "starting"}
    threading.Thread(target=_render_job, args=(job_id, plan_), daemon=True).start()
    return jsonify(JOBS[job_id])


@app.get("/api/job/<jid>")
def job(jid):
    return jsonify(JOBS.get(jid) or {"status": "error", "message": "unknown job"})


@app.get("/api/mix/<name>")
def mix_file(name):
    return send_from_directory(MIXES, name, as_attachment=request.args.get("download") == "1")



# ----------------------------------------------------------------- history, export, projects, health
def _meta(jid):
    p = MIXES / f"{jid}.json"
    return json.loads(p.read_text()) if p.exists() and jid.isalnum() else None


@app.post("/api/record")
def record():
    """Browser-recorded live set (webm/ogg/wav bytes) -> mp3."""
    data = request.get_data()
    if len(data) < 2000:
        return jsonify({"error": "the recording is empty; play something on a deck while recording"}), 400
    rid = "rec" + secrets.token_hex(4)
    raw = MIXES / f"{rid}.raw"
    raw.write_bytes(data)
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-c:a", "libmp3lame", "-q:a", "2", str(MIXES / f"{rid}.mp3")], check=True)
    except Exception as e:
        return jsonify({"error": friendly(e)}), 400
    finally:
        raw.unlink(missing_ok=True)
    return jsonify({"url": f"/api/mix/{rid}.mp3?download=1"})


@app.get("/api/history")
def history():
    out = []
    for p in sorted(MIXES.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)[:30]:
        try:
            m = json.loads(p.read_text())
            out.append({"id": m["id"], "title": m.get("title", ""), "duration": m["duration"], "created": m.get("created", 0)})
        except Exception:
            pass
    return jsonify({"history": out})


@app.get("/api/history/<jid>")
def history_get(jid):
    m = _meta(jid)
    if not m:
        return jsonify({"error": "that render is no longer available"}), 404
    m.update(status="done", progress=1.0)
    return jsonify(m)


def cue_sheet(meta, filename):
    """CUE sheet: one TRACK per song, INDEX at the bar where the song's first clip starts in the mix."""
    plan_, starts = meta["plan"], meta["bar_starts"]

    def stamp(sec):
        f = int(round(sec * 75))
        return "%02d:%02d:%02d" % (f // (75 * 60), (f // 75) % 60, f % 75)
    first = {}
    for c in plan_["clips"]:
        first[c["item"]] = min(first.get(c["item"], 1e9), c["out_bar"])
    lines = ['TITLE "MashupAI mix"', 'PERFORMER "MashupAI"', f'FILE "{filename}" WAVE']
    for n, (item, bar) in enumerate(sorted(first.items(), key=lambda kv: kv[1]), 1):
        t = starts[min(bar, len(starts) - 1)]
        lines += [f"  TRACK {n:02d} AUDIO", f'    TITLE "{plan_["items"][item]["name"].replace(chr(34), "")}"',
                  f"    INDEX 01 {stamp(t)}"]
    return "\n".join(lines) + "\n"


@app.get("/api/export/<jid>")
def export(jid):
    fmt = request.args.get("format", "mp3")
    m = _meta(jid)
    master = MIXES / f"{jid}.flac"
    if not m or not master.exists() or fmt not in ("wav", "flac", "mp3", "cue"):
        return jsonify({"error": "that render or format is not available"}), 404
    if fmt == "cue":
        txt = cue_sheet(m, f"{jid}.wav")
        return app.response_class(txt, mimetype="text/plain", headers={"Content-Disposition": f'attachment; filename="{jid}.cue"'})
    out = MIXES / f"{jid}.{fmt}"
    if not out.exists():
        codec = {"wav": ["-c:a", "pcm_s24le"], "flac": ["-c:a", "flac"], "mp3": ["-c:a", "libmp3lame", "-b:a", "320k"]}[fmt]
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(master)] + codec + [str(out)], check=True)
    return send_file(out, as_attachment=True, download_name=f"mashup-{jid}.{fmt}")


PROJ = DATA / "projects"
PROJ.mkdir(exist_ok=True)


@app.get("/api/projects")
def projects():
    out = []
    for p in sorted(PROJ.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text())
            out.append({"id": p.stem, "name": d.get("name", p.stem), "tracks": len(d.get("track_ids", []))})
        except Exception:
            pass
    return jsonify({"projects": out})


@app.post("/api/projects")
def project_save():
    b = request.get_json(force=True)
    name = (b.get("name") or "Untitled").strip()[:60]
    pid = b.get("id") if (b.get("id") or "").isalnum() else secrets.token_hex(4)
    keep = {k: b.get(k) for k in ("track_ids", "requirements", "params", "overrides", "plan")}
    (PROJ / f"{pid}.json").write_text(json.dumps({"name": name, **keep}))
    return jsonify({"id": pid, "name": name})


@app.get("/api/projects/<pid>")
def project_get(pid):
    p = PROJ / f"{pid}.json"
    if not pid.isalnum() or not p.exists():
        return jsonify({"error": "unknown project"}), 404
    d = json.loads(p.read_text())
    d["track_ids"] = [t for t in d.get("track_ids", []) if t in LIB]       # songs removed since saving are dropped
    return jsonify(d)


@app.delete("/api/projects/<pid>")
def project_delete(pid):
    p = PROJ / f"{pid}.json"
    if pid.isalnum() and p.exists():
        p.unlink()
    return jsonify({"ok": True})


@app.get("/api/health")
def health():
    import shutil
    checks = []

    def add(name, ok, fix, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fix": "" if ok else fix})
    ff = shutil.which("ffmpeg")
    add("ffmpeg", ff, "Install ffmpeg (Windows: winget install ffmpeg; Mac: brew install ffmpeg) and restart the app. The packaged app bundles it.")
    if ff:
        try:
            filt = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
            enc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
            add("rubberband (tempo/pitch)", "rubberband" in filt, "Your ffmpeg lacks the rubberband filter; install a full build (e.g. gyan.dev 'full' on Windows, brew's ffmpeg on Mac).")
            add("MP3 encoder", "libmp3lame" in enc, "Your ffmpeg lacks libmp3lame; install a full ffmpeg build.")
        except Exception as e:
            add("ffmpeg features", False, str(e))
    add("Demucs (optional stems)", stemlib.demucs_available(), "Optional: pip install demucs for AI stem separation (mashups still work without it).")
    add("Anthropic key (optional)", os.environ.get("ANTHROPIC_API_KEY"), "Optional: set ANTHROPIC_API_KEY so the chat understands free-form requests.")
    add("Spotify (optional)", bool(SP_ID()), "Optional: put your Spotify Client ID in spotify_config.json (see the README) to pick songs from Spotify.")
    return jsonify({"ok": all(c["ok"] for c in checks if "optional" not in c["name"]), "checks": checks})


# ----------------------------------------------------------------- Spotify
def _sp_config():
    f = DATA / "spotify_config.json" if (DATA / "spotify_config.json").exists() else ROOT / "spotify_config.json"
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except Exception:
        return {}


def SP_ID():
    # config file first, then MASHUPAI_ env var, then the generic one (other local projects often set it)
    return _sp_config().get("client_id") or os.environ.get("MASHUPAI_SPOTIFY_CLIENT_ID") or os.environ.get("SPOTIFY_CLIENT_ID")


def SP_REDIRECT():
    """Return address = wherever this app is actually being served. SPOTIFY_REDIRECT_URI is deliberately ignored."""
    explicit = _sp_config().get("redirect_uri") or os.environ.get("MASHUPAI_SPOTIFY_REDIRECT_URI")
    if explicit:
        return explicit
    return request.host_url.rstrip("/").replace("://localhost", "://127.0.0.1") + "/auth/spotify/callback"


SP_SCOPE = "user-library-read playlist-read-private playlist-read-collaborative user-read-private"


def sp_api(path, params=None):
    tok = session.get("sp_token")
    if not tok:
        raise PermissionError("not logged in")
    url = "https://api.spotify.com/v1" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


@app.get("/api/spotify/status")
def sp_status():
    return jsonify({"configured": bool(SP_ID()), "logged_in": bool(session.get("sp_token")),
                    "redirect_uri": SP_REDIRECT()})


@app.get("/auth/spotify/login")
def sp_login():
    if not SP_ID():
        return jsonify({"error": "Spotify is not configured: put your Client ID in spotify_config.json (see the README)."}), 501
    verifier = secrets.token_urlsafe(64)
    session["sp_verifier"] = verifier
    session["sp_state"] = secrets.token_urlsafe(16)
    session["sp_redirect"] = SP_REDIRECT()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = urllib.parse.urlencode({"client_id": SP_ID(), "response_type": "code", "redirect_uri": session["sp_redirect"],
                                "scope": SP_SCOPE, "state": session["sp_state"],
                                "code_challenge_method": "S256", "code_challenge": challenge})
    return redirect("https://accounts.spotify.com/authorize?" + q)


@app.get("/auth/spotify/callback")
def sp_callback():
    if request.args.get("error"):
        return f"Spotify login was cancelled or refused ({request.args['error']}). Go back to the app and try again.", 400
    if "code" not in request.args:
        return ("This address was opened without a login code from Spotify. Don't open or reload it directly: "
                "go to the app home page and click 'Log in with Spotify'."), 400
    if request.args.get("state") != session.get("sp_state"):
        return ("Login session was lost (the app restarted, or another local app overwrote the cookie). "
                "Go to the app home page and click 'Log in with Spotify' again."), 400
    data = urllib.parse.urlencode({"grant_type": "authorization_code", "code": request.args["code"],
                                   "redirect_uri": session.get("sp_redirect") or SP_REDIRECT(), "client_id": SP_ID(),
                                   "code_verifier": session.get("sp_verifier", "")}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=data,
                                 headers={"content-type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            session["sp_token"] = json.loads(r.read())["access_token"]
    except Exception as e:
        return f"Spotify token exchange failed: {e}", 400
    return redirect("/")


@app.get("/auth/spotify/logout")
def sp_logout():
    session.pop("sp_token", None)
    return redirect("/")


def match_pick(title, artist):
    """Where is the audio for a Spotify song? library (analysed) > linked folder > missing."""
    q = (fold.title_tokens(title), fold.tokens((artist or "").split(",")[0]))
    best, best_t = 0.0, None
    for t in LIB.values():
        for al in t.get("aliases", []):      # files the user explicitly linked to this song
            if (fold.title_tokens(al["title"]), fold.tokens(al.get("artist", "").split(",")[0])) == q:
                return {"status": "library", "local_id": t["id"], "score": 1.0}
        ttl, art = display(t)
        sc = fold.score(title, artist, fold.title_tokens(ttl), art, set(fold.tokens(f"{ttl} {art} {t['name']}")))
        if sc > best:
            best, best_t = sc, t
    hit = FOLDER.match(title, artist)
    fs = hit[0][0] if hit else 0.0
    if best >= 0.75 and best >= fs:
        return {"status": "library", "local_id": best_t["id"], "score": best}
    if hit:
        return {"status": "folder", "folder_id": hit[0][1]["id"], "file": os.path.basename(hit[0][1]["path"]), "score": fs}
    return {"status": "missing", "score": best}


def _sp_error(e):
    """Turn a Spotify failure into a message a person can act on."""
    if isinstance(e, PermissionError):
        return jsonify({"error": "not logged in"}), 401
    if isinstance(e, urllib.error.HTTPError):
        if e.code == 403:
            return jsonify({"error": "Spotify refused (403). Since Feb 2026 apps in development mode can only read songs from "
                                     "playlists you OWN or collaborate on (not Spotify-made or followed ones), and the app owner "
                                     "needs Spotify Premium. Pick one of your own playlists or Liked Songs."}), 403
        if e.code == 429:
            return jsonify({"error": "Spotify says too many requests; wait a minute and retry."}), 429
        return jsonify({"error": f"Spotify API error {e.code}"}), 502
    return jsonify({"error": f"Spotify API error: {e}"}), 502


@app.get("/api/spotify/playlists")
def sp_playlists():
    try:
        me = sp_api("/me")
        d = sp_api("/me/playlists", {"limit": 50})
    except Exception as e:
        return _sp_error(e)
    out = [{"id": "liked", "name": "Liked Songs", "tracks": None, "readable": True}]
    for pl in d.get("items", []):
        mine = (pl.get("owner") or {}).get("id") == me.get("id") or bool(pl.get("collaborative"))
        cnt = (pl.get("items") or pl.get("tracks") or {}).get("total")   # field was renamed tracks -> items
        out.append({"id": pl["id"], "name": pl["name"], "tracks": cnt, "readable": mine})
    return jsonify(out)


def _track_of(entry):
    """Playlist entries changed shape: new = entry['item'], old = entry['track'] (now sometimes just a boolean)."""
    for k in ("item", "track"):
        v = entry.get(k)
        if isinstance(v, dict):
            return v
    return {}


@app.get("/api/spotify/playlist/<pid>")
def sp_playlist(pid):
    entries, offset = [], 0
    try:
        while offset < 500:                                  # up to 500 songs
            if pid == "liked":
                d = sp_api("/me/tracks", {"limit": 50, "offset": offset})
                page = [{"item": it.get("track")} for it in d.get("items", [])]
            else:
                d = sp_api(f"/playlists/{pid}/items", {"limit": 100, "offset": offset})
                page = d.get("items", [])
            entries += page
            if len(page) < (50 if pid == "liked" else 100):
                break
            offset += len(page)
    except Exception as e:
        return _sp_error(e)
    out = []
    for it in entries:
        tr = _track_of(it)
        if not tr.get("name"):
            continue
        title, artist = tr.get("name", ""), ", ".join(a["name"] for a in tr.get("artists", []))
        out.append({"title": title, "artist": artist, "isrc": (tr.get("external_ids") or {}).get("isrc"),
                    "duration": (tr.get("duration_ms") or 0) / 1000, **match_pick(title, artist)})
    return jsonify(out)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


if __name__ == "__main__":
    load_library()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
