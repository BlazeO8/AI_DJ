"""Linked music folder: scan, tag-read, and fuzzy-match Spotify picks to local files.

Nothing here modifies or copies the user's files; the index only stores paths + tags.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aiff", ".aif"}
MAX_FILES = 30000

# words that carry no identity ("Remastered 2011", "Official Audio", "feat.")
STOP = {"feat", "ft", "featuring", "with", "remastered", "remaster", "version", "official", "audio", "video",
        "lyrics", "lyric", "hd", "hq", "original", "from", "the", "a", "an", "and", "of", "by", "mono", "stereo"}
# words that mean "a different recording" if the file has them and the Spotify title doesn't
VERSION_WORDS = {"remix", "live", "instrumental", "karaoke", "cover", "acoustic", "sped", "slowed", "reverb",
                 "nightcore", "bootleg", "mashup", "demo", "tribute"}


def tokens(s):
    return [t for t in re.findall(r"\w+", (s or "").casefold()) if t not in STOP]


def title_tokens(s):
    t = tokens(s)
    if len(t) > 1:  # drop years such as "remastered 2011"
        t = [x for x in t if not re.fullmatch(r"(19|20)\d\d", x)] or t
    return t


def read_tags(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title,artist",
                              "-of", "json", str(path)], capture_output=True, text=True, timeout=20).stdout
        t = json.loads(out).get("format", {}).get("tags", {})
        return {k.lower(): v for k, v in t.items()}
    except Exception:
        return {}


def guess_from_name(stem):
    """'Artist - Title' file names; otherwise the whole stem is the title."""
    stem = re.sub(r"^\s*\d{1,3}[\s.\-_)]+(?=\D)", "", stem)  # leading track numbers
    if " - " in stem:
        a, t = stem.split(" - ", 1)
        return t.strip(), a.strip()
    return stem.strip(), ""


def score(q_title, q_artist, cand_title, cand_artist, cand_all):
    """0..1 how likely the candidate file is the Spotify song. cand_* are token lists / sets."""
    T = title_tokens(q_title)
    if not T:
        return 0.0
    A = tokens((q_artist or "").split(",")[0])
    C = set(cand_all)
    cov_t = sum(1 for x in set(T) if x in C) / len(set(T))
    need = 1.0 if len(set(T)) <= 3 else 0.8
    if cov_t < need:
        return 0.0
    cov_a = (sum(1 for x in set(A) if x in C) / len(set(A))) if A else 1.0
    CT = set(cand_title) or set(cand_all)
    tight = len(set(T) & CT) / max(1, len(CT))
    penalty = 0.3 if (CT & VERSION_WORDS) - set(T) else 0.0
    return round(0.55 * cov_t + 0.2 * cov_a + 0.25 * tight - penalty, 3)


class FolderIndex:
    def __init__(self, data_dir):
        self.data = Path(data_dir)
        self.cache_file = self.data / "folder_cache.json"
        self.settings_file = self.data / "settings.json"
        self.path = None
        self.items = []          # dicts: id, path, title, artist, stem
        self.tok = {}            # token -> list of item indexes
        self.state = {"scanning": False, "scanned": 0, "total": 0, "error": None}
        self._lock = threading.Lock()
        try:
            p = json.loads(self.settings_file.read_text()).get("folder")
            if p and Path(p).is_dir():
                self.set(p)
        except Exception:
            pass

    # ---- configuration
    def set(self, path):
        p = Path(path).expanduser()
        if not p.is_dir():
            raise ValueError("That folder doesn't exist.")
        self.path = str(p.resolve())
        self.settings_file.write_text(json.dumps({"folder": self.path}))
        threading.Thread(target=self._scan, args=(self.path,), daemon=True).start()

    def clear(self):
        self.path, self.items, self.tok = None, [], {}
        self.state = {"scanning": False, "scanned": 0, "total": 0, "error": None}
        self.settings_file.write_text(json.dumps({"folder": None}))

    # ---- scanning
    def _scan(self, root):
        st = {"scanning": True, "scanned": 0, "total": 0, "error": None}
        self.state = st
        try:
            files = []
            for dp, dns, fns in os.walk(root):
                dns[:] = [d for d in dns if not d.startswith((".", "$")) and d.lower() not in ("node_modules", "windows", "program files")]
                for fn in fns:
                    if Path(fn).suffix.lower() in AUDIO_EXT and not fn.startswith("."):
                        files.append(os.path.join(dp, fn))
                        if len(files) >= MAX_FILES:
                            break
                if len(files) >= MAX_FILES:
                    break
            st["total"] = len(files)
            try:
                cache = json.loads(self.cache_file.read_text())
            except Exception:
                cache = {}
            new_cache = {}

            def one(fp):
                try:
                    stt = os.stat(fp)
                    c = cache.get(fp)
                    if c and c[0] == stt.st_mtime_ns and c[1] == stt.st_size:
                        title, artist = c[2], c[3]
                    else:
                        tg = read_tags(fp)
                        title, artist = tg.get("title", ""), tg.get("artist", "")
                        if not title:
                            gt, ga = guess_from_name(Path(fp).stem)
                            title, artist = gt, artist or ga
                    new_cache[fp] = [stt.st_mtime_ns, stt.st_size, title, artist]
                    return {"id": hashlib.sha1(fp.encode()).hexdigest()[:12], "path": fp, "title": title,
                            "artist": artist, "stem": Path(fp).stem}
                except OSError:
                    return None
                finally:
                    st["scanned"] += 1

            with ThreadPoolExecutor(8) as ex:
                items = [x for x in ex.map(one, files) if x]
            if root != self.path:      # a newer folder was chosen meanwhile
                return
            items.sort(key=lambda x: (x["artist"].casefold(), x["title"].casefold()))
            tok = {}
            for i, it in enumerate(items):
                it["_title_tokens"] = title_tokens(it["title"] or it["stem"])
                it["_all"] = set(tokens(f"{it['title']} {it['artist']} {it['stem']}"))
                for t in it["_all"]:
                    tok.setdefault(t, []).append(i)
            with self._lock:
                self.items, self.tok = items, tok
            try:
                self.cache_file.write_text(json.dumps(new_cache))
            except OSError:
                pass
        except Exception as e:
            st["error"] = str(e)
        finally:
            st["scanning"] = False

    # ---- matching
    def match(self, title, artist, limit=1):
        T = list(dict.fromkeys(title_tokens(title)))
        if not T or not self.items:
            return []
        lists = [self.tok.get(t, []) for t in T]
        if all(lists):
            cand = set(lists[0]).intersection(*map(set, lists[1:]))
        elif len(T) >= 4:
            rare = sorted((l for l in lists if l), key=len)[:2]
            cand = set().union(*map(set, rare)) if rare else set()
        else:
            cand = set()
        out = []
        for i in cand:
            it = self.items[i]
            s = score(title, artist, it["_title_tokens"], it["artist"], it["_all"])
            if s >= 0.75:
                out.append((s, it))
        out.sort(key=lambda x: -x[0])
        return out[:limit]

    def get(self, item_id):
        return next((it for it in self.items if it["id"] == item_id), None)

    def public_state(self):
        return {"path": self.path, "count": len(self.items), **self.state}

    def listing(self, q="", limit=1000):
        q = (q or "").casefold()
        rows = [it for it in self.items if not q or q in f"{it['title']} {it['artist']} {it['stem']}".casefold()]
        return [{"id": it["id"], "title": it["title"] or it["stem"], "artist": it["artist"], "file": os.path.basename(it["path"])}
                for it in rows[:limit]], len(rows)


# ---- folder picker support
def shortcuts():
    home = Path.home()
    out = []
    for name in ("Music", "Downloads", "Desktop", "Documents"):
        p = home / name
        if p.is_dir():
            out.append({"name": name, "path": str(p)})
    if not out:
        out.append({"name": "Home", "path": str(home)})
    return out


def drives():
    if os.name != "nt":
        return [{"name": "/", "path": "/"}]
    return [{"name": f"{c}:", "path": f"{c}:\\"} for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]


def list_dirs(path):
    p = Path(path).expanduser() if path else Path.home()
    if not p.is_dir():
        raise ValueError("Not a folder")
    p = p.resolve()
    dirs, n_audio = [], 0
    try:
        for e in os.scandir(p):
            try:
                if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$")):
                    dirs.append(e.name)
                elif e.is_file() and Path(e.name).suffix.lower() in AUDIO_EXT:
                    n_audio += 1
            except OSError:
                pass
    except PermissionError:
        raise ValueError("No permission to open this folder")
    dirs.sort(key=str.casefold)
    parent = str(p.parent) if p.parent != p else None
    return {"path": str(p), "parent": parent, "dirs": dirs, "audio_files": n_audio,
            "shortcuts": shortcuts(), "drives": drives()}
