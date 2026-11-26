"""Live DJ: runs the AI performance in real time and checks transitions happen, decks stay phase-locked, steering works.
Needs the fake server on :5057 with songs imported (run ui2_test.py once on a fresh server).  Takes ~2 minutes."""
import time, sys
from playwright.sync_api import sync_playwright
BASE = "http://127.0.0.1:5057"; OUT = "/home/claude/mashup-ai/tests/out"
RUN = int(sys.argv[1]) if len(sys.argv) > 1 else 110
errs = []; ok = True
def check(name, cond, extra=""):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name, extra, flush=True)
SAMPLER = """() => { const out = [];
  for (const x of live.items) { const d = x.deck, a = d.audio; if (!d.chan || a.paused || !d.track || d.track.id !== x.t.id) continue;
    const g = d.chan.gain.value / d.vol; if (g < 0.05) continue;
    out.push({k: x.k, g, ph: ((a.currentTime - x.tdb) / x.bar) % 1, rate: a.playbackRate, bar: x.bar}); }
  return {p: live.p, voices: out}; }"""
with sync_playwright() as p:
    b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    pg = b.new_context(viewport={"width": 1440, "height": 900}).new_page()
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto(BASE); pg.wait_for_selector(".src"); time.sleep(0.6)
    n = pg.evaluate("state.tracks.length"); check("library has songs", n >= 3, n)
    pg.evaluate("state.queue = state.tracks.slice(0,3).map(t=>t.id); renderQueue()")
    pg.fill("#req", "make it creative"); pg.click("#planBtn"); pg.wait_for_selector(".trn")
    plan = pg.evaluate("({bars: state.plan.total_bars, moves: state.plan.moves.map(m=>[m.type,m.bars,!!m.cut]), clips: state.plan.clips.length})"); print("plan", plan)
    pg.click("#liveBtn"); time.sleep(3)
    check("live started", pg.evaluate("live.on"), pg.evaluate("live.log"))
    check("live bar visible", pg.is_visible("#liveBar"))
    t0 = time.time(); samples = []; songs = []; xfs = []; steer_done = False; pos0 = None; jumped = False
    while time.time() - t0 < RUN and pg.evaluate("live.on"):
        s = pg.evaluate(SAMPLER); samples.append(s)
        cur = pg.evaluate("(live.items.find(i=>live.p>=i.start&&live.p<i.end)||{k:-1}).k")
        if not songs or songs[-1] != cur: songs.append(cur)
        xfs.append(float(pg.evaluate("document.querySelector('.xf').value")))
        el_ = time.time() - t0
        if el_ > 8 and not jumped:
            pg.evaluate("live.p = Math.max(live.p, live.tr[0].T - 3)"); jumped = True   # start close to the first join so the test is shorter
        if el_ > 60 and not steer_done:                       # steering: hold, then release
            pg.fill("#liveBar input", "hold"); pg.keyboard.press("Enter"); time.sleep(0.2)
            pos0 = pg.evaluate("live.p"); time.sleep(0.1); steer_done = "held"
        if steer_done == "held" and el_ > 70:
            held = pg.evaluate("!!live.loop"); check("hold sets a loop", held)
            pg.fill("#liveBar input", "resume"); pg.keyboard.press("Enter"); time.sleep(0.2); check("resume releases the loop", not pg.evaluate("!!live.loop")); steer_done = True
        time.sleep(0.25)
    check("songs advanced in order", songs[:3] == sorted(set(songs))[:3] and len(set(songs)) >= 2, songs)
    # phase lock while two songs are audible at once
    from collections import Counter; print('voices histogram', Counter(len(s['voices']) for s in samples))
    errs_ms = []
    for s in samples:
        v = s["voices"]
        if len(v) >= 2:
            a_, b_ = v[0], v[1]; d = abs(a_["ph"] - b_["ph"]); d = min(d, 1 - d)
            errs_ms.append(d * a_["bar"] / a_["rate"] * 1000)
    if errs_ms:
        errs_ms.sort(); med = errs_ms[len(errs_ms) // 2]; p90 = errs_ms[int(len(errs_ms) * 0.9)]
        check("decks beat-locked during overlap", med < 25 and p90 < 60, f"{len(errs_ms)} samples, median {med:.1f} ms, p90 {p90:.1f} ms")
    else:
        print("NOTE no overlap sampled within", RUN, "s (raise the run time)")
    st = pg.evaluate("({n: live.stats.n, mean: live.stats.sum / Math.max(1, live.stats.n), max: live.stats.max})"); check("deck follows program clock", st["mean"] < 40, st)
    check("crossfader moved with the mix", max(xfs) - min(xfs) > 0.3 or not errs_ms, (round(min(xfs), 2), round(max(xfs), 2)))
    pg.screenshot(path=OUT + "/live.png")
    pg.click("#liveBar >> text=Stop"); time.sleep(0.4); check("stop works", not pg.evaluate("live.on") and all(pg.evaluate("[decks.A.audio.paused, decks.B.audio.paused]")))
    check("no console errors", not errs, errs[:3])
print("ALL OK" if ok else "SOME FAILED")
