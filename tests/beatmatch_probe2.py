import time, statistics as st
from playwright.sync_api import sync_playwright
BASE="http://127.0.0.1:5055"
JS = """async (n) => { const out=[]; const P=decks.A.track.period;
  for (let i=0;i<n;i++){ await new Promise(r=>setTimeout(r,33)); out.push((((decks.A.phase()-decks.B.phase()+1.5)%1)-0.5)*P*1000);} return out; }"""
def stats(x): return f"mean {st.mean(x):+.1f} ms  sd {st.pstdev(x):.1f}  range [{min(x):+.1f}, {max(x):+.1f}]"
with sync_playwright() as p:
    b=p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"]); pg=b.new_page(); pg.goto(BASE); pg.wait_for_selector(".track")
    pg.click(".track:nth-child(1) button[title='Load to deck A']"); pg.click(".track:nth-child(2) button[title='Load to deck B']")
    pg.fill("#masterBpm","118"); pg.click("text=Sync both"); pg.click("#decks .deck:nth-child(1) >> text=Play"); time.sleep(1)
    for run in range(1,5):
        pg.evaluate("decks.B.audio.pause()"); time.sleep(0.4)
        pg.evaluate("decks.B.audio.currentTime = 20 + %d*1.7" % run)   # start from a different arbitrary position each time
        pg.evaluate("decks.B.beatMatch()"); time.sleep(2.6)
        print(f"run {run}: learned latency {pg.evaluate('LAT.sec')*1000:.1f} ms | offset {stats(pg.evaluate(JS, 40))}")
    time.sleep(8); print("8 s later (drift check):", stats(pg.evaluate(JS, 40)))
    b.close()
