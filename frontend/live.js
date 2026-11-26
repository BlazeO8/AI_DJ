"use strict";
/* LIVE DJ: the AI performs the planned mashup in real time on the two decks (no render wait).
   One "program clock" (plan position p, in bars) drives everything: each deck follows it with a phase-locked loop
   (tiny playback-rate nudges, hard seek only when far off), crossfades/bass swaps/cut-ups come from the same plans the
   renderer uses, and you can steer while it plays (skip, hold/loop, repeat hook, hype, chill, or type a request).
   Browser-side limits: no pitch shifting and no stem layering live (those need the render). */
const live = { on: false, plan: null, items: [], tr: [], p: 0, last: 0, timer: 0, loop: null, pend: null, kindOv: {}, log: [], stats: null, ui: null, ended: false };
const LIVE_TICK = 20, LIVE_MIN = -60;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const sstep = x => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };

function liveSetup(plan) {
  const items = plan.items.map((it, k) => {
    const t = byId(it.track_id), mult = it.mult || 1, bar = 4 * t.period / mult, tdb = t.first_beat + t.downbeat_index * t.period;
    const clips = plan.clips.filter(c => c.item === k).sort((a, b) => a.out_bar - b.out_bar);
    return { k, t, it, mult, bar, tdb, clips, deck: decks[k % 2 ? "B" : "A"], end: Math.max(...clips.map(c => c.out_bar + c.bars)), start: Math.min(...clips.map(c => c.out_bar)) };
  });
  const tr = plan.moves.map((m, k) => {
    const T = items[k + 1].start;
    return { k, T, bars: m.bars, type: m.type, cut: !!m.cut, why: m.why };
  });
  // pre-roll: start the next deck up to 1 bar early (muted) so it is phase-locked before it is heard
  items.forEach((x, k) => { x.pre = k === 0 ? 0 : Math.max(0, Math.min(1, x.start - (k >= 2 ? items[k - 2].end : 0))); });
  return { items, tr };
}
const liveKind = k => { const ov = live.kindOv[k], m = live.tr[k]; return ov && m.bars > 0 ? ov : (m.type === "drop" ? "drop" : m.cut ? "cutup" : "blend"); };
function cutGate(u, bars) {                       // 1 = outgoing song, 0 = incoming; phrases of 8,4,2,1 beats, incoming gets the last word
  const total = bars * 4; let seq = [[8, 8, 4, 4, 2, 2, 1, 1], [4, 4, 2, 2, 1, 1], [2, 2, 1, 1], [1, 1]].find(q => q.reduce((a, b) => a + b, 0) <= total + 1e-6) || [1, 1];
  const x = u * total, rest = total - seq.reduce((a, b) => a + b, 0); let pos = 0;
  for (let i = 0; i < seq.length; i++) { const len = seq[i] + (i === 0 ? rest : 0); if (x < pos + len) return i % 2 === 0 ? 1 : 0; pos += len; }
  return 0;
}
function liveEnv(k, p) {                          // -> {out:{g,low}, in:{g,low}} for transition k at position p
  const m = live.tr[k], kind = liveKind(k), u = m.bars ? (p - m.T) / m.bars : (p >= m.T ? 1 : 0);
  if (u < 0) return { out: { g: 1, low: 0 }, in: { g: 0, low: LIVE_MIN } };
  if (u >= 1) return { out: { g: 0, low: LIVE_MIN }, in: { g: 1, low: 0 } };
  if (kind === "drop") return { out: { g: 0, low: LIVE_MIN }, in: { g: 1, low: 0 } };
  if (kind === "cutup") { const g = cutGate(u, m.bars); return { out: { g, low: g ? 0 : LIVE_MIN }, in: { g: 1 - g, low: g ? LIVE_MIN : 0 } }; }
  const s = sstep((u - 0.45) / 0.1);              // blend: equal-power crossfade, bass swaps at the midpoint
  return { out: { g: Math.cos(u * Math.PI / 2), low: LIVE_MIN * s }, in: { g: Math.sin(u * Math.PI / 2), low: LIVE_MIN * (1 - s) } };
}
const barBpm = p => live.plan.bar_bpm[clamp(Math.floor(p), 0, live.plan.bar_bpm.length - 1)];
function liveLog(msg) { live.log.unshift(msg); live.log.length = Math.min(live.log.length, 5); liveUI(); }

function clipAt(x, p) {                           // clip of item x playing (or about to play within its pre-roll) at p
  let best = null;
  for (const c of x.clips) if (p >= c.out_bar - x.pre && p < c.out_bar + c.bars) best = c;
  return best;
}
function liveTick() {
  if (!live.on) return;
  const now = performance.now(), dt = Math.min(0.1, (now - live.last) / 1000); live.last = now;
  live.p += dt * barBpm(live.p) / 240;            // program clock (bars): tempo ramps come from the plan
  const q = Math.floor(live.p);
  if (q !== live.q) {                             // bar boundary: apply steering quantised to the bar
    live.q = q;
    if (live.loop && q >= live.loop.from + live.loop.len) { live.p = live.loop.from + (live.p - q); live.q = live.loop.from; }
    else if (live.pend) { const f = live.pend; live.pend = null; f(); }
  }
  const p = live.p;
  if (p >= live.plan.total_bars) return liveStop(true);
  const ctx = audioCtx();
  for (const x of live.items) {
    const d = x.deck, a = d.audio;
    // load this song onto its deck once the deck is free (previous song on it is finished)
    const free = x.k < 2 || p >= live.items[x.k - 2].end;
    if (free && p >= x.start - 12 && p < x.end && d.track && d.track.id !== x.t.id) { d.load(x.t); d.liveReady = false; a.addEventListener("loadedmetadata", () => { d.liveReady = true; }, { once: true }); liveLog(`Loading ${x.t.title || x.t.name} on deck ${d.id}`); }
    if (!d.track || d.track.id !== x.t.id || !d.liveReady) continue;
    const c = clipAt(x, p);
    let g = 0, low = 0;
    if (c) {
      const want = x.tdb + (c.src_bar + (p - c.out_bar)) * x.bar;
      const nominal = barBpm(p) / (x.t.bpm * x.mult);
      if (want >= 0 && want < (a.duration || 1e9)) {
        const err = a.currentTime - want;
        if (a.paused || Math.abs(err) > 0.12) { d.chan.gain.setTargetAtTime(0, ctx.currentTime, 0.002); a.currentTime = want + (a.paused ? 0.03 * nominal : 0); if (a.paused) a.play().catch(() => {}); }
        else a.playbackRate = nominal * (1 - clamp(err * 0.9, -0.05, 0.05));
        d.rate = a.playbackRate; d.base = nominal;
        live.stats && live.stats.push(x, err, p);
      }
      g = 1;
    } else if (!a.paused) a.pause();
    // transition envelopes: this song is outgoing in transition k=x.k and incoming in k=x.k-1
    if (x.k < live.tr.length) { const e = liveEnv(x.k, p).out; g *= e.g; low = Math.min(low, e.low); }
    if (x.k > 0) { const e = liveEnv(x.k - 1, p)["in"]; g *= e.g; low = Math.min(low, e.low); }
    if (d.chan) { d.chan.gain.setTargetAtTime(g * d.vol, ctx.currentTime, 0.004); d.eq.low.gain.setTargetAtTime(low <= -25 ? -60 : low, ctx.currentTime, 0.004); }
  }
  const xfEl = $(".xf"); if (xfEl) { const gA = decks.A.chan ? decks.A.chan.gain.value : 1, gB = decks.B.chan ? decks.B.chan.gain.value : 0; xfEl.value = (gB + 1e-6) / (gA + gB + 2e-6); }
  liveUI();
}
function liveBarsToNext() { const nk = live.tr.findIndex(m => live.p < m.T + Math.max(m.bars, 0)); return nk < 0 ? null : { k: nk, bars: Math.max(0, live.tr[nk].T - live.p), m: live.tr[nk] }; }

/* ---------------------------------------------------------------- steering */
const KIND_WORD = { blend: "blend", cutup: "cut-up", drop: "drop" };
function liveSkip() {
  const n = liveBarsToNext(); if (!n || n.bars <= 4) { liveLog("Already on its way to the next song."); return; }
  live.pend = () => { live.p = n.m.T - 4; liveLog("Skipping ahead to the next join"); };
  live.loop = null; liveLog("Skip queued for the next bar");
}
function liveHold() {
  if (live.loop) { live.loop = null; liveLog("Back to the plan"); return; }
  const from = Math.floor(live.p) + 1; live.loop = { from, len: 8 }; liveLog("Holding: looping 8 bars (press again to continue)");
}
function liveRepeat() {
  live.pend = () => { const x = live.items.find(i => live.p >= i.start && live.p < i.end) || live.items[0]; live.p = Math.max(x.start, live.p - 8); liveLog("Replaying the last 8 bars"); };
}
function liveMood(kind) {
  const n = liveBarsToNext(); if (!n) return;
  if (kind === "drop" && n.m.bars === 0) { liveLog("Next join is already a drop."); return; }
  live.kindOv[n.k] = kind; liveLog(`Next join changed to a ${KIND_WORD[kind]}`);
  if (kind === "drop") liveSkip();
}
function liveSay(text) {
  const t = text.toLowerCase(); let did = false;
  const has = re => re.test(t);
  if (has(/skip|next|move on/)) { liveSkip(); did = true; }
  if (has(/resume|continue|release|go on|unhold/)) { if (live.loop) liveHold(); did = true; }
  else if (has(/hold|stay|longer|loop|more of this/)) { if (!live.loop) liveHold(); did = true; }
  if (has(/again|repeat|replay|rewind/)) { liveRepeat(); did = true; }
  if (has(/hype|drop|energy|bang|harder|faster|wild/)) { liveMood("drop"); did = true; }
  if (has(/chill|smooth|calm|slow|soft|blend/)) { liveMood("blend"); did = true; }
  if (has(/cut|chop|stutter|trade/)) { liveMood("cutup"); did = true; }
  if (!did) liveLog("I didn't catch that. Try: skip, hold, resume, repeat, hype, chill, cut-up.");
}

/* ---------------------------------------------------------------- start / stop / UI */
async function liveStart() {
  if (live.on) return;
  if (state.queue.length < 2) { toast("Add at least two songs to the mashup first.", "err"); return; }
  if (!state.plan) { toast("Planning your set…"); await planNow(null); }
  if (!state.plan) return;
  live.plan = state.plan; Object.assign(live, liveSetup(state.plan));
  live.kindOv = {}; live.loop = null; live.pend = null; live.log = []; live.ended = false; live.p = 0; live.q = -1;
  for (const d of Object.values(decks)) { d.updateGain = () => {}; d.audio.pause(); d.track = null; d.liveReady = false; }
  const ctx = audioCtx(); await ctx.resume();
  live.items.slice(0, 2).forEach(x => { x.deck.load(x.t); x.deck.liveReady = false; x.deck.audio.addEventListener("loadedmetadata", () => { x.deck.liveReady = true; }, { once: true }); });
  await new Promise(r => { const t0 = performance.now(), w = () => (live.items.slice(0, 2).every(x => x.deck.liveReady && x.deck.audio.readyState >= 3) || performance.now() - t0 > 15000) ? r() : setTimeout(w, 50); w(); });
  live.on = true; live.last = performance.now(); live.stats = liveStatsNew();
  live.timer = setInterval(liveTick, LIVE_TICK);
  liveLog(`Live: ${live.plan.items.map(i => i.name).join(" → ")}`); liveUI(true);
}
function liveStop(finished) {
  clearInterval(live.timer); live.on = false;
  for (const d of Object.values(decks)) { d.audio.pause(); delete d.updateGain; if (d.eq) d.eq.low.gain.value = 0; d.updateGain(); d.liveReady = false; }
  liveLog(finished ? "Set finished." : "Live stopped."); liveUI(); if (finished) toast("Live set finished.");
}
function liveStatsNew() { return { n: 0, sum: 0, max: 0, push(x, err, p) { const e = Math.abs(err) * 1000; if (x.deck.audio.currentTime > 0.5 && e < 120) { this.n++; this.sum += e; this.max = Math.max(this.max, e); } } }; }

function liveUI(rebuild) {
  let ui = live.ui;
  if (!ui) {
    const say = el("input", { type: "text", placeholder: "Tell the DJ: skip · hold · repeat · hype · chill · cut-up", "aria-label": "Tell the live DJ what to do" });
    say.addEventListener("keydown", e => { if (e.key === "Enter" && say.value.trim()) { liveSay(say.value); say.value = ""; } e.stopPropagation(); });
    const b = (t, f, title) => el("button", { class: "mini", text: t, title, onclick: f });
    ui = live.ui = { root: el("div", { id: "liveBar", class: "livebar hidden", role: "region", "aria-label": "Live DJ" }), now: el("div", { class: "lnow" }), next: el("div", { class: "lnext" }), log: el("div", { class: "llog" }),
      stop: b("■ Stop", () => liveStop(false), "Stop the live set") };
    ui.root.append(el("div", { class: "lrow" }, el("b", { class: "lbadge", text: "● LIVE" }), ui.now, ui.next),
      el("div", { class: "lrow" }, b("Skip →", liveSkip, "Go to the next join now"), b("Hold 8", liveHold, "Loop these 8 bars until pressed again"), b("↶ Replay 8", liveRepeat, "Play the last 8 bars again"),
        b("Hype", () => liveMood("drop"), "Make the next join a drop"), b("Chill", () => liveMood("blend"), "Make the next join a smooth blend"), b("Cut-up", () => liveMood("cutup"), "Trade the hook back and forth"), say, ui.stop), ui.log);
    document.body.append(ui.root);
  }
  ui.root.classList.toggle("hidden", !live.on && !live.log.length);
  const x = live.on && live.items.find(i => live.p >= i.start && live.p < i.end);
  if (live.on) {
    const nxt = liveBarsToNext(), cur = x || live.items[live.items.length - 1];
    ui.now.textContent = `${cur.t.title || cur.t.name} · bar ${Math.floor(live.p) + 1}/${live.plan.total_bars} · ${barBpm(live.p).toFixed(1)} BPM${live.loop ? " · HOLD" : ""}`;
    ui.next.textContent = nxt ? `Next: ${live.items[nxt.k + 1].t.title || live.items[nxt.k + 1].t.name} in ${Math.ceil(nxt.bars)} bars (${KIND_WORD[liveKind(nxt.k)]})` : "Last song";
  }
  ui.log.textContent = live.log.join("  ·  ");
}
$("#hx").prepend(el("button", { id: "liveBtn", class: "ghost", text: "● Live DJ", title: "Let the AI perform your mashup live, in real time, and steer it as it plays", onclick: () => (live.on ? liveStop(false) : liveStart()) }));
setInterval(() => { const b = $("#liveBtn"); if (b) { b.classList.toggle("on", live.on); b.textContent = live.on ? "■ Live" : "● Live DJ"; } }, 300);
