"""Turn the user's free-text mashup requirements into planner parameters.

Uses Claude when ANTHROPIC_API_KEY is set; otherwise (or on any failure) falls back to
keyword rules so the app always works offline.
"""
import json
import os
import re
import urllib.request

SCHEMA_HELP = """Return ONLY a JSON object with any of these optional keys (omit what the request doesn't mention):
creativity: "clean" | "creative" | "wild"   (clean = plain blends; creative = hook repeats, layered mashup moments, drops;
                                              wild = as much as possible: stutters, risers, layers everywhere, surprising moves)
hook_repeat: boolean                       (repeat each song's hook before moving on)
layering: boolean                          (put one song's vocal/lead on top of another's groove)
fx: boolean                                (risers, drops, stutter rolls, echo-outs)
start_with: integer                        (index, from the song list, of the song to open with)
end_with: integer                          (index of the song to finish with)
style: "quick" | "blend" | "long"          (transition length feel)
order: "auto" | "keep"                     (keep = use the order given)
energy: "flat" | "build" | "drop"          (build = low->high energy, drop = high->low)
target_bpm: number                         (only if the user names a tempo)
total_seconds: number                      (only if the user names a length)
transition_bars: integer 1-32              (only if the user names bars)
max_tempo_change: number 0.02-0.25         (fraction; small if they want to keep original tempo)
max_pitch_shift: integer 0-6               (semitones; 0 if they don't want pitch changes)
key_match: boolean                         (false if they don't want harmonic matching)
The user may write loosely ("make it blow my mind", "something that could actually happen at a festival"). Infer
creativity and the other fields from the intent; never invent numbers they did not give."""


def _clean(d, n_tracks=None):
    out = {}
    if d.get("creativity") in ("clean", "creative", "wild"):
        out["creativity"] = d["creativity"]
    for k in ("hook_repeat", "layering", "fx", "key_match"):
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    for k in ("start_with", "end_with"):
        v = d.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and n_tracks and 0 <= v < n_tracks:
            out[k] = v
    if d.get("style") in ("quick", "blend", "long"):
        out["style"] = d["style"]
    if d.get("order") in ("auto", "keep"):
        out["order"] = d["order"]
    if d.get("energy") in ("flat", "build", "drop"):
        out["energy"] = d["energy"]
    for k, lo, hi in (("target_bpm", 60, 200), ("total_seconds", 20, 7200), ("transition_bars", 1, 32),
                      ("max_tempo_change", 0.02, 0.25), ("max_pitch_shift", 0, 6)):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi:
            out[k] = int(v) if k in ("transition_bars", "max_pitch_shift") else float(v)
    return out


def _find_track(phrase, names):
    """Index of the song whose name best overlaps `phrase` (None if nothing clearly matches)."""
    want = set(re.findall(r"\w+", phrase.lower())) - {"the", "a", "an", "song", "track", "with", "and", "then", "to"}
    best, bi = 0.0, None
    for i, nm in enumerate(names):
        have = set(re.findall(r"\w+", nm.lower()))
        if not have or not want:
            continue
        sc = len(want & have) / len(have)
        if sc > best:
            best, bi = sc, i
    return bi if best >= 0.5 else None


def parse_rules(text, names=None):
    t = text.lower()
    d = {}
    if re.search(r"mind[- ]?blow|blows? (my|your|the) mind|blow (my|your) mind|insane|crazy|wild|epic|unexpected|surpris|experiment|"
                 r"never (heard|been)|out of the box|next level|go all (in|out)|banger|fire\b|hype|festival|unique|mad\b|extreme", t):
        d["creativity"] = "wild"
    elif re.search(r"creative|interesting|something (special|different|new)|remix|professional|pro dj|like a dj|show ?stopp", t):
        d["creativity"] = "creative"
    if re.search(r"\b(clean|simple|plain|basic|just blend|subtle|natural|straightforward)\b", t):
        d["creativity"] = "clean"
    if re.search(r"repeat(ed|ing)? (the |each |every )?(hook|chorus|drop|part)|loop(ing)? (the |each )?(hook|chorus|drop)|hook (again|twice)|replay", t):
        d["hook_repeat"] = True
    if re.search(r"(don'?t|do not|no|without) (repeat|loop)", t):
        d["hook_repeat"] = False
    if re.search(r"layer|stack|vocals? (over|on top)|on top of|acapella|over each other", t):
        d["layering"] = True
    if re.search(r"(no|don'?t|without|do not) (layer|layering|stack)", t):
        d["layering"] = False
    if re.search(r"(no|don'?t|without|do not) (use )?(effects|fx|risers?|drops?|stutter)", t):
        d["fx"] = False
    elif re.search(r"riser|drop|stutter|echo|effects|fx\b", t):
        d["fx"] = True
    if names:
        m = re.search(r"(?:start|begin|open|kick off)\w*(?: it)? (?:with|on|from) (?:the )?(.+?)(?:[,.;]| and | then | end|$)", t)
        if m and (i := _find_track(m.group(1), names)) is not None:
            d["start_with"] = i
        m = re.search(r"(?:end|finish|close|outro)\w*(?: it)? (?:with|on|at) (?:the )?(.+?)(?:[,.;]| and | then |$)", t)
        if m and (i := _find_track(m.group(1), names)) is not None:
            d["end_with"] = i
    if re.search(r"\b(quick|fast|short|hard cut|punchy|abrupt|snappy)\b", t):
        d["style"] = "quick"
    elif re.search(r"\b(long|smooth|gradual|slow blend|seamless|extended|silky)\b", t):
        d["style"] = "long"
    if re.search(r"\b(build|rising|warm[- ]?up|ramp|climb)\w*", t):
        d["energy"] = "build"
    elif re.search(r"\b(wind[- ]?down|cool[- ]?down|come down|chill out)\b", t):
        d["energy"] = "drop"
    if re.search(r"(keep|same|this|given|my) order|in order|don'?t reorder|do not reorder", t):
        d["order"] = "keep"
    m = re.search(r"(\d{2,3})(?:\.\d+)?\s*bpm", t)
    if m:
        d["target_bpm"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|\s)?\s*(?:min|minute)s?\b", t)
    if m:
        d["total_seconds"] = float(m.group(1)) * 60
    else:
        m = re.search(r"(\d+)\s*(?:sec|seconds)\b", t)
        if m:
            d["total_seconds"] = float(m.group(1))
    m = re.search(r"(\d+)\s*bars?\b", t)
    if m:
        d["transition_bars"] = int(m.group(1))
    if re.search(r"(keep|preserve|don'?t change|no change to) (the )?(original )?(tempo|speed)", t):
        d["max_tempo_change"] = 0.04
    if re.search(r"no pitch|don'?t (pitch|transpose)|keep (the )?(original )?key|no key (shift|change)", t):
        d["max_pitch_shift"] = 0
    if re.search(r"ignore (the )?key|no harmonic|don'?t (match|care about) (the )?key", t):
        d["key_match"] = False
    return _clean(d, len(names) if names else None)


def parse_llm(text, api_key, songs=None, model="claude-sonnet-5-5", timeout=25):
    listing = ""
    if songs:
        listing = "\n\nSongs (index: name, BPM, key):\n" + "\n".join(f"{i}: {s['name']}, {s['bpm']:.0f} BPM, {s['key']}" for i, s in enumerate(songs))
    body = {
        "model": model, "max_tokens": 400,
        "system": "You convert a DJ's plain-language request for a mashup into planner parameters. " + SCHEMA_HELP + listing,
        "messages": [{"role": "user", "content": text}],
    }
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.loads(r.read())
    txt = "".join(b.get("text", "") for b in reply.get("content", []))
    m = re.search(r"\{.*\}", txt, re.S)
    return _clean(json.loads(m.group(0)), len(songs) if songs else None) if m else {}


def parse_requirements(text, songs=None):
    """Returns (params, source) where source is 'llm' or 'rules'.  songs: [{name, bpm, key}] in queue order."""
    text = (text or "").strip()
    if not text:
        return {}, "none"
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        try:
            return parse_llm(text, key, songs), "llm"
        except Exception:
            pass
    return parse_rules(text, [s["name"] for s in songs] if songs else None), "rules"


def choose_hooks_llm(plan, text, api_key, model="claude-sonnet-5-5", timeout=30):
    """Let Claude review the detected structure (per-section length, level, repetition) and pick each song's hook.
    Returns {track_id: start_bar} using only section starts that exist; {} if anything is off."""
    songs = []
    for it in plan["items"]:
        secs = [f"bar {s['start'] + 1}, {s['bars']} bars, {s['label']}, level {s['energy']:.2f}, hook-score {s['hook_score']:.2f}" for s in it["sections"]]
        songs.append({"name": it["name"], "bpm": round(it["orig_bpm"]), "sections": secs, "ai_pick_bar": (it["hook_bar"] or 0) + 1})
    body = {"model": model, "max_tokens": 300,
            "system": ("You are a DJ choosing the hook (the most recognisable, high-energy chorus/drop section) of each song for a mashup. "
                       "You only see a structural summary, not audio, so prefer sections that are loud, full (hook-score high), repeated, and "
                       "not an intro, outro or break. Reply ONLY with JSON: {\"hooks\": {\"<song index>\": <bar number of a listed section start>}}. "
                       "Keep the AI's pick unless another section is clearly better."),
            "messages": [{"role": "user", "content": json.dumps({"request": text, "songs": songs})}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.loads(r.read())
    m = re.search(r"\{.*\}", "".join(b.get("text", "") for b in reply.get("content", [])), re.S)
    out = {}
    for k, v in (json.loads(m.group(0)).get("hooks", {}) if m else {}).items():
        try:
            it = plan["items"][int(k)]
            bar0 = int(v) - 1
        except (ValueError, IndexError, TypeError):
            continue
        if any(s["start"] == bar0 and s["label"] not in ("intro", "outro") for s in it["sections"]):
            out[it["track_id"]] = bar0
    return out
