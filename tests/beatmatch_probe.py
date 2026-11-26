import time, statistics as st
from playwright.sync_api import sync_playwright
BASE="http://127.0.0.1:5055"
JS_SAMPLE = """async (n) => {
  const out=[]; const P=decks.A.track.period;
  for (let i=0;i<n;i++){ await new Promise(r=>setTimeout(r,33));
    const d=(((decks.A.phase()-decks.B.phase()+1.5)%1)-0.5)*P*1000; out.push(d); }
  return out; }"""
def stats(x): return f"mean {st.mean(x):+.1f} ms  sd {st.pstdev(x):.1f}  min {min(x):+.1f} max {max(x):+.1f}"
with sync_playwright() as p:
    b=p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"]); pg=b.new_page()
    pg.goto(BASE); pg.wait_for_selector(".track")
    pg.click(".track:nth-child(1) button[title='Load to deck A']"); pg.click(".track:nth-child(2) button[title='Load to deck B']")
    pg.fill("#masterBpm","118"); pg.click("text=Sync both")
    pg.click("#decks .deck:nth-child(1) >> text=Play"); time.sleep(1.0)
    # (a) no correction: start B on the beat grid only
    pg.evaluate("""()=>{const o=decks.A,t=decks.B.track,ph=o.phase(),cur=decks.B.audio.currentTime||0;
       const k=Math.max(0,Math.round((cur-t.first_beat)/t.period-ph)); decks.B.audio.currentTime=t.first_beat+(k+ph)*t.period; decks.B.audio.play();}""")
    time.sleep(1.5); print("no correction :", stats(pg.evaluate(JS_SAMPLE, 60)))
    pg.evaluate("decks.B.audio.pause()"); time.sleep(0.3)
    # (b) with the corrective nudge (current implementation)
    pg.evaluate("decks.B.beatMatch()"); time.sleep(1.5); print("with nudge    :", stats(pg.evaluate(JS_SAMPLE, 60)))
    time.sleep(6); print("6 s later     :", stats(pg.evaluate(JS_SAMPLE, 60)))
    b.close()
