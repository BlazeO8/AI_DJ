"""Arrangement director: decides what a pro DJ would do with the songs.

For every song it finds the structure (intro / verse / hook / break / outro on an 8-bar phrase grid),
then builds an arrangement of clips on one beat grid:

  blend  - the next song fades in under the end of the last one, bass swaps on a beat
  layer  - the hook repeats; the second time the next song's vocal/lead rides on top of the groove,
           then the bass swaps over to it (the classic "mashup" moment)
  drop   - riser, a beat of air, impact, and the next song's hook hits on the downbeat

Songs keep their own tempo wherever possible: tempo only changes gradually inside overlaps, and
songs too far apart in tempo are joined with a drop instead of being stretched.
"""
import numpy as np

from mixer import STYLE_BARS, camelot_distance, pair_score, shifted_camelot

PHRASE = 8
CREATIVITY = ("clean", "creative", "wild")
MOVE_NAMES = {"blend": "Blend", "layer": "Hook layer", "drop": "Drop"}


# ---------------------------------------------------------------- structure
def _eff(arr, m):
    a = np.asarray(arr, dtype=float)
    if m == 2.0:
        return np.repeat(a, 2, axis=0)
    if m == 0.5:
        n = len(a) // 2
        return a[: 2 * n].reshape(n, 2, *a.shape[1:]).mean(1) if n else a[:0]
    return a


def _segment(F, d_tot, min_len=4, half=4):
    """Free segmentation: boundaries where the music actually changes (checkerboard novelty on a bar
    self-similarity matrix plus level steps), not on a fixed 8-bar grid."""
    n = len(F)
    k = np.ones(3) / 3
    Fs = np.stack([np.convolve(np.pad(F[:, c], 1, mode="edge"), k, mode="valid") for c in range(F.shape[1])], axis=1)
    D = np.linalg.norm(Fs[:, None] - Fs[None], axis=2)   # distances: robust to one odd section (e.g. a breakdown)
    S = -D / (np.median(D) + 1e-9)
    nov = np.zeros(n)
    for i in range(half, n - half + 1):
        a, b = S[i - half:i, i - half:i].mean(), S[i:i + half, i:i + half].mean()
        c = S[i - half:i, i:i + half].mean()
        nov[i] = (a + b) / 2 - c
        nov[i] += 0.3 * abs(d_tot[i:i + half].mean() - d_tot[i - half:i].mean()) / 6.0
    cand = [i for i in range(min_len, n - min_len + 1) if nov[i] == nov[max(0, i - 2):i + 3].max() and nov[i] > 0]
    thr = nov[nov > 0].mean() if (nov > 0).sum() > 3 else 0
    cand = sorted([i for i in cand if nov[i] >= thr], key=lambda i: -nov[i])
    bounds = []
    for i in cand:
        if all(abs(i - b) >= min_len for b in bounds):
            bounds.append(i)
    bounds = [0] + sorted(bounds) + [n]
    for _ in range(2):   # long stretches are probably two sections: split at their best internal change if there is one
        out = [bounds[0]]
        for a, b in zip(bounds[:-1], bounds[1:]):
            if b - a > 16:
                inner = range(a + min_len, b - min_len + 1)
                i = max(inner, key=lambda x: nov[x])
                if nov[i] >= 0.4 * thr:
                    out.append(i)
            out.append(b)
        bounds = out
    return bounds


def structure(an, m=1.0):
    """Structure of a track in effective bars: sections of natural length, labels, the hook and runner-ups."""
    E = _eff(an["bar_energy"], m)
    B = _eff(an["bar_bands"], m)
    C = _eff(an["bar_chroma"], m)
    SP = _eff(an["bar_spec"], m) if an.get("bar_spec") else None
    VB = _eff(an["vocal_bars"], m) if an.get("vocal_bars") and len(an["vocal_bars"]) == len(an["bar_energy"]) else None
    n = len(E)
    if VB is not None and len(VB) != n:
        VB = None
    if n < 8 or len(B) != n:
        return {"bars": n, "phrases": [], "hook": None, "hook_block": None, "offset": 0, "candidates": []}
    en = E / (np.percentile(E, 95) + 1e-9)
    d_bar = 20 * np.log10(B.sum(1) + 1e-6)
    parts = [(np.log1p(30 * B) - np.log1p(30 * B).mean(0)) / (np.log1p(30 * B).std(0) + 1e-6)]
    if SP is not None:
        parts.append((SP - SP.mean(0)) / (SP.std(0) + 1e-6))
    parts.append(0.6 * (C - C.mean(0)) / (C.std(0) + 1e-6))
    if VB is not None:   # sections change where the singing starts or stops
        parts.append(1.2 * ((VB - VB.mean()) / (VB.std() + 1e-6))[:, None])
    F = np.concatenate(parts, axis=1)
    bounds = _segment(F, d_bar)
    P = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        sl = slice(a, b)
        feat = [C[sl].mean(0)]
        if SP is not None:
            feat.append((SP[sl].mean(0) - SP.mean(0)) / 6.0)
        P.append({"start": a, "bars": b - a, "energy": float(en[sl].mean()), "low": float(B[sl, 0].mean()),
                  "vec": np.concatenate(feat)})
    np_ = len(P)
    lows = np.array([p_["low"] for p_ in P])
    beat = lows > 0.45 * np.median(lows)
    Bp = np.array([B[p_["start"]:p_["start"] + p_["bars"]].mean(0) for p_ in P])
    d_tot = 20 * np.log10(Bp.sum(1) + 1e-6)
    d_up = 20 * np.log10(Bp[:, 1:].sum(1) + 1e-6)
    if VB is not None:   # real vocal level from the separated vocal stem
        d_voc = np.array([VB[p_["start"]:p_["start"] + p_["bars"]].mean() for p_ in P])
    elif SP is not None:   # vocal/lead region 400-3200 Hz relative to the rest
        Sp = np.array([SP[p_["start"]:p_["start"] + p_["bars"]].mean(0) for p_ in P])
        d_voc = Sp[:, 3:6].mean(1) - Sp.mean(1)
    else:
        d_voc = d_up - d_tot
    zs = lambda v: (v - v[beat].mean()) / (v[beat].std() + 1e-6) if beat.sum() > 1 else v * 0
    inten = 0.4 * zs(d_tot) + 0.35 * zs(d_up) + 0.25 * zs(d_voc)
    ec = np.array([p_["energy"] for p_ in P])
    ec = (ec - ec.min()) / (ec.max() - ec.min() + 1e-9)
    V = np.array([p_["vec"] for p_ in P])
    V = V - V.mean(0)
    V = V / (np.linalg.norm(V, axis=1, keepdims=True) + 1e-9)
    S = V @ V.T
    rep = np.zeros(np_)
    for i in range(np_):
        sims = [S[i, j] for j in range(np_) if abs(i - j) > 1]
        rep[i] = np.mean(sorted(sims)[-2:]) if len(sims) >= 2 else 0.0
    rep = (rep - rep.min()) / (rep.max() - rep.min() + 1e-9)
    labels = ["verse"] * np_
    i = 0
    while i < np_ - 1 and (not beat[i] or ec[i] < 0.35):
        labels[i] = "intro"
        i += 1
    j = np_ - 1
    while j > i and (ec[j] < 0.35 or not beat[j]):
        labels[j] = "outro"
        j -= 1
    for k in range(i, j + 1):
        if beat[k] and inten[k] >= 0.25:
            labels[k] = "hook"
        elif not beat[k] or lows[k] < 0.4 * np.median(lows):
            labels[k] = "break"
    ir = (inten - inten[beat].min()) / (inten[beat].max() - inten[beat].min() + 1e-9) if beat.any() else inten
    centre = np.array([(p_["start"] + p_["bars"] / 2) / n for p_ in P])
    prior = np.where((centre < 0.08) | (centre > 0.92), 0.85, 1.0)
    score = np.where(beat, (0.6 * ir + 0.4 * rep) * prior, -1.0)
    for k, lab in enumerate(labels):
        if lab in ("intro", "break", "outro"):
            score[k] = -1.0
    # a hook block: a good section plus directly following hook sections, up to 24 bars
    blocks = []
    for k in range(np_):
        if score[k] < 0:
            continue
        end, tot, sc_sum = k, P[k]["bars"], score[k] * P[k]["bars"]
        while end + 1 < np_ and labels[end + 1] == "hook" and score[end + 1] > 0 and tot + P[end + 1]["bars"] <= 24:
            end += 1
            tot += P[end]["bars"]
            sc_sum += score[end] * P[end]["bars"]
        length_bonus = 1.0 if tot >= 8 else 0.85
        blocks.append((k, end, sc_sum / tot * length_bonus))
    hook, hook_end, cands = None, None, []
    if blocks:
        top = max(b[2] for b in blocks)
        good = [b for b in blocks if b[2] >= 0.93 * top]
        hook, hook_end = good[0][0], good[0][1]
        for k, e_, sc in sorted(blocks, key=lambda b: -b[2]):
            if all(abs(k - c) > 1 for c in cands):
                cands.append(k)
            if len(cands) >= 3:
                break
        if hook not in cands:
            cands = [hook] + cands[:2]
    for p_, lab, sc, rp in zip(P, labels, score, rep):
        p_["label"], p_["hook_score"], p_["repeat"] = lab, float(sc), float(rp)
        del p_["vec"]
    return {"bars": n, "phrases": P, "hook": hook, "hook_block": hook_end, "offset": 0, "candidates": cands,
            "vocal": VB.tolist() if VB is not None else None}


def _vocal_snap(V, bar):
    """Move an entry point so it doesn't cut a sung line: if singing is already under way at `bar`, start where
    that phrase began (up to 4 bars earlier); if the hook starts with a gap, enter where the voice does."""
    if V is None or bar <= 0 or bar >= len(V):
        return bar
    hi, lo = 0.45, 0.2
    if V[bar] > hi and V[bar - 1] > hi:
        for k in range(1, 5):
            if bar - k < 0:
                break
            if V[bar - k] < lo:
                return bar - k + 1
        return bar
    if V[bar] < lo:
        for k in range(1, 5):
            if bar + k < len(V) and V[bar + k] > hi:
                return bar + k
    return bar


def _chain_mult(bpm, ref):
    return min((1.0, 2.0, 0.5), key=lambda m: abs(np.log(bpm * m / ref)) + (5 if not 60 <= bpm * m <= 200 else 0))


KEY_TRUST = 0.12          # below this the key detector is basically guessing (modal / dense / non-Western harmony)


def _trusted(an):
    return float(an["key"].get("confidence", 1.0)) >= KEY_TRUST


def _link_cost(a, b, max_shift):
    r = min(abs(np.log(b["bpm"] * m / a["bpm"])) for m in (1.0, 2.0, 0.5))
    if not (_trusted(a) and _trusted(b)):
        return r / 0.08                       # unknown keys: judge by tempo only, never pay for a pitch shift
    kd = min(camelot_distance(shifted_camelot(b["key"], s), a["key"]["camelot"]) + 0.6 * abs(s)
             for s in range(-max_shift, max_shift + 1))
    return r / 0.08 + 0.6 * kd


def _best_order(tracks, first, max_shift):
    """Cheapest path through all songs (tempo steps and key distance), starting at `first`."""
    from itertools import permutations
    n = len(tracks)
    an = [t["analysis"] for t in tracks]
    cost = [[_link_cost(an[i], an[j], max_shift) if i != j else 0 for j in range(n)] for i in range(n)]
    rest = [i for i in range(n) if i != first]
    if len(rest) <= 7:
        best = min(permutations(rest), key=lambda pm: sum(cost[a][b] for a, b in zip((first,) + pm, pm)))
        return [first] + list(best)
    order, left = [first], rest
    while left:
        nxt = min(left, key=lambda j: cost[order[-1]][j])
        order.append(nxt)
        left.remove(nxt)
    return order


def plan_arrangement(tracks, params=None):
    """tracks: [{id, name, analysis}].  Returns a plan dict consumed by mixer.render_plan()."""
    p = {"creativity": "creative", "style": "blend", "order": "auto", "energy": "flat", "target_bpm": None,
         "total_seconds": None, "max_tempo_change": 0.12, "max_pitch_shift": 3, "transition_bars": None,
         "key_match": True, "hook_repeat": None, "layering": None, "fx": None, "start_with": None,
         "end_with": None, "overrides": None, "use_stems": None}
    p.update({k: v for k, v in (params or {}).items() if v is not None})
    if len(tracks) < 2:
        raise ValueError("need at least two tracks")
    cre = p["creativity"] if p["creativity"] in CREATIVITY else "creative"
    cap = float(p["max_tempo_change"])
    use_fx = (cre != "clean") if p["fx"] is None else bool(p["fx"])
    use_layer = (cre != "clean") if p["layering"] is None else bool(p["layering"])
    notes, warnings = [], []

    # ---- order
    n = len(tracks)
    order = list(range(n))

    def mean_energy(t):
        e = t["analysis"]["bar_energy"]
        return float(np.mean(e)) if e else 0.0

    if p["order"] == "auto":
        if p["energy"] in ("build", "drop"):
            order.sort(key=lambda i: mean_energy(tracks[i]), reverse=(p["energy"] == "drop"))
            notes.append("Songs ordered by energy " + ("rising" if p["energy"] == "build" else "falling") + ".")
        else:
            first = p["start_with"] if isinstance(p["start_with"], int) and 0 <= p["start_with"] < n else 0
            order = _best_order(tracks, first, p["max_pitch_shift"] if p["key_match"] else 0)
            notes.append("Songs ordered so each one follows a song close in tempo and key.")
    for key, front in (("start_with", True), ("end_with", False)):
        v = p[key]
        if isinstance(v, int) and 0 <= v < n and v in order:
            order.remove(v)
            order.insert(0 if front else len(order), v)

    # ---- tempo chain (half/double time) and pitch chain
    items = []
    fixed = float(p["target_bpm"]) if p["target_bpm"] else None
    for pos, i in enumerate(order):
        an = tracks[i]["analysis"]
        ref = fixed or (items[-1]["eff_bpm"] if items else an["bpm"])
        m = 1.0 if (pos == 0 and not fixed) else _chain_mult(an["bpm"], ref)
        ref_code = items[-1]["key_after"] if items else an["key"]["camelot"]
        shift, cost = 0, 1e9
        trusted = _trusted(an) and (not items or items[-1]["key_trust"])
        if p["key_match"] and pos > 0 and trusted:
            for s in range(-p["max_pitch_shift"], p["max_pitch_shift"] + 1):
                c = camelot_distance(shifted_camelot(an["key"], s), ref_code) + 0.6 * abs(s)
                if c < cost:
                    cost, shift = c, s
        items.append({"track_id": tracks[i]["id"], "name": tracks[i]["name"], "orig_bpm": an["bpm"],
                      "stems": bool(tracks[i].get("stems")) and p["use_stems"] is not False,
                      "drift_ms": float(an.get("grid_drift_ms", 0.0)),
                      "orig_key": an["key"]["camelot"], "key_trust": _trusted(an) and (not items or items[-1]["key_trust"]), "mult": m, "eff_bpm": an["bpm"] * m,
                      "semitones": shift, "key_after": shifted_camelot(an["key"], shift)})
    structs = [structure(tracks[i]["analysis"], items[k]["mult"]) for k, i in enumerate(order)]
    hook_ov = (p.get("overrides") or {}).get("hooks") or {}
    hook_t = (p.get("overrides") or {}).get("hook_times") or {}
    for k, (it, st) in enumerate(zip(items, structs)):
        an_ = tracks[order[k]]["analysis"]
        want = hook_ov.get(it["track_id"])
        if want is not None:
            idx = next((x for x, ph in enumerate(st["phrases"]) if ph["start"] == want), None)
            if idx is not None:
                st["hook"] = idx
                it["hook_chosen"] = True
        elif isinstance(hook_t.get(it["track_id"]), (int, float)) and st["phrases"]:
            # "merge here": the user pointed at an exact moment (e.g. the 'bar bar bar' chant). Start the hook on the nearest bar.
            t_db0 = an_["first_beat"] + an_["downbeat_index"] * an_["period"]
            bs0 = 4 * an_["period"] / it["mult"]
            last = st["phrases"][-1]
            bar = int(min(max(0, round((float(hook_t[it["track_id"]]) - t_db0) / bs0)), last["start"] + last["bars"] - 1))
            idx = next((x for x, ph in enumerate(st["phrases"]) if ph["start"] <= bar < ph["start"] + ph["bars"]), None)
            if idx is not None:
                ph = st["phrases"][idx]
                if ph["start"] != bar:
                    new_ph = dict(ph, start=bar, bars=ph["start"] + ph["bars"] - bar, label="hook", hook_score=max(ph.get("hook_score", 0), 1.0))
                    ph["bars"] = bar - ph["start"]
                    st["phrases"].insert(idx + 1, new_ph)
                    st["candidates"] = [c + (1 if c > idx else 0) for c in st["candidates"]]
                    idx += 1
                else:
                    ph["label"] = "hook"
                st["hook"] = idx
                it["hook_chosen"] = True
                it["hook_pointed"] = True
        H = st["hook"]
        t_db = an_["first_beat"] + an_["downbeat_index"] * an_["period"]
        bar_s = 4 * an_["period"] / it["mult"]
        it["sections"] = [{"label": ph["label"], "start": ph["start"], "bars": ph["bars"], "energy": round(ph["energy"], 3),
                           "t": round(t_db + ph["start"] * bar_s, 3), "hook_score": round(ph["hook_score"], 3)}
                          for ph in st["phrases"]]
        it["hook_bar"] = st["phrases"][H]["start"] if H is not None else None
        it["hook_candidates"] = [st["phrases"][c]["start"] for c in st["candidates"]]
        it["hook_time"] = round(t_db + it["hook_bar"] * bar_s, 3) if H is not None else None

    # ---- moves
    ov = (p.get("overrides") or {}).get("moves") or []
    moves = []
    layers_used = 0
    for k in range(n - 1):
        A, B = items[k], items[k + 1]
        gap = max(A["eff_bpm"] / B["eff_bpm"], B["eff_bpm"] / A["eff_bpm"])
        can_blend = bool(fixed) or gap <= (1 + cap) ** (1 / 0.6)   # both songs are audible only mid-blend
        can_overlap = bool(fixed) or gap <= (1 + cap) ** 2          # layering holds a shared tempo, so it tolerates more
        kd = camelot_distance(A["key_after"], B["key_after"]) if (_trusted(tracks[order[k]]["analysis"]) and _trusted(tracks[order[k + 1]]["analysis"])) else 0
        hooks = structs[k]["hook"] is not None and structs[k + 1]["hook"] is not None
        steady = max(A["drift_ms"], B["drift_ms"]) <= 40
        can_layer = can_overlap and kd <= 1 and hooks and use_layer and steady
        ea = structs[k]["phrases"][structs[k]["hook"]]["energy"] if structs[k]["hook"] is not None else 1.0
        eb = structs[k + 1]["phrases"][structs[k + 1]["hook"]]["energy"] if structs[k + 1]["hook"] is not None else 1.0
        rise = eb / (ea + 1e-9)
        if not can_blend and not can_layer:
            typ, why = "drop", f"tempos are {100 * (gap - 1):.0f}% apart, too far to blend without stretching, so a drop"
        elif cre == "clean":
            typ, why = "blend", "clean blend"
        elif can_layer and (cre == "wild" or layers_used <= k // 2):
            typ, why = "layer", f"keys fit (Camelot {A['key_after']} to {B['key_after']}), so the hook of the next song goes on top"
        elif use_fx and hooks and rise > 1.15:
            typ, why = "drop", "the next song hits harder, so riser and drop"
        elif cre == "wild" and use_fx and k % 2 == 1 and hooks:
            typ, why = "drop", "drop for variety"
        else:
            typ, why = "blend", "smooth bass-swap blend"
        bars = {"layer": 8, "blend": p["transition_bars"] or STYLE_BARS.get(p["style"], 8), "drop": 0}[typ]
        if k < len(ov) and isinstance(ov[k], dict):
            if ov[k].get("type") in MOVE_NAMES:
                typ = ov[k]["type"]
                why = "your choice"
                bars = {"layer": 8, "blend": bars or 8, "drop": 0}[typ] if typ != "blend" else (bars or 8)
            if isinstance(ov[k].get("bars"), int) and typ != "drop":
                bars = max(1, min(32, ov[k]["bars"]))
        if typ == "layer":
            layers_used += 1
        if (typ == "blend" and not can_blend) or (typ == "layer" and not can_overlap):
            warnings.append(f"'{A['name']}' to '{B['name']}': tempos are {100 * (gap - 1):.0f}% apart; this {typ} stretches both songs a lot")
        if typ == "layer" and kd > 1:
            warnings.append(f"'{A['name']}' and '{B['name']}' are in clashing keys; layering them may sound off")
        if typ == "blend" and use_layer and not steady and cre != "clean":
            why = "one song's tempo drifts a little, so a plain blend instead of a long layer"
        mfx = []
        if use_fx and cre != "clean":
            if typ == "drop":
                mfx = ["reverb"] if cre == "creative" else [("tapestop", "backspin", "reverb")[k % 3]]
            elif typ == "blend" and cre == "wild" and k % 2 == 0:
                mfx = ["sweep"]
        if k < len(ov) and isinstance(ov[k], dict) and isinstance(ov[k].get("fx"), list):
            mfx = [f for f in ov[k]["fx"] if f in ("sweep", "reverb", "tapestop", "backspin")][:2]
        moves.append({"type": typ, "bars": bars, "fx": mfx, "score": pair_score(tracks[order[k]]["analysis"], tracks[order[k + 1]]["analysis"]),
                      "key_distance": kd, "tempo_gap": round(gap, 3), "why": why})

    # ---- excerpts
    if p["total_seconds"]:
        bar_s = 240.0 / float(np.mean([it["eff_bpm"] for it in items]))
        tot_bars = p["total_seconds"] / bar_s
        per = (tot_bars + sum(m["bars"] for m in moves)) / n
        Lt = int(min(96, max(16, round(per))))
    else:
        Lt = 40
    repeat_all = {"clean": False, "creative": False, "wild": True}[cre] if p["hook_repeat"] is None else bool(p["hook_repeat"])
    clips = []
    per_item = []
    for k, it in enumerate(items):
        st = structs[k]
        ph = st["phrases"]
        mv_in = moves[k - 1]["type"] if k > 0 else None
        mv_out = moves[k]["type"] if k < n - 1 else None
        H = st["hook"]
        if H is None:
            nbar = max(4, (st["bars"] // 4) * 4)
            segs = [{"src_bar": 0, "bars": min(nbar, Lt), "kind": "main"}]
            label = "whole song"
        else:
            repeat = bool(mv_out) and ((mv_out == "layer" and use_layer and p["hook_repeat"] is not False) or repeat_all)
            # the hook block: the hook section plus directly following hook sections, up to 24 bars
            Zh, tot = H, ph[H]["bars"]
            while Zh + 1 < len(ph) and ph[Zh + 1]["label"] == "hook" and tot + ph[Zh + 1]["bars"] <= 24:
                Zh += 1
                tot += ph[Zh]["bars"]
            hstart = ph[H]["start"]
            if st.get("vocal"):
                hstart = _vocal_snap(st["vocal"], hstart)
                tot = max(4, tot - (hstart - ph[H]["start"]))
            hlen = min(tot, 24)
            rep_len = min(hlen, 16) if repeat else 0
            start, end = hstart, hstart + hlen
            allowed = ("verse", "hook", "outro") if k == n - 1 else ("verse", "hook")
            # lead-in: music just before the hook (only when we arrive by blend), as much as the budget allows
            if mv_in not in ("layer", "drop"):
                lead = max(4, min(16, Lt - hlen - rep_len))
                start = max(0, hstart - lead)
                if H > 0 and start < ph[H - 1]["start"] and ph[H - 1]["label"] != "intro" and hstart - ph[H - 1]["start"] < lead:
                    start = max(start, ph[H - 1]["start"] - 0)
                # snap the entry to a section start if one is close, so we come in on a real change
                near = [q["start"] for q in ph if abs(q["start"] - start) <= 3 and q["start"] < hstart]
                if near:
                    start = near[0]
            need = 16 if (k == 0 or k == n - 1) else 24     # room for the join in and the join out, plus some solo
            goal = Lt if (p["total_seconds"] or k == n - 1) else need
            j = Zh
            while end - start + rep_len < goal and j + 1 < len(ph) and ph[j + 1]["label"] in allowed:
                j += 1
                end = min(ph[j]["start"] + ph[j]["bars"], start + max(goal, need) - rep_len)
            if end - start + rep_len < need:      # no more suitable sections: just keep playing the song
                end = min(st["bars"], start + need - rep_len)
            segs = [{"src_bar": int(start), "bars": int(end - start), "kind": "main"}]
            if repeat:
                segs.append({"src_bar": int(hstart), "bars": int(rep_len), "kind": "repeat"})
            labs = [q["label"] for q in ph if q["start"] < end and q["start"] + q["bars"] > start]
            label = " + ".join(dict.fromkeys(labs))
        per_item.append({"segs": segs, "label": label})

    # overlap sizes limited by the clips they touch
    for k, mv in enumerate(moves):
        if mv["bars"]:
            lastA = per_item[k]["segs"][-1]["bars"]
            firstB = per_item[k + 1]["segs"][0]["bars"]
            if mv["type"] == "layer" and not (k < len(ov) and isinstance(ov[k], dict) and isinstance(ov[k].get("bars"), int)):
                mv["bars"] = int(min(lastA, firstB, 16))   # the layer lasts as long as the hook it rides on
                if mv["bars"] < 4:
                    mv["type"], mv["why"] = "blend", "the hook is too short to layer over, so a blend"
            mv["bars"] = int(max(1, min(mv["bars"], lastA, firstB)))

    # a song in the middle must have room for both of its joins
    for k in range(1, n - 1):
        body = sum(sg["bars"] for sg in per_item[k]["segs"])
        t_in, t_out = moves[k - 1]["bars"], moves[k]["bars"]
        if t_in + t_out > body - 2:
            moves[k]["bars"] = max(1 if moves[k]["type"] != "drop" else 0, body - 2 - t_in)
            if moves[k]["type"] == "layer" and moves[k]["bars"] < 4:
                moves[k]["type"], moves[k]["why"] = "blend", "short song, so a blend"
            if moves[k]["type"] == "drop":
                moves[k]["bars"] = 0

    # ---- layout
    cursor = 0
    for k, it in enumerate(items):
        if k > 0:
            cursor -= moves[k - 1]["bars"]
        it["start_bar"] = cursor
        segs = per_item[k]["segs"]
        for si, sg in enumerate(segs):
            c = {"item": k, "src_bar": int(sg["src_bar"]), "bars": int(sg["bars"]), "out_bar": cursor, "kind": sg["kind"], "roll": False}
            clips.append(c)
            cursor += sg["bars"]
        it["end_bar"] = cursor
        it["bars_played"] = sum(s["bars"] for s in segs)
        it["plays"] = per_item[k]["label"]
    total = cursor
    # tempo map: each song at its own speed; glide through overlaps
    bar_bpm = np.zeros(total)
    for it in items:
        bar_bpm[it["start_bar"]:it["end_bar"]] = fixed or it["eff_bpm"]
    audible = {}   # (item, bar) pairs where the song is clearly audible during a join; used for the stretch report
    if not fixed:
        for k, mv in enumerate(moves):
            T = mv["bars"]
            if not T:
                continue
            o = items[k + 1]["start_bar"]
            a, b = items[k]["eff_bpm"], items[k + 1]["eff_bpm"]
            if mv["type"] == "layer":
                M = (a * b) ** 0.5
                for j in (2, 1):   # glide into the shared tempo just before the layer starts
                    if o - j >= items[k]["start_bar"]:
                        bar_bpm[o - j] = a * (M / a) ** ((3 - j) / 3)
                for j in range(T):
                    u = (j + 0.5) / T
                    bar_bpm[o + j] = M if u < 0.5 else M * (b / M) ** ((u - 0.5) / 0.5)
                lim_a, lim_b = 0.8, 0.1
            else:
                for j in range(T):
                    bar_bpm[o + j] = a * (b / a) ** ((j + 0.5) / T)
                lim_a, lim_b = 0.6, 0.4
            for j in range(T):
                u = (j + 0.5) / T
                if u > lim_a:
                    audible[(k, o + j)] = False
                if u < lim_b:
                    audible[(k + 1, o + j)] = False
    for ii, it in enumerate(items):
        base = fixed or it["eff_bpm"]
        it["tempo_ratio"] = round(float(base / it["eff_bpm"]), 5)
        dev = [abs(bar_bpm[b] / it["eff_bpm"] - 1) for b in range(it["start_bar"], it["end_bar"]) if audible.get((ii, b), True)]
        it["max_tempo_change"] = round(float(max(dev)), 4) if dev else 0.0
        it["bpm_after"] = round(float(base), 3)
    worst = max(items, key=lambda i: i["max_tempo_change"])
    if worst["max_tempo_change"] > cap + 0.02:
        warnings.append(f"'{worst['name']}' is stretched by up to {100 * worst['max_tempo_change']:.0f}% (limit {100 * cap:.0f}%)")
    notes.append(f"Each song plays at its own tempo; the biggest audible change is {100 * worst['max_tempo_change']:.1f}%, and it happens gradually inside a join." if not fixed
                 else f"Everything is locked to {fixed:g} BPM as you asked.")

    # ---- FX, rolls, events
    fx, events = [], [{"bar": 0, "beat": 0, "kind": "start", "item": 0, "text": f"{items[0]['name']} starts ({items[0]['plays']})"}]
    first_clip = {}
    for ci, c in enumerate(clips):
        first_clip.setdefault(c["item"], ci)
    for k, mv in enumerate(moves):
        A, B = items[k], items[k + 1]
        ob = B["start_bar"]
        if mv["type"] == "blend":
            events.append({"bar": ob, "beat": 0, "kind": "blend", "item": k + 1, "bars": mv["bars"],
                           "text": f"{B['name']} fades in under {A['name']} over {mv['bars']} bars; bass swaps on bar {ob + mv['bars'] // 2 + 1}"})
        elif mv["type"] == "layer":
            sw = ob + int(round(0.62 * mv["bars"]))
            mv["cut"] = not (A["stems"] and B["stems"])       # two full mixes on top of each other just clash: trade phrases instead
            events.append({"bar": ob, "beat": 0, "kind": "layer", "item": k + 1, "bars": mv["bars"],
                           "text": (f"Mashup: {B['name']}'s vocal sings over {A['name']}'s instrumental; drums and bass swap to {B['name']} on bar {sw + 1}"
                                    if not mv["cut"] else
                                    f"Cut-up: {A['name']} and {B['name']} trade the hook back and forth in shrinking phrases (8, 4, 2, 1 beats), then {B['name']} takes over on bar {ob + mv['bars'] + 1}")})
        else:
            if use_fx:
                r = min(4, per_item[k]["segs"][-1]["bars"])
                fx.append({"type": "riser", "out_bar": ob - r, "bars": r})
                fx.append({"type": "impact", "out_bar": ob})
            events.append({"bar": ob, "beat": 0, "kind": "drop", "item": k + 1,
                           "text": f"Drop: {'riser, ' if use_fx else ''}everything cuts for one beat, then {B['name']} hits on bar {ob + 1}"})
            if cre == "wild" and use_fx:
                lc = max(ci for ci, c in enumerate(clips) if c["item"] == k)
                clips[lc]["roll"] = True
                events.append({"bar": clips[lc]["out_bar"] + clips[lc]["bars"] - 1, "beat": 0, "kind": "roll", "item": k,
                               "text": f"Stutter roll on the last bar of {A['name']}"})
    for ci, c in enumerate(clips):
        if c["kind"] == "repeat":
            prev = clips[ci - 1]
            if cre == "wild" and use_fx:
                prev["roll"] = True
                events.append({"bar": prev["out_bar"] + prev["bars"] - 1, "beat": 0, "kind": "roll", "item": c["item"],
                               "text": f"Stutter roll into the repeat"})
            events.append({"bar": c["out_bar"], "beat": 0, "kind": "repeat", "item": c["item"],
                           "text": f"{items[c['item']]['name']}'s hook comes round again"})
    events.sort(key=lambda e: (e["bar"], e["kind"]))
    n_st = sum(1 for it in items if it["stems"])
    if n_st:
        notes.append(f"Real stems (vocals, drums, bass, other) are used for {n_st} of {len(items)} songs, so vocals can sit cleanly over another song's instrumental.")
    elif use_layer and any(m["type"] == "layer" for m in moves):
        notes.append("No stems yet, so instead of stacking two full songs (the vocals would clash) the hook joins are cut-ups: the two songs trade phrases that get shorter and shorter. Separate the songs (Demucs) for real vocal-over-instrumental mashups.")
    if any(m["type"] == "layer" for m in moves):
        notes.append("Hook joins: the hook plays once, repeats, and the next song comes in on the repeat.")
    if any(m["type"] == "drop" for m in moves):
        notes.append("Drops: riser, one beat of air, impact, next hook." if use_fx else "Drops: straight cut on the downbeat.")
    if p["key_match"]:
        shifted = [it for it in items if it["semitones"]]
        if shifted:
            notes.append("Pitch-shifted for key fit: " + ", ".join(f"{it['name']} {it['semitones']:+d}" for it in shifted) + " semitones.")

    plan = {"version": 2, "creativity": cre, "params": {k: v for k, v in p.items() if k != "overrides"},
            "items": items, "clips": clips, "moves": moves, "fx": fx, "events": events,
            "bar_bpm": [round(float(b), 4) for b in bar_bpm], "total_bars": total,
            "warnings": warnings, "notes": notes}
    plan["target_bpm"] = round(float(fixed or items[0]["eff_bpm"]), 3)
    plan["tempo_range"] = [round(float(bar_bpm.min()), 2), round(float(bar_bpm.max()), 2)]
    plan["duration"] = round(sum(240.0 / b for b in bar_bpm), 2)
    return plan
