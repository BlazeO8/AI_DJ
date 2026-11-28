"""UI test for hot cues, loops, shortcuts, undo, export, history, projects, wheel, recording. Needs the fake server on :5057 (tests/run_fake_server.py)."""
import time
from playwright.sync_api import sync_playwright
BASE = "http://127.0.0.1:5057"; OUT = "/home/claude/mashup-ai/tests/out"
errs = []; ok = True
def check(name, cond, extra=""):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name, extra, flush=True)
with sync_playwright() as p:
    b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--use-fake-ui-for-media-stream"])
    ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.grant_permissions([])
    pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("dialog", lambda d: d.accept("Test set"))
    pg.goto(BASE); pg.wait_for_selector(".src"); time.sleep(0.6)
    # library should already have songs (ui2_test imported them into this server's data)
    n = pg.evaluate("state.tracks.length"); check("library has songs", n >= 3, n)
    pg.evaluate("decks.A.load(state.tracks[0]); decks.B.load(state.tracks[1])"); time.sleep(1.2)
    # --- hot cues
    pg.evaluate("decks.A.audio.currentTime = 20"); pg.click("[aria-label='Deck A hot cue 1']")
    check("cue set", pg.evaluate("Math.abs(decks.A.cues[0]-20)<0.2"), pg.evaluate("decks.A.cues"))
    pg.evaluate("decks.A.audio.currentTime = 50"); pg.click("[aria-label='Deck A hot cue 1']"); time.sleep(0.2)
    check("cue jump", pg.evaluate("Math.abs(decks.A.audio.currentTime-20)<1.0"), pg.evaluate("decks.A.audio.currentTime"))
    pg.keyboard.press("Shift+1") ; check("cue delete (shift+1)", pg.evaluate("decks.A.cues[0]===null"))
    pg.evaluate("decks.A.audio.currentTime = 20"); pg.keyboard.press("1"); check("key 1 sets cue", pg.evaluate("decks.A.cues[0]!==null"))
    pg.reload(); pg.wait_for_selector(".src"); pg.evaluate("decks.A.load(state.tracks[0])"); time.sleep(0.4)
    check("cues persist per song", pg.evaluate("decks.A.cues[0]!==null"))
    # --- loops
    pg.evaluate("decks.A.audio.currentTime = 30"); pg.keyboard.press("z"); time.sleep(0.3)
    check("key z plays deck A", pg.evaluate("!decks.A.audio.paused"))
    pg.click("[aria-label='Deck A loop 2 beats']"); lp = pg.evaluate("decks.A.loop"); check("loop armed", lp and abs((lp['b']-lp['a'])-2*pg.evaluate("decks.A.track.period"))<1e-6, lp)
    time.sleep(2.5)
    t = pg.evaluate("decks.A.audio.currentTime"); check("playhead stays inside loop", lp['a']-0.1 <= t <= lp['b']+0.1, (round(t,2), round(lp['a'],2), round(lp['b'],2)))
    pg.click("text=Exit >> nth=0"); check("loop exit", pg.evaluate("decks.A.loop===null")); pg.keyboard.press("z")
    # --- crossfader keys
    pg.keyboard.press("ArrowRight"); check("arrow moves crossfader", float(pg.evaluate("document.querySelector('.xf').value")) > 0.5)
    pg.keyboard.press("?"); check("help dialog", pg.is_visible(".xdlg")); pg.keyboard.press("Escape")
    # --- merge here
    pg.evaluate("decks.A.audio.currentTime = 40"); pg.click("text=Merge here >> nth=0")
    check("merge point stored", pg.evaluate("Math.abs((state.hookTimes[decks.A.track.id]||0)-40)<0.3"), pg.evaluate("state.hookTimes"))
    # --- wheel
    pg.evaluate("state.queue = state.tracks.slice(0,3).map(t=>t.id); renderQueue()")
    check("camelot wheel dots", pg.evaluate("document.querySelectorAll('#wheel circle').length")==3)
    # --- plan, undo, fx select
    pg.fill("#req", "make it creative"); pg.click("#planBtn"); pg.wait_for_selector(".trn")
    check("plan honours merge point", pg.evaluate("(()=>{const it=state.plan.items.find(i=>i.track_id===decks.A.track.id); return !it || it.hook_pointed===true})()"))
    t0 = pg.evaluate("state.plan.moves.map(m=>m.type).join()")
    pg.select_option("[aria-label='Move 1 type']", "drop"); time.sleep(1.5)
    check("edit applied", pg.evaluate("state.plan.moves[0].type")=="drop")
    pg.select_option("[aria-label='Move 1 effect']", "tapestop"); time.sleep(1.5)
    check("fx override reaches plan", pg.evaluate("state.plan.moves[0].fx.join()")=="tapestop", pg.evaluate("state.plan.moves[0].fx"))
    pg.keyboard.press("Control+z"); time.sleep(0.2); check("undo restores previous", pg.evaluate("state.plan.moves[0].fx.length")==0 and pg.evaluate("state.plan.moves[0].type")=="drop")
    pg.keyboard.press("Control+z"); time.sleep(0.2); check("undo again", pg.evaluate("state.plan.moves.map(m=>m.type).join()")==t0)
    # --- projects
    pg.click("text=Save project"); time.sleep(0.6)
    pg.click("#moreBtn"); pg.click("#hxMenu >> text=Projects"); pg.wait_for_selector(".xdlg .hrow"); check("project listed", "Test set" in pg.inner_text(".xdlg"))
    pg.evaluate("state.queue=[]; renderQueue()"); pg.click(".xdlg .hrow >> text=Open"); time.sleep(2.5)
    check("project reopens queue + plan", pg.evaluate("state.queue.length")==3 and pg.evaluate("!!state.plan"))
    # --- render, export, history
    pg.click("#renderBtn"); pg.wait_for_function("document.querySelector('#stage').classList.contains('mash')", timeout=90000)
    hrefs = pg.evaluate("[...document.querySelectorAll('#xport a')].map(a=>a.getAttribute('href'))"); check("export links", len(hrefs)==3, hrefs)
    r = pg.request.get(BASE + hrefs[0]); check("wav export downloads", r.ok and r.body()[:4]==b"RIFF", len(r.body())//1024)
    r = pg.request.get(BASE + hrefs[2]); check("cue sheet", r.ok and b"TRACK 03" in r.body())
    pg.keyboard.press("Space"); time.sleep(0.5); check("space plays mashup", pg.evaluate("!document.querySelector('#mixAudio').paused")); pg.keyboard.press("Space")
    pg.click("#moreBtn"); pg.click("#hxMenu >> text=History"); pg.wait_for_selector(".xdlg .hrow"); check("history lists render", pg.locator(".xdlg .hrow").count()>=1)
    pg.click(".xdlg .hrow >> nth=0"); time.sleep(0.6); check("history reload shows mashup", pg.evaluate("!!mash.job"))
    pg.screenshot(path=OUT + "/x1_mash.png")
    # --- MIDI dialog + recording
    pg.click("#moreBtn"); pg.click("#hxMenu >> text=MIDI controller"); pg.wait_for_selector(".xdlg .keys"); check("midi dialog lists actions", pg.locator(".xdlg tr").count() > 15); pg.screenshot(path=OUT + "/x2_midi.png"); pg.keyboard.press("Escape")
    pg.evaluate("setView('decks')"); pg.keyboard.press("z"); time.sleep(0.5)
    pg.click("#moreBtn"); pg.click("#recBtn"); time.sleep(3); check("recording state", "rec" in (pg.get_attribute("#moreBtn", "class") or ""))
    pg.click("#moreBtn")
    with pg.expect_download(timeout=20000) as dl: pg.click("#recBtn")
    path = dl.value.path(); import os; check("recording saved as mp3", os.path.getsize(path) > 5000, os.path.getsize(path))
    pg.screenshot(path=OUT + "/x3_decks.png")
    check("no console errors", not errs, errs[:3])
print("ALL OK" if ok else "SOME FAILED")
