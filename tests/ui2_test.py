import time, json
from playwright.sync_api import sync_playwright
BASE="http://127.0.0.1:5057"; OUT="/home/claude/mashup-ai/tests/out"; MUSIC="/tmp/mashup_ui_fixed2/Music"
errs=[]
def log(*a): print(*a, flush=True)
with sync_playwright() as p:
    b=p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    ctx=b.new_context(viewport={"width":1440,"height":900}, device_scale_factor=1)
    pg=ctx.new_page()
    pg.on("console", lambda m: errs.append((m.type, m.text)) if m.type in ("error","warning") else None)
    pg.on("pageerror", lambda e: errs.append(("pageerror", str(e))))
    # pretend the Spotify login already happened (the real login needs a Spotify account)
    pg.route("**/api/spotify/status", lambda r: r.fulfill(json={"configured":True,"logged_in":True,"redirect_uri":"http://127.0.0.1:5057/auth/spotify/callback"}))
    pg.goto(BASE); pg.wait_for_selector(".src")
    time.sleep(0.8); pg.screenshot(path=OUT+"/n1_empty.png")
    log("sidebar:", [s.inner_text().replace("\n"," ") for s in pg.query_selector_all(".src")])

    # ---- link the folder through the dialog
    pg.click("#folderBtn"); pg.wait_for_selector("#folderDlg[open]")
    pg.fill("#dPath", MUSIC); pg.click("#dForm button"); pg.wait_for_function("document.querySelector('#dInfo').textContent.includes('audio file')")
    log("dialog info:", pg.inner_text("#dInfo"), "| subfolders:", [x.inner_text() for x in pg.query_selector_all("#dList button")][:4])
    pg.screenshot(path=OUT+"/n2_dialog.png")
    pg.click("#dUse"); pg.wait_for_function("document.querySelector('#folderLabel').textContent.includes('songs')", timeout=20000)
    log("folder button:", pg.inner_text("#folderLabel"), "| rows:", len(pg.query_selector_all("#tw tbody tr")))

    # ---- Spotify playlist: auto-match against the folder
    pg.click(".src:has-text('Mashup picks')"); pg.wait_for_selector("#tw tbody tr")
    time.sleep(0.4)
    log("playlist info:", pg.inner_text("#libInfo"))
    log("rows:", [r.inner_text().replace("\n"," | ") for r in pg.query_selector_all("#tw tbody tr")])
    pg.screenshot(path=OUT+"/n3_spotify.png")
    pg.click("text=Add 2 from your folder"); pg.wait_for_function("document.querySelectorAll('#tw .chip.ok').length>=2", timeout=60000)
    time.sleep(0.5)
    log("after import:", [r.inner_text().replace("\n"," | ") for r in pg.query_selector_all("#tw tbody tr")])
    # ---- attach a file to the missing song through the file chooser
    with pg.expect_file_chooser() as fc: pg.click(".dz >> nth=0")
    fc.value.set_files("/home/claude/mashup-ai/tests/audio/track_c_118bpm_Fsminor.wav")
    pg.wait_for_function("document.querySelectorAll('#tw .chip.ok').length>=3", timeout=60000)
    log("after attach:", [(r.inner_text().split("\n")[0], 'ok' if r.query_selector('.chip.ok') else 'needs file') for r in pg.query_selector_all("#tw tbody tr")])

    # ---- library + decks
    pg.click(".src:has-text('Library')"); pg.wait_for_selector("#tw tbody tr")
    log("library:", [r.inner_text().replace("\n"," | ") for r in pg.query_selector_all("#tw tbody tr")])
    pg.click("#tw tbody tr:nth-child(1) button[title='Load to deck A']"); pg.click("#tw tbody tr:nth-child(2) button[title='Load to deck B']")
    pg.wait_for_function("decks.A.wave && decks.B.wave", timeout=30000)
    pg.fill("#masterBpm","118"); pg.click("#syncBoth")
    log("deck bpm after Sync both @118:", pg.evaluate("[decks.A.bpm.toFixed(2), decks.B.bpm.toFixed(2)]"))
    pg.click("#deckA .play"); time.sleep(1.2); pg.click("#deckB .beatbtn"); time.sleep(2.2)
    off = pg.evaluate("(((decks.A.phase()-decks.B.phase()+1.5)%1)-0.5)*decks.A.track.period*1000")
    log("beat offset between decks: %.1f ms | both playing:" % off, pg.evaluate("[!decks.A.audio.paused, !decks.B.audio.paused]"), "| ctx:", pg.evaluate("ac.state"))
    # EQ knob drag + crossfader
    k=pg.query_selector("#mixer .ch.a .knob >> nth=2"); bb=k.bounding_box()
    pg.mouse.move(bb["x"]+23,bb["y"]+23); pg.mouse.down(); pg.mouse.move(bb["x"]+23,bb["y"]+23+120,steps=6); pg.mouse.up()
    log("deck A low EQ dB after drag down:", pg.evaluate("decks.A.eq.low.gain.value"))
    pg.evaluate("const x=document.querySelector('.xf'); x.value=0.85; x.dispatchEvent(new Event('input'))")
    log("channel gains @crossfader .85:", pg.evaluate("[decks.A.chan.gain.value.toFixed(2), decks.B.chan.gain.value.toFixed(2)]"))
    time.sleep(1.0)
    pg.evaluate("document.querySelector('.xf').value=0.5; document.querySelector('.xf').dispatchEvent(new Event('input'))")
    log("VU levels A/B:", pg.evaluate("[decks.A.level.toFixed(2), decks.B.level.toFixed(2)]"))
    # waveform really painted? count coloured pixels in canvas A
    px = pg.evaluate("""()=>{const c=document.querySelector('#scrollA'),g=c.getContext('2d'),d=g.getImageData(0,0,c.width,c.height).data;let n=0,r=0,gr=0,bl=0;for(let i=0;i<d.length;i+=4){if(d[i]+d[i+1]+d[i+2]>120){n++;r+=d[i];gr+=d[i+1];bl+=d[i+2];}}return {lit:n,total:c.width*c.height,avg:[r/n|0,gr/n|0,bl/n|0]}}""")
    log("waveform A painted:", px)
    pg.screenshot(path=OUT+"/n4_decks.png")

    # ---- AI mashup
    log("queue:", [q.inner_text().replace("\n"," ") for q in pg.query_selector_all(".qi")])
    pg.fill("#req","make a mashup that blows my mind, repeat the hook and layer the next song on top"); pg.click("#planBtn"); pg.wait_for_selector(".pit", timeout=30000)
    log("plan msg:", pg.inner_text("#planMsg"), "| items:", len(pg.query_selector_all(".pit")))
    log("section strips:", len(pg.query_selector_all(".secs")), "| picked:", len(pg.query_selector_all(".sec.pick")))
    pg.screenshot(path=OUT+"/n11_plan.png")
    pg.click(".secs >> nth=1 >> .sec >> nth=2"); pg.wait_for_selector(".pit", timeout=30000); time.sleep(1)
    log("after choosing a section:", pg.inner_text("#planMsg")[:60], "| picked:", len(pg.query_selector_all(".sec.pick")))
    pg.click(".secrow >> nth=0 >> text=Hear hook"); time.sleep(1.5); log("hear hook -> deck A playing:", pg.evaluate("!decks.A.audio.paused"), "t=", pg.evaluate("decks.A.audio.currentTime.toFixed(1)"))
    pg.evaluate("decks.A.audio.pause()")
    pg.click("#renderBtn"); pg.wait_for_function("document.querySelector('#renderMsg').textContent.includes('Done')", timeout=120000)
    time.sleep(1.5)
    pg.screenshot(path=OUT+"/n5_ai.png")
    log("mash view visible:", pg.is_visible("#mashView"), "| waves hidden:", not pg.is_visible(".waves"), "| meta:", pg.inner_text("#mMeta"), "| events:", len(pg.query_selector_all("#mEvents .ev")))
    px = pg.evaluate("""()=>{const out={};for(const id of ['mTL','mZoom']){const c=document.getElementById(id),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0;for(let i=0;i<d.length;i+=4)if(d[i]+d[i+1]+d[i+2]>150)n++;out[id]=[c.width,c.height,n]}return out}""")
    log("timeline/zoom painted:", px)
    pg.click("#mEvents .ev >> nth=1"); time.sleep(1.2)
    log("after clicking an event:", pg.inner_text("#mPos"), pg.inner_text("#mTime"))
    pg.screenshot(path=OUT+"/n10_mashview.png")
    pg.click("#mPlay"); time.sleep(0.3); pg.click("#vDecks"); log("back to decks, audio paused:", pg.evaluate("mixA().paused"), pg.is_visible(".waves"))
    pg.click("#vMash")

    # ---- smaller windows
    for w,h,name in [(1180,760,"n6_1180"),(390,900,"n7_phone")]:
        pg.set_viewport_size({"width":w,"height":h}); time.sleep(0.6)
        ov = pg.evaluate("""()=>{const W=document.documentElement.clientWidth;return [document.documentElement.scrollWidth>W, [...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>W+1 && getComputedStyle(e).position!=='fixed' && !e.closest('.ai')).slice(0,6).map(e=>e.tagName+'.'+e.className+' '+Math.round(e.getBoundingClientRect().right))]}""")
        log(f"{w}px horizontal overflow:", ov)
        pg.screenshot(path=OUT+f"/{name}.png", full_page=(w<500))
    b.close()
log("console/page errors:", errs)
