"use strict";
/* ============================================================ helpers */
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
};
const svgEl = (tag, attrs = {}) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
const fmt = s => { s = Math.max(0, s || 0); return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`; };
const camColor = code => { const n = parseInt(code) || 1, minor = String(code).endsWith("A"); return `hsl(${((n - 1) * 30 + 170) % 360} 70% ${minor ? 62 : 72}%)`; };
const keyChip = k => el("span", { class: "keychip", style: `background:${camColor(k.camelot)}`, title: k.name, text: k.camelot });
const baseName = p => (p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
const api = async (url, opts) => {
  const r = await fetch(url, opts);
  let j = null; try { j = await r.json(); } catch {}
  if (!r.ok) throw new Error((j && j.error) || `${r.status} ${r.statusText}`);
  return j;
};
const post = (url, body) => api(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
let toastTimer = null;
function toast(msg, kind = "", ms = 3800) {
  const host = $("#toastHost"); host.replaceChildren();
  host.append(el("div", { class: "toast " + kind, role: "status", text: msg }));
  clearTimeout(toastTimer); if (ms) toastTimer = setTimeout(() => host.replaceChildren(), ms);
}
function sizeCanvas(c) {
  const dpr = window.devicePixelRatio || 1, r = c.getBoundingClientRect();
  const w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  return [w, h, dpr];
}

/* ============================================================ state */
const state = { hooks: {},
  tracks: [], queue: [], plan: null, q: "",
  source: { type: "library" },
  sp: { configured: false, logged_in: false, redirect_uri: "", playlists: null, rows: {}, error: null },
  folder: { path: null, count: 0, scanning: false, scanned: 0, total: 0 },
  folderFiles: [], folderTotal: 0,
};
const byId = id => state.tracks.find(t => t.id === id);
const inLibrary = () => new Set(state.tracks.map(t => t.path_id));

async function loadTracks() { state.tracks = await api("/api/tracks"); state.queue = state.queue.filter(byId); renderSide(); renderLib(); renderQueue(); }

/* ============================================================ audio engine + decks */
let ac = null, masterGain = null;
const xf = { value: 0.5 }, LAT = { sec: 0 };
function audioCtx() {
  if (!ac) { ac = new (window.AudioContext || window.webkitAudioContext)(); masterGain = ac.createGain(); masterGain.gain.value = 0.9; masterGain.connect(ac.destination); }
  if (ac.state === "suspended") ac.resume();
  return ac;
}
const eqDb = p => (p < 0 ? p * 26 : p * 6);   // knob -1..1 -> dB, left end kills the band

function arcPath(cx, cy, r, a0, a1) {
  const pt = a => [cx + r * Math.sin(a * Math.PI / 180), cy - r * Math.cos(a * Math.PI / 180)];
  const [x0, y0] = pt(a0), [x1, y1] = pt(a1);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)} A${r} ${r} 0 ${Math.abs(a1 - a0) > 180 ? 1 : 0} ${a1 >= a0 ? 1 : 0} ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}
function knob(label, color, onchange) {
  const s = svgEl("svg", { width: 46, height: 46, viewBox: "0 0 46 46" });
  const track = svgEl("path", { d: arcPath(23, 23, 20, -135, 135), fill: "none", stroke: "#352d40", "stroke-width": 3, "stroke-linecap": "round" });
  const val = svgEl("path", { fill: "none", stroke: color, "stroke-width": 3, "stroke-linecap": "round" });
  const body = svgEl("circle", { cx: 23, cy: 23, r: 15, fill: "#251e2f", stroke: "#463d52" });
  const ptr = svgEl("line", { x1: 23, y1: 12, x2: 23, y2: 19, stroke: "#f1ebe6", "stroke-width": 2.2, "stroke-linecap": "round" });
  s.append(track, val, body, ptr);
  const k = el("div", { class: "knob", tabindex: 0, role: "slider", "aria-label": label, "aria-valuemin": -1, "aria-valuemax": 1, "aria-valuenow": 0, title: "Drag up or down. Double-click to reset." }, s);
  let p = 0;
  const set = (x, fire = true) => {
    p = Math.min(1, Math.max(-1, x)); const a = p * 135;
    val.setAttribute("d", Math.abs(a) < 0.5 ? "" : arcPath(23, 23, 20, 0, a));
    ptr.setAttribute("transform", `rotate(${a} 23 23)`); k.setAttribute("aria-valuenow", p.toFixed(2));
    if (fire) onchange(p);
  };
  let y0 = null, p0 = 0;
  k.addEventListener("pointerdown", e => { y0 = e.clientY; p0 = p; k.setPointerCapture(e.pointerId); });
  k.addEventListener("pointermove", e => { if (y0 != null) set(p0 + (y0 - e.clientY) / 90); });
  k.addEventListener("pointerup", () => { y0 = null; });
  k.addEventListener("dblclick", () => set(0));
  k.addEventListener("wheel", e => { e.preventDefault(); set(p - Math.sign(e.deltaY) * 0.05); }, { passive: false });
  k.addEventListener("keydown", e => { if (/Arrow(Up|Right)/.test(e.key)) { set(p + 0.07); e.preventDefault(); } if (/Arrow(Down|Left)/.test(e.key)) { set(p - 0.07); e.preventDefault(); } });
  set(0, false);
  return el("div", { class: "kw" }, k, label);
}

class Deck {
  constructor(id, root) {
    this.id = id; this.root = root; this.track = null; this.wave = null; this.zoom = 10;
    this.base = 1; this.trim = 0; this.rate = 1; this.vol = 0.9; this.node = null; this.level = 0;
    this.audio = new Audio(); this.audio.preservesPitch = true; this.audio.preload = "auto";
    this.audio.addEventListener("play", () => this.playState()); this.audio.addEventListener("pause", () => this.playState()); this.audio.addEventListener("ended", () => this.playState());
    this.color = id === "A" ? "#f4b21b" : "#19b5b0";
    this.build();
  }
  build() {
    const r = this.root;
    this.titleEl = el("b", { text: "Empty" }); this.artistEl = el("span", { text: "Load a song from the library" });
    this.timeEl = el("div", { class: "dtime num", text: "-0:00" });
    this.bpmEl = el("div", { class: "bpm num", text: "---" }); this.keyHost = el("span");
    this.rateEl = el("span", { class: "rate num", text: "" });
    this.tempo = el("input", { type: "range", class: "tp", min: -8, max: 8, step: 0.1, value: 0, "aria-label": `Deck ${this.id} tempo` });
    this.tempoVal = el("span", { class: "num", text: "0.0%" });
    this.tempo.addEventListener("input", () => { this.trim = +this.tempo.value / 100; this.applyRate(); });
    this.tempo.addEventListener("dblclick", () => { this.tempo.value = 0; this.trim = 0; this.applyRate(); });
    this.playBtn = el("button", { class: "play hw", text: "Play", onclick: () => this.toggle() });
    this.syncBtn = el("button", { class: "hw", text: "Sync", title: "Match tempo to the other deck (or the master tempo)", onclick: () => this.sync() });
    this.beatBtn = el("button", { class: "beatbtn", text: "Start on beat", title: "Start this deck in time with the other deck", onclick: () => this.beatMatch() });
    // jog wheel
    const s = svgEl("svg", { viewBox: "0 0 118 118" });
    s.append(svgEl("circle", { cx: 59, cy: 59, r: 57, fill: "#0d0a12", stroke: "#352d40" }));
    for (let i = 0; i < 48; i++) { const a = i * 7.5; s.append(svgEl("line", { x1: 59, y1: 4, x2: 59, y2: i % 4 ? 8 : 11, stroke: "#463d52", "stroke-width": i % 4 ? 1 : 1.6, transform: `rotate(${a} 59 59)` })); }
    s.append(svgEl("circle", { cx: 59, cy: 59, r: 42, fill: "#1b1624", stroke: this.color, "stroke-opacity": .55, "stroke-width": 2 }));
    this.marker = svgEl("line", { x1: 59, y1: 20, x2: 59, y2: 36, stroke: this.color, "stroke-width": 4, "stroke-linecap": "round" });
    s.append(this.marker, svgEl("circle", { cx: 59, cy: 59, r: 17, fill: "#120e18", stroke: "#352d40" }));
    const lt = svgEl("text", { x: 59, y: 66, "text-anchor": "middle", fill: this.color, "font-size": 20, "font-weight": 700 }); lt.textContent = this.id; lt.style.fontFamily = "var(--num)";
    s.append(lt);
    this.jog = el("div", { class: "jog" }, s);
    r.replaceChildren(
      el("div", { class: "dhead" }, el("div", { class: "dletter", text: this.id }), el("div", { class: "dtitle" }, this.titleEl, this.artistEl), this.timeEl),
      el("div", { class: "tempo" }, this.tempo, this.tempoVal),
      this.jog,
      el("div", { class: "ctl" },
        el("div", { class: "readout" }, this.bpmEl, this.keyHost, this.rateEl),
        el("div", { class: "btns" }, this.playBtn, el("button", { class: "hw cuebtn", text: "Cue", title: "Jump to the first bar", onclick: () => this.cue() }), this.syncBtn),
        el("div", { class: "btns" }, this.beatBtn)));
    // drag a song (or an audio file) onto the deck
    r.addEventListener("dragover", e => { e.preventDefault(); r.classList.add("drop"); });
    r.addEventListener("dragleave", () => r.classList.remove("drop"));
    r.addEventListener("drop", async e => {
      e.preventDefault(); r.classList.remove("drop");
      const id = e.dataTransfer.getData("application/x-mashup-track");
      if (id && byId(id)) return this.load(byId(id));
      if (e.dataTransfer.files.length) { const added = await uploadFiles([...e.dataTransfer.files]); if (added[0]) this.load(added[0]); }
    });
  }
  ensureGraph() {
    if (this.node) return;
    const a = audioCtx(), src = a.createMediaElementSource(this.audio);
    const mk = (type, f) => { const b = a.createBiquadFilter(); b.type = type; b.frequency.value = f; b.gain.value = 0; if (type === "peaking") b.Q.value = 0.7; return b; };
    this.eq = { low: mk("lowshelf", 200), mid: mk("peaking", 1000), high: mk("highshelf", 2500) };
    this.chan = a.createGain(); this.an = a.createAnalyser(); this.an.fftSize = 512; this.buf = new Uint8Array(this.an.fftSize);
    src.connect(this.eq.low); this.eq.low.connect(this.eq.mid); this.eq.mid.connect(this.eq.high); this.eq.high.connect(this.chan);
    this.chan.connect(masterGain); this.chan.connect(this.an); this.node = src; this.updateGain();
  }
  setEq(band, p) { this.ensureGraph(); const db = eqDb(p); this.eq[band].gain.value = db <= -25 ? -60 : db; }
  updateGain() { if (!this.chan) return; const x = xf.value; this.chan.gain.value = (this.id === "A" ? Math.cos(x * Math.PI / 2) : Math.sin(x * Math.PI / 2)) * this.vol; }
  load(t) {
    setView("decks"); this.track = t; this.wave = null; this.audio.src = "/api/audio/" + t.id; this.audio.load();
    this.base = 1; this.trim = 0; this.tempo.value = 0; this.applyRate(); this.ensureGraph();
    this.audio.addEventListener("loadedmetadata", () => { this.audio.currentTime = Math.max(0, t.first_beat + t.downbeat_index * t.period); }, { once: true });
    this.titleEl.textContent = t.title || t.name; this.artistEl.textContent = t.artist || "Unknown artist";
    this.keyHost.replaceChildren(keyChip(t.key));
    $("#empty" + this.id).classList.add("hidden");
    fetch("/api/wave/" + t.id).then(r => r.json()).then(w => { if (this.track && this.track.id === t.id && !w.error) this.wave = w; }).catch(() => {});
    renderLib();
  }
  get bpm() { return this.track ? this.track.bpm * this.rate : 0; }
  applyRate() { this.rate = this.base * (1 + this.trim); this.audio.playbackRate = this.rate; this.audio.preservesPitch = true; this.readout(); }
  readout() {
    this.bpmEl.replaceChildren(this.track ? this.bpm.toFixed(2) : "---", el("small", { text: "BPM" }));
    this.rateEl.textContent = this.track ? `${(this.rate * 100).toFixed(1)}% speed` : "";
    this.tempoVal.textContent = `${(this.trim * 100 >= 0 ? "+" : "")}${(this.trim * 100).toFixed(1)}%`;
  }
  other() { return decks[this.id === "A" ? "B" : "A"]; }
  sync(force) {
    if (!this.track) return;
    const o = this.other(), target = force || (o.track ? o.bpm : (parseFloat($("#masterBpm").value) || 120));
    let r = target / this.track.bpm;
    for (const m of [2, 0.5]) if (Math.abs(target / (this.track.bpm * m) - 1) < Math.abs(r - 1)) r = target / (this.track.bpm * m);
    this.base = Math.min(2, Math.max(0.5, r)); this.trim = 0; this.tempo.value = 0; this.applyRate();
    if (!force) $("#masterBpm").value = (this.bpm).toFixed(1);
  }
  cue() { if (this.track) this.audio.currentTime = Math.max(0, this.track.first_beat + this.track.downbeat_index * this.track.period); }
  phase() { const t = this.track; return t ? (((this.audio.currentTime - t.first_beat) / t.period) % 1 + 1) % 1 : 0; }
  async beatMatch() {
    const o = this.other(); if (!this.track) return;
    const t = this.track, other = o.track && !o.audio.paused, sleep = ms => new Promise(r => setTimeout(r, ms));
    if (other && Math.abs(this.bpm - o.bpm) > 0.05) this.sync();
    const ph = other ? o.phase() : 0, cur = this.audio.currentTime || 0;
    const k = Math.max(0, Math.round((cur - t.first_beat) / t.period - ph));
    this.audio.currentTime = t.first_beat + (k + ph) * t.period + LAT.sec * this.rate;
    audioCtx(); await this.audio.play().catch(() => {});
    if (!other) return;
    // closed loop: seeking a media element takes a few ms, so measure, nudge and learn the latency
    const err = () => (((o.phase() - this.phase() + 1.5) % 1) - 0.5) * (t.period / this.rate) * 1000;
    for (let i = 0; i < 3; i++) {
      await sleep(260); const e = err(); if (Math.abs(e) <= 3) break;
      this.audio.currentTime = Math.max(0, this.audio.currentTime + (e / 1000 + LAT.sec) * this.rate);
      await sleep(260); const e2 = err(); LAT.sec = Math.min(0.15, Math.max(0, LAT.sec + e2 / 1000)); if (Math.abs(e2) <= 3) break;
    }
  }
  toggle() { audioCtx(); if (this.audio.paused) this.audio.play().catch(() => {}); else this.audio.pause(); }
  playState() { const p = !this.audio.paused; this.playBtn.textContent = p ? "Pause" : "Play"; this.playBtn.classList.toggle("on", p); }
  tick() {
    const t = this.track, a = this.audio;
    if (t) { this.timeEl.textContent = "-" + fmt(((a.duration || t.duration) - a.currentTime) / this.rate); }
    this.marker.setAttribute("transform", `rotate(${((a.currentTime || 0) * 200) % 360} 59 59)`);
    if (this.an) {
      this.an.getByteTimeDomainData(this.buf); let pk = 0; for (const v of this.buf) pk = Math.max(pk, Math.abs(v - 128));
      this.level = Math.max(pk / 128, this.level * 0.94);
    } else this.level *= 0.94;
  }
}
const decks = { A: new Deck("A", $("#deckA")), B: new Deck("B", $("#deckB")) };
for (const d of Object.values(decks)) { d.readout(); }

/* ---------- mixer ---------- */
const vuEls = {};
(function buildMixer() {
  const m = $("#mixer"), chs = el("div", { class: "chs" });
  for (const id of ["A", "B"]) {
    const d = decks[id], c = d.color;
    const fader = el("input", { type: "range", class: "fader", min: 0, max: 1, step: 0.01, value: d.vol, "aria-label": `Deck ${id} volume` });
    fader.addEventListener("input", () => { d.vol = +fader.value; d.updateGain(); });
    const vu = el("div", { class: "vu", "aria-hidden": "true" }); const segs = [];
    for (let i = 0; i < 14; i++) { const s = el("i", { class: i > 11 ? "h" : i > 8 ? "m" : "" }); vu.append(s); segs.push(s); }
    vuEls[id] = segs;
    chs.append(el("div", { class: "ch " + id.toLowerCase() },
      knob("High", c, p => d.setEq("high", p)), knob("Mid", c, p => d.setEq("mid", p)), knob("Low", c, p => d.setEq("low", p)),
      el("div", { class: "fv" }, vu, fader)));
  }
  const x = el("input", { type: "range", class: "xf", min: 0, max: 1, step: 0.01, value: 0.5, "aria-label": "Crossfader" });
  x.addEventListener("input", () => { xf.value = +x.value; decks.A.updateGain(); decks.B.updateGain(); });
  x.addEventListener("dblclick", () => { x.value = 0.5; x.dispatchEvent(new Event("input")); });
  m.append(chs, x, el("div", { class: "xfrow" }, el("span", { text: "A" }), el("span", { text: "B" })));
})();
$("#syncBoth").addEventListener("click", () => { const m = parseFloat($("#masterBpm").value) || 120; decks.A.sync(m); decks.B.sync(m); });

/* ---------- waveform drawing ---------- */
const scrollC = { A: $("#scrollA"), B: $("#scrollB") }, overC = { A: $("#overA"), B: $("#overB") };
const BAND_L = [255, 106, 61], BAND_M = [255, 226, 150], BAND_H = [96, 216, 214];   // bass vermilion, mids cream, highs aqua
function drawScroll(d) {
  const c = scrollC[d.id], [w, h, dpr] = sizeCanvas(c), g = c.getContext("2d"), t = d.track;
  g.fillStyle = "#0c0e13"; g.fillRect(0, 0, w, h);
  if (!t) return;
  const pos = d.audio.currentTime || 0, pxs = w / d.zoom, cx = w / 2;
  const w0 = d.wave;
  if (w0) {
    const n = w0.low.length, col = Math.max(1, Math.round(2 * dpr));
    for (let x = 0; x < w; x += col) {
      const tt = pos + (x + col / 2 - cx) / pxs, i = Math.floor((tt - w0.t0) * w0.fps);
      if (i < 0 || i >= n) continue;
      const l = w0.low[i], m = w0.mid[i], hi = w0.high[i];
      const amp = Math.min(1, (l * 0.45 + m * 0.55 + hi * 0.4) / 255 * 1.12);
      const wl = Math.pow(l / 255, 1.6) + 1e-3, wm = Math.pow(m / 255, 1.6) + 1e-3, wh = Math.pow(hi / 255, 1.6) + 1e-3, ws = wl + wm + wh;
      const white = Math.min(l, m, hi) / 255 * 0.7, br = 0.6 + 0.4 * amp;
      const mix = i2 => (BAND_L[i2] * wl + BAND_M[i2] * wm + BAND_H[i2] * wh) / ws;
      const ch = i2 => Math.min(255, (mix(i2) * (1 - white) + 255 * white) * br) | 0;
      g.globalAlpha = x < cx ? 0.5 : 0.95;
      g.fillStyle = `rgb(${ch(0)},${ch(1)},${ch(2)})`;
      const bh = Math.max(2 * dpr, amp * (h - 8 * dpr)); g.fillRect(x, (h - bh) / 2, col, bh);
    }
    g.globalAlpha = 1;
  }
  // beat grid
  const P = t.period, k0 = Math.ceil((pos - d.zoom / 2 - t.first_beat) / P);
  for (let k = k0; t.first_beat + k * P <= pos + d.zoom / 2; k++) {
    const x = Math.round(cx + (t.first_beat + k * P - pos) * pxs), bar = ((k - t.downbeat_index) % 4 + 4) % 4 === 0;
    g.fillStyle = bar ? "rgba(255,255,255,.55)" : "rgba(255,255,255,.16)"; g.fillRect(x, 0, bar ? Math.max(1, dpr) : 1, bar ? h : h * 0.3);
  }
  // playhead
  g.fillStyle = d.color; g.fillRect(Math.round(cx) - dpr, 0, 2 * dpr, h);
  g.beginPath(); g.moveTo(cx - 6 * dpr, 0); g.lineTo(cx + 6 * dpr, 0); g.lineTo(cx, 7 * dpr); g.fill();
  if (!w0) { g.fillStyle = "#586073"; g.font = `${12 * dpr}px sans-serif`; g.textAlign = "left"; g.fillText("Reading waveform…", 32 * dpr, h / 2 + 4 * dpr); }
}
function drawOver(d) {
  const c = overC[d.id], [w, h] = sizeCanvas(c), g = c.getContext("2d"), t = d.track;
  g.fillStyle = "#0a0b0f"; g.fillRect(0, 0, w, h);
  if (!t) return;
  const n = t.peaks.length, dur = d.audio.duration || t.duration, px = (d.audio.currentTime || 0) / dur * w;
  for (let x = 0; x < w; x++) {
    const p = t.peaks[Math.min(n - 1, Math.floor(x / w * n))], bh = Math.max(1, p * h * 0.9);
    g.globalAlpha = x < px ? 0.95 : 0.4; g.fillStyle = d.color; g.fillRect(x, (h - bh) / 2, 1, bh);
  }
  g.globalAlpha = 1; g.fillStyle = "#fff"; g.fillRect(Math.round(px), 0, 2, h);
}
for (const id of ["A", "B"]) {
  const d = decks[id], sc = scrollC[id];
  overC[id].addEventListener("click", e => { if (!d.audio.duration) return; const r = overC[id].getBoundingClientRect(); d.audio.currentTime = (e.clientX - r.left) / r.width * d.audio.duration; });
  sc.addEventListener("wheel", e => { e.preventDefault(); d.zoom = Math.min(40, Math.max(3, d.zoom * (e.deltaY > 0 ? 1.15 : 1 / 1.15))); }, { passive: false });
  let x0 = null;
  sc.addEventListener("pointerdown", e => { x0 = e.clientX; sc.setPointerCapture(e.pointerId); });
  sc.addEventListener("pointermove", e => { if (x0 == null || !d.track) return; const pxs = sc.getBoundingClientRect().width / d.zoom; d.audio.currentTime = Math.max(0, d.audio.currentTime - (e.clientX - x0) / pxs); x0 = e.clientX; });
  sc.addEventListener("pointerup", () => { x0 = null; });
}
(function frame() {
  for (const id of ["A", "B"]) {
    const d = decks[id]; d.tick(); drawScroll(d); drawOver(d);
    const segs = vuEls[id], on = Math.round(Math.min(1, d.level * 1.5) * segs.length);
    segs.forEach((s, i) => s.classList.toggle("on", i < on));
  }
  requestAnimationFrame(frame);
})();

/* ============================================================ library browser */
function setSource(s) {
  state.source = s; state.q = "";
  renderSide(); renderLib();
  if (s.type === "spotify") loadSpotifyRows(s.id);
  if (s.type === "folder") loadFolderFiles();
}
function note(text, ...extra) { return el("div", { class: "sidenote" }, text, ...extra); }
function renderSide() {
  const side = $("#side"); side.replaceChildren();
  const src = (label, count, on, onclick, cls = "") => el("button", { class: "src" + (on ? " on " : " ") + cls, onclick }, el("span", { title: label, text: label }), count != null ? el("em", { text: String(count) }) : null);
  const s = state.source;
  side.append(el("div", { class: "sgroup", text: "Your songs" }), src("Library", state.tracks.length, s.type === "library", () => setSource({ type: "library" })));
  side.append(el("div", { class: "sgroup", text: "Spotify" }));
  if (!state.sp.configured) side.append(note("Not set up yet. Put your Client ID in spotify_config.json and restart the app."));
  else if (!state.sp.logged_in) side.append(note("Use Log in with Spotify at the top to pick songs from your playlists."));
  else if (state.sp.error) side.append(note(state.sp.error));
  else if (!state.sp.playlists) side.append(note("Loading playlists…"));
  else for (const p of state.sp.playlists) side.append(src(p.name, p.tracks, s.type === "spotify" && s.id === p.id, () => p.readable && setSource({ type: "spotify", id: p.id, name: p.name }), p.readable ? "" : "locked"));
  side.append(el("div", { class: "sgroup", text: "Music folder" }));
  const f = state.folder;
  if (!f.path) side.append(note("Link the folder where your song files live. Songs you pick on Spotify are found there automatically.", el("div", { class: "row" }, el("button", { text: "Choose folder", onclick: openFolderDialog }))));
  else side.append(src(baseName(f.path), f.scanning ? "…" : f.count, s.type === "folder", () => setSource({ type: "folder" })),
    note(f.scanning ? `Scanning ${f.scanned} of ${f.total}…` : f.path, el("div", { class: "row" }, el("button", { text: "Change", onclick: openFolderDialog }), el("button", { text: "Unlink", onclick: unlinkFolder }))));
}

function renderLib() { renderTools(); renderTable(); }
function renderTools() {
  const tools = $("#tools"), s = state.source; tools.replaceChildren();
  const search = el("input", { type: "search", placeholder: "Search", "aria-label": "Search songs", value: state.q });
  search.addEventListener("input", () => { state.q = search.value; if (s.type === "folder") { clearTimeout(search._t); search._t = setTimeout(loadFolderFiles, 200); } else renderTable(); });
  const info = el("span", { class: "info", id: "libInfo" });
  tools.append(search, info);
  if (s.type === "library") {
    info.textContent = `${state.tracks.length} ${state.tracks.length === 1 ? "song" : "songs"} analysed`;
    tools.append(el("button", { text: "Add all to mashup", onclick: () => { state.queue = state.tracks.map(t => t.id); renderQueue(); renderTable(); } }),
      el("button", { text: "Add songs", onclick: () => $("#fileInput").click() }));
  } else if (s.type === "spotify") {
    const rows = state.sp.rows[s.id];
    if (Array.isArray(rows)) {
      const have = rows.filter(r => r.status === "library").length, fold = rows.filter(r => r.status === "folder");
      info.textContent = `${s.name}: ${have} ready, ${fold.length} in your folder, ${rows.length - have - fold.length} need a file`;
      if (fold.length) tools.append(el("button", { class: "go", text: `Add ${fold.length} from your folder`, onclick: () => importRows(fold) }));
      if (have) tools.append(el("button", { text: "Add ready songs to mashup", onclick: () => { rows.filter(r => r.status === "library").forEach(r => { if (!state.queue.includes(r.local_id)) state.queue.push(r.local_id); }); renderQueue(); renderTable(); } }));
    } else info.textContent = "Loading…";
  } else {
    const f = state.folder;
    info.textContent = f.scanning ? `Scanning ${f.scanned} of ${f.total}…` : `${state.folderTotal} ${state.folderTotal === 1 ? "file" : "files"}${state.q ? " match" : ""}${state.folderTotal > state.folderFiles.length ? `, showing ${state.folderFiles.length}` : ""}`;
  }
}
const matches = (q, ...fields) => !q || fields.join(" ").toLowerCase().includes(q.toLowerCase());
const th = (t, n) => el("th", { class: n ? "n" : "", text: t });
function tableShell(cols, rows, empty) {
  const tw = $("#tw"); tw.replaceChildren();
  if (!rows.length) { tw.append(empty); return; }
  tw.append(el("table", {}, el("thead", {}, el("tr", {}, cols)), el("tbody", {}, rows)));
}
function renderTable() {
  const s = state.source;
  if (s.type === "library") return tableLibrary();
  if (s.type === "spotify") return tableSpotify();
  return tableFolder();
}
function loadedBadges(id) { return ["A", "B"].filter(k => decks[k].track && decks[k].track.id === id).map(k => el("span", { class: "lbadge " + k.toLowerCase(), text: k })); }
function deckButtons(t) {
  return [el("button", { class: "mini hw", title: "Load to deck A", text: "A", onclick: () => decks.A.load(t) }), el("button", { class: "mini hw", title: "Load to deck B", text: "B", onclick: () => decks.B.load(t) }),
    el("button", { class: "mini", title: "Add or remove in the AI mashup", text: state.queue.includes(t.id) ? "In mashup" : "Add to mashup", onclick: () => toggleQueue(t.id) })];
}
function tableLibrary() {
  const rows = state.tracks.filter(t => matches(state.q, t.title, t.artist, t.name, t.key.camelot)).map(t => {
    const tr = el("tr", { class: state.queue.includes(t.id) ? "sel" : "", draggable: "true", title: "Drag onto a deck, or double-click to load" },
      el("td", {}, loadedBadges(t.id), t.title || t.name), el("td", { class: "t2", text: t.artist }),
      el("td", { class: "n num", text: t.bpm.toFixed(1) }), el("td", { class: "fit" }, keyChip(t.key)), el("td", { class: "n num", text: fmt(t.duration) }),
      el("td", { class: "fit" }, el("div", { class: "acts" }, deckButtons(t), el("button", { class: "mini ghost", title: t.linked ? "Remove from the library (your file stays where it is)" : "Remove from the library", "aria-label": "Remove " + t.name, text: "Remove", onclick: () => removeTrack(t) }))));
    tr.addEventListener("dragstart", e => { e.dataTransfer.setData("application/x-mashup-track", t.id); e.dataTransfer.effectAllowed = "copy"; });
    tr.addEventListener("dblclick", () => (decks.A.track && !decks.B.track ? decks.B : decks.A).load(t));
    return tr;
  });
  tableShell([th("Title"), th("Artist"), th("BPM", 1), th("Key"), th("Time", 1), th("")], rows,
    el("div", { class: "empty" }, el("b", { text: state.tracks.length ? "No songs match your search" : "Your library is empty" }), state.tracks.length ? "" : "Drop audio files here, press Add songs, or link your music folder and pick songs from Spotify."));
}
function tableSpotify() {
  const s = state.source, rows = state.sp.rows[s.id];
  if (rows && rows.error) return tableShell([], [], el("div", { class: "empty" }, el("b", { text: "Couldn't read this playlist" }), el("span", { class: "errtxt", text: rows.error })));
  if (!rows) return tableShell([], [], el("div", { class: "empty", text: "Loading songs from Spotify…" }));
  const trs = rows.filter(r => matches(state.q, r.title, r.artist)).map(r => {
    const t = r.status === "library" ? byId(r.local_id) : null;
    let status, act;
    if (r.status === "library" && t) { status = el("span", { class: "chip ok", text: "In library" }); act = el("div", { class: "acts" }, deckButtons(t)); }
    else if (r.status === "folder") { status = el("span", { class: "chip folder", title: r.file, text: "In your folder" }); act = el("div", { class: "acts" }, el("button", { class: "mini", text: "Add to library", onclick: () => importRows([r]) })); }
    else { status = el("span", { class: "dz", title: "Choose the audio file for this song", text: "Needs a file. Drop it here or browse", onclick: () => pickFileFor(r) }); act = ""; }
    const tr = el("tr", {}, el("td", {}, t ? loadedBadges(t.id) : "", r.title), el("td", { class: "t2", text: r.artist }), el("td", { class: "fit" }, status), el("td", { class: "fit" }, act));
    if (r.status === "missing") {
      tr.addEventListener("dragover", e => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); tr.classList.add("dragover"); } });
      tr.addEventListener("dragleave", () => tr.classList.remove("dragover"));
      tr.addEventListener("drop", e => { e.preventDefault(); tr.classList.remove("dragover"); if (e.dataTransfer.files[0]) attachFile(r, e.dataTransfer.files[0]); });
    }
    return tr;
  });
  tableShell([th("Title"), th("Artist"), th("Audio file"), th("")], trs, el("div", { class: "empty" }, el("b", { text: rows.length ? "No songs match your search" : "This playlist has no songs we can read" })));
}
function tableFolder() {
  const have = inLibrary();
  const trs = state.folderFiles.map(f => {
    const pid = f.id, added = have.has(pid);
    return el("tr", {}, el("td", { text: f.title }), el("td", { class: "t2", text: f.artist }), el("td", { class: "t2", text: f.file }),
      el("td", { class: "fit" }, added ? el("span", { class: "chip ok", text: "In library" }) : el("button", { class: "mini", text: "Add to library", onclick: () => importRows([{ folder_id: f.id }]) })));
  });
  tableShell([th("Title"), th("Artist"), th("File"), th("")], trs,
    el("div", { class: "empty" }, el("b", { text: state.folder.scanning ? "Scanning your folder…" : "No songs found" }), state.folder.scanning ? "" : "This folder has no audio files yet. Choose another folder from the sidebar."));
}

/* ---------- library actions ---------- */
async function removeTrack(t) {
  await api("/api/tracks/" + t.id, { method: "DELETE" });
  for (const d of Object.values(decks)) if (d.track && d.track.id === t.id) { d.audio.pause(); }
  toast(`Removed "${t.title || t.name}" from the library.`); await loadTracks();
}
function toggleQueue(id) { state.queue = state.queue.includes(id) ? state.queue.filter(x => x !== id) : [...state.queue, id]; renderQueue(); renderTable(); }

async function uploadFiles(files, alias) {
  if (!files.length) return [];
  toast(`Analysing ${files.length} ${files.length === 1 ? "song" : "songs"}: tempo, key and beat grid…`, "", 0);
  const fd = new FormData(); files.forEach(f => fd.append("files", f));
  if (alias) { fd.append("alias_title", alias.title); fd.append("alias_artist", alias.artist || ""); }
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    for (const t of r.added) if (!state.queue.includes(t.id)) state.queue.push(t.id);
    await loadTracks();
    if (r.errors.length) toast(r.errors.map(e => `${e.file}: ${e.error}`).join(". "), "err", 6000);
    else toast(`Added ${r.added.length} ${r.added.length === 1 ? "song" : "songs"} to the library.`);
    return r.added;
  } catch (e) { toast("Upload failed: " + e.message, "err", 6000); return []; }
}
$("#fileInput").addEventListener("change", e => { uploadFiles([...e.target.files]); e.target.value = ""; });
$("#lib").addEventListener("dragover", e => { if ([...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
$("#lib").addEventListener("drop", e => { if (e.defaultPrevented) return; if (e.dataTransfer.files.length) { e.preventDefault(); uploadFiles([...e.dataTransfer.files]); } });

function pickFileFor(row) {
  const inp = document.createElement("input"); inp.type = "file"; inp.accept = "audio/*,.flac,.m4a,.aiff,.aif,.opus";
  inp.onchange = () => { if (inp.files[0]) attachFile(row, inp.files[0]); }; inp.click();
}
async function attachFile(row, file) {
  const added = await uploadFiles([file], { title: row.title, artist: row.artist });
  if (added.length) await refreshSpotify();
}
async function importRows(rows) {
  const items = rows.map(r => ({ folder_id: r.folder_id || r.id, title: r.title, artist: r.artist })).filter(i => i.folder_id);
  try {
    let job = await post("/api/import", { items });
    while (job.status === "running") { toast(`Adding songs: ${job.message}`, "", 0); await new Promise(r => setTimeout(r, 500)); job = await api("/api/job/" + job.id); }
    for (const t of job.added) if (!state.queue.includes(t.id)) state.queue.push(t.id);
    await loadTracks(); await refreshSpotify();
    if (job.errors.length) toast(job.errors.map(e => `${e.file}: ${e.error}`).join(". "), "err", 6000);
    else toast(`Added ${job.added.length} ${job.added.length === 1 ? "song" : "songs"} from your folder.`);
  } catch (e) { toast("Couldn't add songs: " + e.message, "err", 6000); }
}

/* ============================================================ Spotify */
async function initSpotify() {
  const head = $("#spHead"); head.replaceChildren();
  let st; try { st = await api("/api/spotify/status"); } catch { return; }
  Object.assign(state.sp, st);
  if (!st.configured) head.append(el("span", { class: "msg", text: "Spotify not set up" }));
  else if (!st.logged_in) head.append(el("a", { class: "splogin", href: "/auth/spotify/login", text: "Log in with Spotify" }));
  else {
    head.append(el("div", { class: "sp-ok" }, "Spotify connected", el("a", { class: "ghost btn", href: "/auth/spotify/logout", text: "Log out" })));
    try { state.sp.playlists = await api("/api/spotify/playlists"); } catch (e) { state.sp.error = e.message; }
  }
  renderSide();
}
async function loadSpotifyRows(id) {
  if (state.sp.rows[id] === undefined) { state.sp.rows[id] = null; renderLib(); }
  await refreshSpotify(id);
}
async function refreshSpotify(id) {
  const s = state.source; id = id || (s.type === "spotify" ? s.id : null); if (!id) return;
  try { state.sp.rows[id] = await api("/api/spotify/playlist/" + id); } catch (e) { state.sp.rows[id] = { error: e.message }; }
  if (state.source.type === "spotify" && state.source.id === id) renderLib();
}

/* ============================================================ music folder */
async function pollFolder() {
  try {
    const was = state.folder.scanning; state.folder = await api("/api/folder");
    const f = state.folder; $("#folderLabel").textContent = !f.path ? "Link music folder" : f.scanning ? `Scanning ${f.scanned}/${f.total}` : `${baseName(f.path)}, ${f.count} songs`;
    renderSide();
    if (state.source.type === "folder") { renderTools(); if (was && !f.scanning) loadFolderFiles(); }
    if (was && !f.scanning) { refreshSpotify(); }
    if (f.scanning) setTimeout(pollFolder, 700);
  } catch {}
}
async function loadFolderFiles() {
  try { const r = await api("/api/folder/files?limit=1000&q=" + encodeURIComponent(state.q)); state.folderFiles = r.files; state.folderTotal = r.total; renderLib(); } catch {}
}
async function unlinkFolder() { await api("/api/folder", { method: "DELETE" }); if (state.source.type === "folder") state.source = { type: "library" }; state.folderFiles = []; await pollFolder(); await refreshSpotify(); renderLib(); }

const dlg = $("#folderDlg"); let dirNow = "";
async function fsLoad(path) {
  try {
    const r = await api("/api/fs?path=" + encodeURIComponent(path || "")); dirNow = r.path; $("#dPath").value = r.path;
    $("#dShort").replaceChildren(...[...r.shortcuts, ...r.drives].map(s => el("button", { text: s.name, onclick: () => fsLoad(s.path) })));
    const list = $("#dList"); list.replaceChildren();
    if (r.parent) list.append(el("button", { text: "..  (up one level)", onclick: () => fsLoad(r.parent) }));
    for (const d of r.dirs) list.append(el("button", { text: d, onclick: () => fsLoad(r.path.replace(/[\\/]+$/, "") + (r.path.includes("\\") ? "\\" : "/") + d) }));
    if (!r.dirs.length) list.append(el("div", { class: "empty", text: "No subfolders here" }));
    $("#dInfo").textContent = `${r.audio_files} audio ${r.audio_files === 1 ? "file" : "files"} directly in this folder`;
  } catch (e) { $("#dInfo").textContent = e.message; }
}
function openFolderDialog() { dlg.showModal(); fsLoad(state.folder.path || ""); }
$("#folderBtn").addEventListener("click", openFolderDialog);
$("#dCancel").addEventListener("click", () => dlg.close());
$("#dForm").addEventListener("submit", e => { e.preventDefault(); fsLoad($("#dPath").value); });
$("#dUse").addEventListener("click", async () => {
  try { await post("/api/folder", { path: dirNow }); dlg.close(); await pollFolder(); setSource({ type: "folder" }); toast("Scanning your music folder. You can keep working while it reads."); }
  catch (e) { $("#dInfo").textContent = e.message; }
});

/* ============================================================ AI panel */
const CHIPS = ["Blow my mind", "Repeat the hook, then layer the next song on top", "Build the energy up", "Keep it clean and smooth", "About 3 minutes", "Keep original tempo"];
for (const c of CHIPS) $("#chips").append(el("button", { text: c, onclick: () => { const r = $("#req"); r.value = (r.value.trim() ? r.value.trim().replace(/[.,]$/, "") + ", " : "") + (r.value.trim() ? c.toLowerCase() : c); } }));
$("#aiToggle").addEventListener("click", () => $("#aiPanel").classList.toggle("open"));

function renderQueue() {
  const q = $("#queue"); q.replaceChildren();
  state.queue = state.queue.filter(byId);
  if (!state.queue.length) { q.append(el("div", { class: "hint", text: "Press Add to mashup on songs in the library. You need two or more." })); return; }
  state.queue.forEach((id, i) => { const t = byId(id); q.append(el("div", { class: "qi" }, el("i", { text: i + 1 }), el("b", { title: t.title || t.name, text: t.title || t.name }),
    el("div", { class: "ctl2" }, el("button", { "aria-label": "Move earlier", title: "Move earlier", text: "↑", onclick: () => moveQ(i, -1) }), el("button", { "aria-label": "Move later", title: "Move later", text: "↓", onclick: () => moveQ(i, 1) }), el("button", { "aria-label": "Remove from mashup", title: "Remove", text: "×", onclick: () => toggleQueue(id) })))); });
}
function moveQ(i, d) { const j = i + d; if (j < 0 || j >= state.queue.length) return; [state.queue[i], state.queue[j]] = [state.queue[j], state.queue[i]]; $("#pOrder").value = "keep"; renderQueue(); }
function formParams() {
  const p = {};
  if ($("#pCre").value) p.creativity = $("#pCre").value;
  if ($("#pStyle").value) p.style = $("#pStyle").value; if ($("#pOrder").value) p.order = $("#pOrder").value; if ($("#pEnergy").value) p.energy = $("#pEnergy").value;
  if ($("#pBpm").value) p.target_bpm = parseFloat($("#pBpm").value); if ($("#pLen").value) p.total_seconds = parseFloat($("#pLen").value) * 60; if ($("#pKey").value === "off") p.key_match = false;
  return p;
}
let lastReq = null;
async function planNow(overrides) {
  const msg = $("#planMsg"); msg.className = "msg"; $("#planHint").textContent = "";
  if (state.queue.length < 2) { msg.className = "msg err"; msg.textContent = "Add at least two songs to the mashup first."; return; }
  msg.textContent = "Planning…"; $("#planBtn").disabled = true;
  try {
    if (!overrides) {
      state.hooks = {}; state.hookTimes = state.hookTimes || {};      // merge points the user pointed at survive a fresh plan
      lastReq = { track_ids: [...state.queue], requirements: $("#req").value, params: formParams() };
      if (Object.keys(state.hookTimes).length) overrides = { hook_times: state.hookTimes };
    }
    const r = await post("/api/plan", { ...lastReq, overrides });
    state.plan = r.plan;
    const bits = Object.entries(r.parsed).map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "number" && k === "start_with" || k === "end_with" ? (byId(lastReq.track_ids[v]) || {}).title || v : v}`);
    msg.textContent = bits.length ? `Understood (${r.parsed_by === "llm" ? "AI" : "keyword rules"}): ${bits.join(", ")}` : "";
    $("#planHint").textContent = r.hint || "";
    renderPlan();
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
  $("#planBtn").disabled = false;
}
$("#planBtn").addEventListener("click", () => planNow(null));
const PAL = ["#f4b21b", "#19b5b0", "#ff4f87", "#6fd3a0", "#ffd166", "#ff8aa8", "#7aa7ff", "#ffb86b"];
const MOVE = { blend: "Blend", layer: "Hook layer", drop: "Drop" };
const MOVE_COL = { blend: "#7aa7ff", layer: "#ff4f87", drop: "#ff6b6b", repeat: "#f4b21b", roll: "#f4b21b", start: "#a096ab" };
const scoreColor = s => (s >= 70 ? "var(--ok)" : s >= 40 ? "var(--warn)" : "var(--bad)");
function replanWithMoves() { planNow({ moves: state.plan.moves.map(m => ({ type: m.type, bars: m.bars, fx: m.fx || [] })), hooks: state.hooks, hook_times: state.hookTimes || {} }); }
function hear(t, time) {   // load the song on deck A and start playing at `time`
  decks.A.load(t);
  decks.A.audio.addEventListener("loadedmetadata", () => { decks.A.audio.currentTime = Math.max(0, time - 0.05); decks.A.audio.play().catch(() => {}); }, { once: true });
}
const SEC_COL = { intro: "#4c4258", verse: "#7a6f87", hook: "#ff4f87", break: "#2f2838", outro: "#4c4258" };
function sectionStrip(it, t) {
  const row = el("div", { class: "secs", "aria-label": `Sections of ${it.name}` });
  it.sections.forEach(sc => {
    const chosen = sc.start === it.hook_bar, cand = it.hook_candidates.includes(sc.start);
    row.append(el("button", { class: "sec" + (chosen ? " pick" : "") + (cand ? " cand" : ""), style: `flex:${sc.bars} 1 0;background:${SEC_COL[sc.label]};opacity:${0.55 + 0.45 * Math.min(1, sc.energy)}`,
      title: `${sc.label}, bars ${sc.start + 1}-${sc.start + sc.bars}. Click to use this as the hook` + (cand && !chosen ? " (also a strong candidate)" : ""),
      onclick: () => { state.hooks[it.track_id] = sc.start; if (state.hookTimes) delete state.hookTimes[it.track_id]; replanWithMoves(); } }));
  });
  const hearBtn = el("button", { class: "mini hw", text: "Hear hook", title: "Play the hook the AI picked", disabled: it.hook_time == null, onclick: () => hear(t, it.hook_time) });
  return el("div", { class: "secrow" }, row, hearBtn);
}
function renderPlan() {
  const host = $("#plan"); host.replaceChildren(); const plan = state.plan; if (!plan) return;
  const T = plan.total_bars;
  host.append(el("div", { class: "msg num", style: "margin-bottom:6px", text: `${plan.items.length} songs · ${fmt(plan.duration)} · ${plan.tempo_range[0] === plan.tempo_range[1] ? plan.tempo_range[0].toFixed(0) : plan.tempo_range[0].toFixed(0) + "–" + plan.tempo_range[1].toFixed(0)} BPM · ${T} bars` }));
  const arr = el("div", { class: "arr", "aria-label": "Arrangement" });
  plan.items.forEach((it, i) => {
    const lane = el("div", { class: "lane" });
    plan.clips.filter(c => c.item === i).forEach(c => lane.append(el("div", { class: "blk" + (c.kind === "repeat" ? " rep" : ""), style: `left:${c.out_bar / T * 100}%;width:${c.bars / T * 100}%;background:${PAL[i % PAL.length]}`, title: it.name, text: c.kind === "repeat" ? "×2" : it.name })));
    arr.append(lane);
  });
  plan.moves.forEach((m, k) => { if (!m.bars) return; const o = plan.items[k + 1].start_bar; arr.append(el("div", { class: "ovl", style: `left:${o / T * 100}%;width:${m.bars / T * 100}%` })); });
  host.append(arr);
  if (plan.notes.length) host.append(el("div", { class: "notes" }, el("b", { text: "What the AI is doing" }), el("ul", {}, ...plan.notes.map(n => el("li", { text: n })))));
  plan.items.forEach((it, i) => {
    const t = Math.round(it.max_tempo_change * 1000) / 10;
    host.append(el("div", { class: "pit" }, el("div", { class: "nm" }, el("i", { style: `background:${PAL[i % PAL.length]}`, text: i + 1 }), it.name),
      it.hook_bar != null ? sectionStrip(it, byId(it.track_id)) : "",
      el("div", { class: "badges" }, el("span", {}, el("b", { text: it.orig_bpm.toFixed(1) }), " BPM", it.mult !== 1 ? ` (felt ${it.mult === 2 ? "double" : "half"}-time)` : "", t >= 0.1 ? `, up to ${t}% tempo change` : ", natural tempo"),
        el("span", {}, "key ", el("b", { text: it.orig_key }), it.semitones ? [" to ", el("b", { text: it.key_after }), ` (${it.semitones > 0 ? "+" : ""}${it.semitones})`] : ""), el("span", { text: `plays ${it.plays}, ${it.bars_played} bars` }))));
    if (i < plan.moves.length) {
      const m = plan.moves[i], c1 = plan.clips.filter(c => c.item === i).pop(), c2 = plan.clips.find(c => c.item === i + 1);
      const maxB = Math.max(1, Math.min(32, c1.bars, c2.bars)), opts = [1, 2, 4, 8, 16, 32].filter(b => b <= maxB);
      const sel = el("select", { "aria-label": `Move ${i + 1} type`, onchange: e => { m.type = e.target.value; if (m.type === "drop") m.bars = 0; else if (!m.bars) m.bars = 8; replanWithMoves(); } }, ...Object.keys(MOVE).map(x => el("option", { value: x, selected: x === m.type, text: MOVE[x] })));
      const row = el("div", { class: "trn" }, el("span", { class: "mdot", style: `background:${MOVE_COL[m.type]}` }), sel);
      if (m.bars) { if (!opts.includes(m.bars)) opts.push(m.bars); opts.sort((a, b) => a - b); row.append(el("select", { "aria-label": `Move ${i + 1} length`, onchange: e => { m.bars = +e.target.value; replanWithMoves(); } }, ...opts.map(b => el("option", { value: b, selected: b === m.bars, text: `${b} ${b === 1 ? "bar" : "bars"}` })))); }
      row.append(el("select", { "aria-label": `Move ${i + 1} effect`, title: "Effect on this join", onchange: e => { m.fx = e.target.value ? [e.target.value] : []; replanWithMoves(); } },
        ...[["", "no fx"], ["sweep", "filter sweep"], ["reverb", "reverb tail"], ["tapestop", "tape stop"], ["backspin", "backspin"]].map(([v, l]) => el("option", { value: v, selected: ((m.fx || [])[0] || "") === v, text: l }))));
      row.append(el("span", { class: "score", style: `background:${scoreColor(m.score)}`, title: "How well tempo and key fit before any adjustment", text: Math.round(m.score) }));
      host.append(row, el("div", { class: "why", text: m.why }));
    }
  });
  for (const w of plan.warnings) host.append(el("div", { class: "warn", text: w }));
  host.append(el("div", { style: "margin-top:10px;display:flex;gap:10px;align-items:center" }, el("button", { class: "aibtn", id: "renderBtn", text: "Render mashup", onclick: renderMix })));
  host.append(el("div", { class: "pbar hidden", id: "pbar" }, el("i")), el("div", { class: "msg", id: "renderMsg", role: "status", style: "margin-top:4px" }));
}
async function renderMix() {
  const btn = $("#renderBtn"), bar = $("#pbar"), msg = $("#renderMsg");
  btn.disabled = true; bar.classList.remove("hidden"); msg.className = "msg"; msg.textContent = "Starting…";
  try {
    let job = await post("/api/render", { plan: state.plan });
    while (job.status === "running") { await new Promise(r => setTimeout(r, 400)); job = await api("/api/job/" + job.id); $("i", bar).style.width = Math.round((job.progress || 0) * 100) + "%"; msg.textContent = job.message || ""; }
    if (job.status !== "done") throw new Error(job.message || "render failed");
    msg.textContent = "Done. It is on the main panel."; showMash(job);
  } catch (e) { msg.className = "msg err"; msg.textContent = "Render failed: " + e.message; }
  btn.disabled = false;
}

/* ============================================================ mashup view (main panel) */
const mash = { job: null, plan: null, bs: [], dur: 0, raf: 0 };
const mixA = () => $("#mixAudio");
function setView(v) {
  const m = v === "mash" && !!mash.job;
  $("#stage").classList.toggle("mash", m);
  $("#vDecks").classList.toggle("on", !m); $("#vMash").classList.toggle("on", m);
  $("#vDecks").setAttribute("aria-selected", String(!m)); $("#vMash").setAttribute("aria-selected", String(m));
  if (!m && mash.job) { mixA().pause(); }
  if (m) requestAnimationFrame(drawMash);
}
$("#vDecks").addEventListener("click", () => setView("decks")); $("#vMash").addEventListener("click", () => setView("mash"));
const barAt = t => {   // time (s) -> fractional bar index
  const b = mash.bs; let lo = 0, hi = b.length - 2;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (b[mid] <= t) lo = mid; else hi = mid - 1; }
  return lo + Math.min(1, Math.max(0, (t - b[lo]) / (b[lo + 1] - b[lo])));
};
const timeAt = bar => { const k = Math.max(0, Math.min(mash.bs.length - 2, Math.floor(bar))); return mash.bs[k] + (bar - k) * (mash.bs[k + 1] - mash.bs[k]); };
function showMash(job) {
  mash.job = job; mash.plan = job.plan; mash.bs = job.bar_starts; mash.dur = job.duration;
  const a = mixA(); a.src = job.url;
  $("#dl").href = job.url + "?download=1"; $("#dl").setAttribute("download", "mashup.mp3");
  const pl = mash.plan, kinds = {}; pl.moves.forEach(m => kinds[MOVE[m.type]] = (kinds[MOVE[m.type]] || 0) + 1);
  $("#mMeta").textContent = `${fmt(job.duration)} · ${pl.total_bars} bars · ${Object.entries(kinds).map(([k, v]) => v + " " + k.toLowerCase()).join(", ")}`;
  $("#vMash").disabled = false;
  buildEvents(); setView("mash");
}
function buildEvents() {
  const host = $("#mEvents"); host.replaceChildren();
  mash.plan.events.forEach((e, i) => host.append(el("button", { class: "ev", "data-i": i, onclick: () => { const a = mixA(); a.currentTime = timeAt(Math.max(0, e.bar - 2)); a.play(); } },
    el("span", { class: "evb num", text: "Bar " + (e.bar + 1) }), el("span", { class: "evk", style: `color:${MOVE_COL[e.kind] || "#8a90a0"}`, text: e.kind === "repeat" ? "HOOK" : e.kind.toUpperCase() }), el("span", { class: "evt", text: e.text }))));
}
$("#mPlay").addEventListener("click", () => { const a = mixA(); if (a.paused) a.play(); else a.pause(); });
mixA().addEventListener("play", () => { $("#mPlay").textContent = "Pause"; $("#mPlay").classList.add("on"); loop(); });
mixA().addEventListener("pause", () => { $("#mPlay").textContent = "Play"; $("#mPlay").classList.remove("on"); drawMash(); });
mixA().addEventListener("seeked", drawMash);
function loop() { cancelAnimationFrame(mash.raf); if (!mixA().paused) { drawMash(); mash.raf = requestAnimationFrame(loop); } }
const rgbOf = (l, m, hi) => {
  const wl = Math.pow(l / 255, 1.6) + 1e-3, wm = Math.pow(m / 255, 1.6) + 1e-3, wh = Math.pow(hi / 255, 1.6) + 1e-3, ws = wl + wm + wh, white = Math.min(l, m, hi) / 255 * 0.7;
  const c = i2 => Math.min(255, ((BAND_L[i2] * wl + BAND_M[i2] * wm + BAND_H[i2] * wh) / ws * (1 - white) + 255 * white)) | 0;
  return `rgb(${c(0)},${c(1)},${c(2)})`;
};
function laneWave(g, ln, x0, x1, y0, h, dpr, bar0, barPx, o) {
  // draw one clip's band peaks (16 per bar) between pixel x0..x1; position by bar so it works for both views
  const n = ln.low.length, step = Math.max(1, Math.round(barPx / 16)), mid = y0 + h / 2;
  for (let x = Math.max(0, Math.floor(x0)); x < Math.min(g.canvas.width, x1); x += step) {
    const i = Math.floor(((x - x0) / barPx) * 16); if (i < 0 || i >= n) continue;
    let l = 0, m = 0, hi = 0; const j1 = Math.min(n, i + Math.max(1, Math.ceil(step / barPx * 16)));
    for (let j = i; j < j1; j++) { l = Math.max(l, ln.low[j]); m = Math.max(m, ln.mid[j]); hi = Math.max(hi, ln.high[j]); }
    const amp = Math.min(1, (l * 0.45 + m * 0.55 + hi * 0.4) / 255 * 1.15); if (amp < 0.02) continue;
    const bh = Math.max(1.5 * dpr, amp * (h - 4 * dpr)); g.fillStyle = rgbOf(l, m, hi); g.fillRect(x, mid - bh / 2, Math.max(1, step - (step > 3 ? 1 : 0)), bh);
  }
}
function tag(g, text, x, y, maxW, dpr) {   // label on a dark chip so it stays readable over the waveform
  const w = Math.min(maxW, g.measureText(text).width + 8 * dpr); g.fillStyle = "rgba(12,14,19,.78)"; g.fillRect(x, y, w, 15 * dpr);
  g.fillStyle = "#e7e9ef"; g.fillText(text, x + 4 * dpr, y + 8 * dpr, Math.max(4, w - 8 * dpr));
}
function swapBar(m) { return m.type === "layer" ? 0.62 : 0.5; }
function drawZones(g, plan, xOfBar, y0, y1, dpr, fontPx) {
  const pl = plan;
  pl.moves.forEach((m, k) => {
    const o = pl.items[k + 1].start_bar, col = MOVE_COL[m.type];
    if (m.bars) { const xa = xOfBar(o), xb = xOfBar(o + m.bars); g.fillStyle = col + "26"; g.fillRect(xa, y0, xb - xa, y1 - y0); g.fillStyle = col; g.fillRect(xa, y0, Math.max(1, dpr), y1 - y0);
      const sx = xOfBar(o + swapBar(m) * m.bars); g.save(); g.strokeStyle = "rgba(255,255,255,.7)"; g.setLineDash([4 * dpr, 3 * dpr]); g.lineWidth = dpr; g.beginPath(); g.moveTo(sx, y0); g.lineTo(sx, y1); g.stroke(); g.restore(); }
    else { const x = xOfBar(o); g.fillStyle = col; g.fillRect(x - dpr, y0, 2 * dpr, y1 - y0); }
  });
  (pl.fx || []).filter(f => f.type === "riser").forEach(f => { const xa = xOfBar(f.out_bar), xb = xOfBar(f.out_bar + f.bars), gr = g.createLinearGradient(xa, 0, xb, 0); gr.addColorStop(0, "rgba(255,107,107,0)"); gr.addColorStop(1, "rgba(255,107,107,.45)"); g.fillStyle = gr; g.fillRect(xa, y0, xb - xa, y1 - y0); });
}
function drawMash() {
  if (!mash.job || !$("#stage").classList.contains("mash")) return;
  const a = mixA(), t = a.currentTime || 0, bar = barAt(t), pl = mash.plan, dpr = window.devicePixelRatio || 1;
  $("#mTime").textContent = `${fmt(t)} / ${fmt(mash.dur)}`;
  const k = Math.min(pl.total_bars - 1, Math.floor(bar)), beat = Math.min(4, 1 + Math.floor((bar - k) * 4));
  const act = pl.clips.filter(c => c.out_bar <= bar && bar < c.out_bar + c.bars).map(c => pl.items[c.item].name);
  const mv = pl.moves.find((m, i) => m.bars && bar >= pl.items[i + 1].start_bar && bar < pl.items[i + 1].start_bar + m.bars);
  $("#mPos").textContent = `Bar ${k + 1} · beat ${beat}  ${[...new Set(act)].join(" + ")}${mv ? " (" + MOVE[mv.type].toLowerCase() + ")" : ""}`;
  document.querySelectorAll("#mEvents .ev").forEach((e, i) => e.classList.toggle("cur", pl.events[i].bar <= bar && (pl.events[i + 1] ? pl.events[i + 1].bar > bar : true)));
  drawTimeline(bar, dpr); drawZoom(bar, dpr);
}
function drawTimeline(curBar, dpr) {
  const c = $("#mTL"), [w, h] = sizeCanvas(c), g = c.getContext("2d"), pl = mash.plan, N = pl.total_bars, n = pl.items.length;
  g.fillStyle = "#0c0e13"; g.fillRect(0, 0, w, h);
  const rh = 22 * dpr, lh = (h - rh) / n, xOf = b => timeAt(b) / mash.dur * w, fp = 11 * dpr;
  g.font = `600 ${fp}px Bahnschrift, "Segoe UI", system-ui, sans-serif`; g.textBaseline = "middle";
  // lanes
  for (let i = 0; i < n; i++) { g.fillStyle = i % 2 ? "#0e1118" : "#0b0d12"; g.fillRect(0, rh + i * lh, w, lh); }
  pl.clips.forEach((cl, ci) => {
    const it = cl.item, xa = xOf(cl.out_bar), xb = xOf(cl.out_bar + cl.bars), y0 = rh + it * lh;
    g.fillStyle = PAL[it % PAL.length] + "22"; g.fillRect(xa, y0 + 1, xb - xa, lh - 2);
    laneWave(g, mash.job.lanes[ci], xa, xb, y0, lh, dpr, cl.out_bar, (xb - xa) / cl.bars, cl.out_bar);
    g.fillStyle = PAL[it % PAL.length]; g.fillRect(xa, y0 + 1, xb - xa, 2 * dpr);
    tag(g, cl.kind === "repeat" ? "hook again" : pl.items[it].name, xa + 4 * dpr, y0 + 5 * dpr, Math.max(10, xb - xa - 8 * dpr), dpr);
  });
  drawZones(g, pl, xOf, rh, h, dpr);
  // ruler
  g.fillStyle = "#12151c"; g.fillRect(0, 0, w, rh);
  const stepsOpts = [1, 2, 4, 8, 16, 32, 64]; const barPx = w / N; const step = stepsOpts.find(s => s * barPx >= 46 * dpr) || 64;
  for (let b = 0; b < N; b++) { const x = xOf(b), major = b % step === 0; if (!major && barPx < 5 * dpr) continue; g.fillStyle = major ? "rgba(255,255,255,.55)" : "rgba(255,255,255,.18)"; g.fillRect(x, major ? rh * 0.5 : rh * 0.75, Math.max(1, dpr), major ? rh * 0.5 : rh * 0.25); if (major) { g.fillStyle = "#8a90a0"; g.fillText(String(b + 1), x + 3 * dpr, rh * 0.3); } }
  pl.moves.forEach((m, k) => { const o = pl.items[k + 1].start_bar, x = xOf(o), lab = (m.type === "drop" ? "DROP" : MOVE[m.type].toUpperCase() + " " + m.bars); const tw = g.measureText(lab).width + 8 * dpr; g.fillStyle = MOVE_COL[m.type]; g.fillRect(x, 0, tw, rh * 0.52); g.fillStyle = "#0c0e13"; g.fillText(lab, x + 4 * dpr, rh * 0.28); });
  const px = Math.round(curBar < N ? xOf(curBar) : w); g.fillStyle = "#fff"; g.fillRect(px - dpr, 0, 2 * dpr, h);
}
function drawZoom(curBar, dpr) {
  const c = $("#mZoom"), [w, h] = sizeCanvas(c), g = c.getContext("2d"), pl = mash.plan, span = 12, left = curBar - 3, bpx = w / span, xOfBar = b => (b - left) * bpx;
  g.fillStyle = "#0c0e13"; g.fillRect(0, 0, w, h);
  g.font = `600 ${11 * dpr}px Bahnschrift, "Segoe UI", system-ui, sans-serif`; g.textBaseline = "middle";
  const act = [...new Set(pl.clips.filter(c2 => c2.out_bar < left + span && c2.out_bar + c2.bars > left).map(c2 => c2.item))].sort((x, y) => x - y);
  const rh = 18 * dpr, lh = act.length ? (h - rh) / act.length : h - rh;
  act.forEach((it, r) => { g.fillStyle = r % 2 ? "#0e1118" : "#0b0d12"; g.fillRect(0, rh + r * lh, w, lh);
    pl.clips.forEach((cl, ci) => { if (cl.item !== it || cl.out_bar >= left + span || cl.out_bar + cl.bars <= left) return;
      const xa = xOfBar(cl.out_bar), xb = xOfBar(cl.out_bar + cl.bars), y0 = rh + r * lh;
      g.fillStyle = PAL[it % PAL.length] + "22"; g.fillRect(xa, y0 + 1, xb - xa, lh - 2); laneWave(g, mash.job.lanes[ci], xa, xb, y0, lh, dpr, 0, bpx, 0);
      g.fillStyle = PAL[it % PAL.length]; g.fillRect(xa, y0 + 1, xb - xa, 2 * dpr); });
    tag(g, pl.items[it].name, 6 * dpr, rh + r * lh + 5 * dpr, w * 0.4, dpr); });
  // grid: every beat, numbered bars
  const b0 = Math.floor(left), b1 = Math.ceil(left + span);
  for (let b = b0; b <= b1; b++) { if (b < 0 || b > pl.total_bars) continue; const x = Math.round(xOfBar(b)); g.fillStyle = "rgba(255,255,255,.5)"; g.fillRect(x, 0, Math.max(1, dpr), h); g.fillStyle = "#9aa1b2"; g.fillText(String(b + 1), x + 4 * dpr, rh * 0.5);
    for (let q = 1; q < 4; q++) { const xq = Math.round(xOfBar(b + q / 4)); g.fillStyle = "rgba(255,255,255,.13)"; g.fillRect(xq, rh, 1, h - rh); g.fillStyle = "rgba(255,255,255,.3)"; g.fillRect(xq, 0, 1, rh * 0.45); } }
  drawZones(g, pl, xOfBar, rh, h, dpr);
  pl.moves.forEach((m, k) => { const o = pl.items[k + 1].start_bar; const xa = xOfBar(o); if (xa > w || xOfBar(o + (m.bars || 1)) < 0) return;
    const lab = m.type === "drop" ? "DROP · next hook lands here" : `${MOVE[m.type].toUpperCase()} ${m.bars} bars · bass swaps on bar ${Math.round(o + swapBar(m) * m.bars) + 1}`;
    g.fillStyle = MOVE_COL[m.type]; const tw = g.measureText(lab).width + 10 * dpr, x = Math.max(2, Math.min(w - tw - 2, xa + 2)); g.fillRect(x, h - 17 * dpr, tw, 15 * dpr); g.fillStyle = "#0c0e13"; g.fillText(lab, x + 5 * dpr, h - 9.5 * dpr); });
  const px = Math.round(xOfBar(curBar)); g.fillStyle = "#fff"; g.fillRect(px - dpr, 0, 2 * dpr, h);
}
function seekFromCanvas(e, zoom) {
  const r = e.currentTarget.getBoundingClientRect(), f = (e.clientX - r.left) / r.width, a = mixA();
  if (zoom) { const cur = barAt(a.currentTime || 0); a.currentTime = timeAt(Math.max(0, cur - 3 + f * 12)); }
  else a.currentTime = f * mash.dur;
}
$("#mTL").addEventListener("click", e => seekFromCanvas(e, false)); $("#mZoom").addEventListener("click", e => seekFromCanvas(e, true));
window.addEventListener("resize", drawMash);

/* ============================================================ start */
(async function init() {
  await loadTracks(); initSpotify(); pollFolder();
  renderQueue(); renderLib();
})();
