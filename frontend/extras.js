"use strict";
/* Extras layered on top of app.js: hot cues, loops, keyboard + MIDI, live-set recording, plan undo,
   export/history/projects, Camelot wheel, setup health check.  Uses app.js globals ($, el, api, post, state, decks, ...). */

const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode: fine */ } },
};
function openDialog(title, body, wide) {
  const d = el("dialog", { class: "xdlg" + (wide ? " wide" : "") }, el("div", { class: "xh" }, el("b", { text: title }), el("button", { class: "ghost", "aria-label": "Close", text: "✕", onclick: () => d.close() })), body);
  d.addEventListener("close", () => d.remove()); document.body.append(d); d.showModal(); return d;
}

/* ============================================================ hot cues + loops */
const LOOP_SIZES = [1, 2, 4, 8, 16, 32];
for (const d of Object.values(decks)) {
  d.cues = [null, null, null, null]; d.loop = null;
  const pads = d.cues.map((_, i) => el("button", { class: "pad hw", "aria-label": `Deck ${d.id} hot cue ${i + 1}`, text: i + 1, title: "Click: set or jump. Shift-click or right-click: delete",
    onclick: e => cuePad(d, i, e.shiftKey), oncontextmenu: e => { e.preventDefault(); cuePad(d, i, true); } }));
  const loops = LOOP_SIZES.map(n => el("button", { class: "pad lp hw", "aria-label": `Deck ${d.id} loop ${n} beats`, text: n, title: `Loop ${n} beat${n > 1 ? "s" : ""} from the nearest beat`, onclick: () => toggleLoop(d, n) }));
  d.padEls = pads; d.loopEls = loops;
  d.root.append(el("div", { class: "xrow" }, el("span", { class: "xl", text: "Cues" }), ...pads, el("span", { class: "xl", text: "Loop" }), ...loops,
    el("button", { class: "pad hw", text: "Exit", title: "Leave the loop", onclick: () => toggleLoop(d, 0) }),
    el("button", { class: "pad merge hw", text: "⤓ Merge here", title: "Tell the AI: this exact moment (e.g. the repeated 'bar bar bar') is where this song should join. It builds the join around it.", onclick: () => mergeHere(d) })));
  const origLoad = d.load.bind(d);
  d.load = t => { origLoad(t); d.loop = null; d.root.querySelector(".merge")?.classList.toggle("set", !!(state.hookTimes && state.hookTimes[t.id])); d.cues = store.get("cues:" + t.id, [null, null, null, null]); paintPads(d); };
}
function mergeHere(d) {
  if (!d.track) return;
  state.hookTimes = state.hookTimes || {}; state.hookTimes[d.track.id] = Math.round(d.audio.currentTime * 100) / 100;
  delete state.hooks[d.track.id];
  d.root.querySelector(".merge").classList.add("set");
  if (state.plan && state.queue.includes(d.track.id)) { toast(`Merge point set at ${fmt(d.audio.currentTime)}. Re-planning…`); replanWithMoves(); }
  else toast(`Merge point set at ${fmt(d.audio.currentTime)}. The next plan will join "${d.track.title || d.track.name}" here.`);
}
function paintPads(d) {
  d.padEls.forEach((b, i) => { b.classList.toggle("set", d.cues[i] != null); b.title = d.cues[i] != null ? `Jump to ${fmt(d.cues[i])}. Shift-click to delete` : "Set a cue at the playhead"; });
  d.loopEls.forEach((b, i) => b.classList.toggle("on", !!d.loop && d.loop.n === LOOP_SIZES[i]));
}
function cuePad(d, i, del) {
  if (!d.track) return;
  if (del) d.cues[i] = null;
  else if (d.cues[i] == null) d.cues[i] = Math.round(d.audio.currentTime * 1000) / 1000;
  else { d.audio.currentTime = d.cues[i]; if (d.audio.paused) d.toggle(); }
  store.set("cues:" + d.track.id, d.cues); paintPads(d);
}
function toggleLoop(d, n) {
  if (!d.track) return;
  if (!n || (d.loop && d.loop.n === n)) { d.loop = null; paintPads(d); return; }
  const t = d.track, k = Math.round((d.audio.currentTime - t.first_beat) / t.period), a = Math.max(0, t.first_beat + k * t.period);
  d.loop = { n, a, b: a + n * t.period }; paintPads(d);
}
setInterval(() => { for (const d of Object.values(decks)) if (d.loop && !d.audio.paused && d.audio.currentTime >= d.loop.b) d.audio.currentTime = d.loop.a; }, 12);

/* ============================================================ actions shared by keys + MIDI */
const setXf = v => { const x = $(".xf"); if (x) { x.value = Math.min(1, Math.max(0, v)); x.dispatchEvent(new Event("input")); } };
const ACTIONS = {
  playA: ["Deck A play / pause", () => decks.A.toggle()], playB: ["Deck B play / pause", () => decks.B.toggle()],
  cueA: ["Deck A jump to start", () => decks.A.cue()], cueB: ["Deck B jump to start", () => decks.B.cue()],
  syncA: ["Deck A sync", () => decks.A.sync()], syncB: ["Deck B sync", () => decks.B.sync()], syncBoth: ["Sync both", () => $("#syncBoth").click()],
  loopA: ["Deck A loop 4 beats", () => toggleLoop(decks.A, 4)], loopB: ["Deck B loop 4 beats", () => toggleLoop(decks.B, 4)],
  mashPlay: ["Play / pause the mashup", () => $("#mPlay").click()], undo: ["Undo plan edit", () => undoPlan()],
};
for (const D of ["A", "B"]) for (let i = 0; i < 4; i++) ACTIONS[`hot${D}${i + 1}`] = [`Deck ${D} hot cue ${i + 1}`, () => cuePad(decks[D], i, false)];
const CC_ACTIONS = { xfader: ["Crossfader", v => setXf(v)], volA: ["Deck A volume", v => { decks.A.vol = v; decks.A.updateGain(); }], volB: ["Deck B volume", v => { decks.B.vol = v; decks.B.updateGain(); }] };

/* ============================================================ keyboard */
const KEYS = { z: "playA", x: "playB", s: "syncBoth", l: "loopA", ".": "loopB", "1": "hotA1", "2": "hotA2", "3": "hotA3", "4": "hotA4", "7": "hotB1", "8": "hotB2", "9": "hotB3", "0": "hotB4" };
const SHIFT_KEYS = { "!": "hotA1", "@": "hotA2", "#": "hotA3", "$": "hotA4", "&": "hotB1", "*": "hotB2", "(": "hotB3", ")": "hotB4" };
document.addEventListener("keydown", e => {
  const tg = e.target, textual = tg && (tg.tagName === "TEXTAREA" || tg.isContentEditable || (tg.tagName === "INPUT" && !/^(range|checkbox|radio|button)$/.test(tg.type)));
  if (textual || document.querySelector("dialog[open]")) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); undoPlan(); return; }
  if (tg && tg.tagName === "SELECT") return;                       // let select boxes keep their type-ahead
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "?") { showHelp(); return; }
  if (e.key === " " && tg.tagName !== "BUTTON") { if ($("#stage").classList.contains("mash")) { e.preventDefault(); $("#mPlay").click(); } return; }
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); setXf(+$(".xf").value + (e.key === "ArrowLeft" ? -0.05 : 0.05)); return; }
  if (e.key.toLowerCase() === "m" && !$("#vMash").disabled) { setView($("#stage").classList.contains("mash") ? "decks" : "mash"); return; }
  if (e.shiftKey && /^[0-47-9]$/.test(e.key)) { const D = +e.key >= 7 || e.key === "0" ? "B" : "A", i = e.key === "0" ? 3 : (+e.key >= 7 ? +e.key - 7 : +e.key - 1); cuePad(decks[D], i, true); return; }
  const shifted = SHIFT_KEYS[e.key];
  if (shifted) { const D = shifted[3], i = +shifted[4] - 1; cuePad(decks[D], i, true); return; }
  const a = KEYS[e.key.toLowerCase()]; if (a) { e.preventDefault(); ACTIONS[a][1](); }
});
function showHelp() {
  const rows = [["Z / X", "play or pause deck A / B"], ["1 2 3 4", "hot cues deck A (set, then jump)"], ["7 8 9 0", "hot cues deck B"], ["Shift + number", "delete that cue"],
    ["L / .", "4-beat loop on deck A / B"], ["S", "sync both decks"], ["← →", "crossfader"], ["Space", "play or pause the mashup (when shown)"], ["M", "switch Decks / Mashup"], ["Ctrl+Z", "undo a plan edit"], ["?", "this list"]];
  openDialog("Keyboard shortcuts", el("table", { class: "keys" }, ...rows.map(([k, v]) => el("tr", {}, el("td", {}, el("kbd", { text: k })), el("td", { text: v })))));
}

/* ============================================================ MIDI */
const midi = { map: store.get("midimap", {}), learning: null, access: null, dlg: null };
async function midiInit() {
  if (!navigator.requestMIDIAccess) return false;
  if (midi.access) return true;
  try { midi.access = await navigator.requestMIDIAccess(); } catch { return false; }
  const hook = () => midi.access.inputs.forEach(i => { i.onmidimessage = onMidi; });
  midi.access.onstatechange = hook; hook(); return true;
}
function onMidi(m) {
  const [st, d1, d2] = m.data, kind = st & 0xf0;
  if (kind !== 0x90 && kind !== 0xb0 && kind !== 0x80) return;
  const key = `${kind === 0xb0 ? "c" : "n"}:${st & 0x0f}:${d1}`, isNote = kind !== 0xb0;
  if (kind === 0x80 || (kind === 0x90 && d2 === 0)) return;                    // note off
  if (midi.learning) {
    const want = midi.learning, ccOnly = want in CC_ACTIONS;
    if (ccOnly && isNote) return; if (!ccOnly && !isNote) return;
    for (const k of Object.keys(midi.map)) if (midi.map[k] === want) delete midi.map[k];
    midi.map[key] = want; store.set("midimap", midi.map); midi.learning = null; midiPaint(); return;
  }
  const a = midi.map[key]; if (!a) return;
  if (a in CC_ACTIONS) CC_ACTIONS[a][1](d2 / 127); else if (ACTIONS[a]) ACTIONS[a][1]();
}
function midiPaint() {
  if (!midi.dlg) return;
  const names = {}; for (const [k, a] of Object.entries(midi.map)) names[a] = k;
  const rows = [...Object.entries(ACTIONS), ...Object.entries(CC_ACTIONS)].map(([id, [label]]) => el("tr", {},
    el("td", { text: label }), el("td", { class: "num", text: midi.learning === id ? "move a control…" : names[id] ? names[id].replace("c:", "knob ch").replace("n:", "button ch").replace(/:/g, " #") : "—" }),
    el("td", {}, el("button", { class: "mini", text: midi.learning === id ? "cancel" : "learn", onclick: () => { midi.learning = midi.learning === id ? null : id; midiPaint(); } }),
      names[id] ? el("button", { class: "mini", text: "clear", onclick: () => { delete midi.map[names[id]]; store.set("midimap", midi.map); midiPaint(); } }) : "")));
  const ins = midi.access ? [...midi.access.inputs.values()].map(i => i.name) : [];
  midi.dlg.querySelector(".xb").replaceChildren(
    el("p", { class: "hint", text: !midi.access ? "Web MIDI is not available in this browser. Use Chrome or Edge (the desktop app uses Chromium)." : ins.length ? "Connected: " + ins.join(", ") : "No MIDI controller found. Plug one in; it appears here." }),
    el("table", { class: "keys" }, ...rows));
}
async function openMidi() {
  await midiInit();
  midi.dlg = openDialog("MIDI controller", el("div", { class: "xb" }), true);
  midi.dlg.addEventListener("close", () => { midi.dlg = null; midi.learning = null; }); midiPaint();
}
if (Object.keys(midi.map).length) midiInit();

/* ============================================================ record a live set */
const rec = { mr: null, chunks: [], dest: null, t0: 0, timer: 0 };
async function toggleRec() {
  const b = $("#recBtn").querySelector("b"), mb = $("#moreBtn");
  if (rec.mr) { rec.mr.stop(); return; }
  try {
    const a = audioCtx(); await a.resume();
    if (!rec.dest) { rec.dest = a.createMediaStreamDestination(); masterGain.connect(rec.dest); }
    rec.chunks = []; rec.mr = new MediaRecorder(rec.dest.stream);
    rec.mr.ondataavailable = e => { if (e.data.size) rec.chunks.push(e.data); };
    rec.mr.onstop = async () => {
      clearInterval(rec.timer); const mr = rec.mr; rec.mr = null; mb.classList.remove("rec"); mb.textContent = "More"; b.textContent = "Record a live set";
      toast("Saving your recording…", "", 0);
      try {
        const r = await fetch("/api/record", { method: "POST", body: new Blob(rec.chunks, { type: mr.mimeType }) }), j = await r.json();
        if (!r.ok) throw new Error(j.error || "failed");
        const aEl = el("a", { href: j.url, download: "live-set.mp3" }); document.body.append(aEl); aEl.click(); aEl.remove(); toast("Live set saved as MP3.");
      } catch (e) { toast("Couldn't save the recording: " + e.message, "err", 6000); }
    };
    rec.mr.start(1000); rec.t0 = Date.now(); mb.classList.add("rec");
    rec.timer = setInterval(() => { mb.textContent = "● " + fmt((Date.now() - rec.t0) / 1000); }, 500); mb.textContent = "● 0:00"; b.textContent = "Stop recording";
  } catch (e) { rec.mr = null; toast("Can't record here: " + e.message, "err", 5000); }
}

/* ============================================================ plan undo */
const undoStack = []; let lastGood = null;       // lastGood: untouched copy of the plan as last rendered (edit handlers mutate state.plan in place)
const _planNow = planNow;
window.planNow = async function (ov) {
  const before = state.plan;
  if (before && lastGood) undoStack.push({ plan: lastGood, req: lastReq, hooks: { ...state.hooks }, times: { ...(state.hookTimes || {}) }, ok: $("#req").value });
  await _planNow(ov);
  if (state.plan === before) undoStack.pop();           // planning failed: nothing to undo
  if (undoStack.length > 40) undoStack.shift();
};
function undoPlan() {
  const s = undoStack.pop(); if (!s) { toast("Nothing to undo."); return; }
  state.plan = s.plan; lastReq = s.req; state.hooks = s.hooks; state.hookTimes = s.times || {}; renderPlan(); toast("Plan edit undone.");
}
const _renderPlan = renderPlan;
window.renderPlan = function () {
  _renderPlan(); lastGood = state.plan ? JSON.parse(JSON.stringify(state.plan)) : null; const host = $("#plan"); if (!state.plan) return;
  host.prepend(el("div", { class: "planbar" }, el("button", { class: "mini", text: "↶ Undo", disabled: !undoStack.length, title: "Undo the last edit (Ctrl+Z)", onclick: undoPlan }),
    el("button", { class: "mini", text: "Save project", onclick: () => saveProject() })));
};

/* ============================================================ export + history */
const _showMash = showMash;
window.showMash = function (job) {
  _showMash(job);
  let host = $("#xport"); if (!host) { host = el("div", { id: "xport", class: "xport" }); $("#dl").after(host); }
  host.replaceChildren(...[["wav", "WAV"], ["flac", "FLAC"], ["cue", "Cue sheet"]].map(([f, l]) => el("a", { class: "btn", href: `/api/export/${job.id}?format=${f}`, download: "", text: l, title: f === "cue" ? "Track list with the time each song enters" : `Download lossless ${l}` })));
};
async function openHistory() {
  const body = el("div", { class: "xb" }, "Loading…"), d = openDialog("Render history", body, true);
  try {
    const { history } = await api("/api/history");
    body.replaceChildren(history.length ? el("div", { class: "hl" }, ...history.map(h => el("button", { class: "hrow", onclick: async () => {
      try { const j = await api("/api/history/" + h.id); d.close(); showMash(j); } catch (e) { toast(e.message, "err"); }
    } }, el("b", { text: h.title || h.id }), el("span", { class: "num", text: `${fmt(h.duration)} · ${new Date(h.created * 1000).toLocaleString()}` })))) : el("p", { class: "hint", text: "Rendered mashups appear here." }));
  } catch (e) { body.textContent = e.message; }
}

/* ============================================================ projects */
async function saveProject() {
  if (state.queue.length < 1) { toast("Add songs to the mashup first.", "err"); return; }
  const name = prompt("Project name", store.get("lastProject", "My mashup")); if (!name) return;
  store.set("lastProject", name);
  try {
    await post("/api/projects", { name, track_ids: state.queue, requirements: $("#req").value, params: formParams(), overrides: state.plan ? { moves: state.plan.moves.map(m => ({ type: m.type, bars: m.bars, fx: m.fx || [] })), hooks: state.hooks, hook_times: state.hookTimes || {} } : null });
    toast("Project saved.");
  } catch (e) { toast(e.message, "err"); }
}
async function openProjects() {
  const body = el("div", { class: "xb" }, "Loading…"), d = openDialog("Projects", body, true);
  async function paint() {
    const { projects } = await api("/api/projects");
    body.replaceChildren(el("button", { class: "aibtn", text: "Save current as project", onclick: async () => { await saveProject(); paint(); } }),
      projects.length ? el("div", { class: "hl" }, ...projects.map(p => el("div", { class: "hrow" }, el("b", { text: p.name }), el("span", { class: "num", text: `${p.tracks} songs` }),
        el("button", { class: "mini", text: "Open", onclick: async () => {
          const pr = await api("/api/projects/" + p.id);
          state.queue = pr.track_ids; $("#req").value = pr.requirements || ""; renderQueue(); renderTable(); d.close();
          if (pr.track_ids.length >= 2) { lastReq = { track_ids: [...pr.track_ids], requirements: pr.requirements || "", params: pr.params || {} }; state.hooks = (pr.overrides && pr.overrides.hooks) || {}; state.hookTimes = (pr.overrides && pr.overrides.hook_times) || {}; await planNow(pr.overrides || null); }
        } }), el("button", { class: "mini", text: "Delete", onclick: async () => { await api("/api/projects/" + p.id, { method: "DELETE" }); paint(); } })))) : el("p", { class: "hint", text: "No saved projects yet." }));
  }
  paint().catch(e => { body.textContent = e.message; });
}

/* ============================================================ Camelot wheel */
function camPos(code, r0) {
  const n = parseInt(code) || 1, minor = String(code).endsWith("A"), a = (n * 30 - 90) * Math.PI / 180, r = minor ? r0 * 0.66 : r0;
  return [100 + r * Math.cos(a), 100 + r * Math.sin(a)];
}
function renderWheel() {
  let host = $("#wheel"); if (!host) { host = el("section", { id: "wheel" }); $("#queue").parentElement.after(host); }
  const q = state.queue.map(byId).filter(Boolean), svg = svgEl("svg", { viewBox: "0 0 200 200", class: "wheel", role: "img", "aria-label": "Camelot key wheel of the songs in this mashup" });
  for (let n = 1; n <= 12; n++) for (const L of ["A", "B"]) {
    const [x, y] = camPos(n + L, 82); const t = svgEl("text", { x, y: y + 3, "text-anchor": "middle", "font-size": 8, fill: L === "A" ? "#586073" : "#6b7388" }); t.textContent = n + L; svg.append(t);
  }
  const pts = q.map(t => camPos(t.key.camelot, 82));
  for (let i = 0; i + 1 < q.length; i++) {
    const d = camelotDist(q[i].key.camelot, q[i + 1].key.camelot);
    svg.append(svgEl("line", { x1: pts[i][0], y1: pts[i][1], x2: pts[i + 1][0], y2: pts[i + 1][1], stroke: d <= 1 ? "#4fd38a" : d <= 2 ? "#f2c14e" : "#ff6b6b", "stroke-width": 2, "stroke-opacity": .8 }));
  }
  q.forEach((t, i) => {
    const [x, y] = pts[i], c = svgEl("circle", { cx: x, cy: y, r: 7, fill: PAL[i % PAL.length], stroke: "#0c0e13" }), n = svgEl("text", { x, y: y + 3, "text-anchor": "middle", "font-size": 8, "font-weight": 700, fill: "#0c0e13" });
    n.textContent = i + 1; const tt = svgEl("title"); tt.textContent = `${t.title || t.name} (${t.key.camelot})`; c.append(tt); svg.append(c, n);
  });
  host.replaceChildren(el("h3", { text: "Key wheel" }), svg, el("div", { class: "hint", text: q.length > 1 ? "Green lines join songs that mix harmonically; amber needs a small pitch shift; red clashes." : "Add songs to see how their keys relate." }));
}
function camelotDist(a, b) {
  const na = parseInt(a), nb = parseInt(b), d = Math.min((na - nb + 12) % 12, (nb - na + 12) % 12);
  return String(a).slice(-1) === String(b).slice(-1) ? d : d + 1;
}
const _renderQueue = renderQueue;
window.renderQueue = function () { _renderQueue(); renderWheel(); };
renderWheel();

/* ============================================================ header buttons + health */
const menuItem = (label, hint, fn, extra = {}) => el("button", { class: "mi", role: "menuitem", onclick: () => { closeMore(); fn(); }, ...extra }, el("b", { text: label }), el("span", { text: hint }));
const moreMenu = el("div", { id: "hxMenu", class: "hxmenu hidden", role: "menu", "aria-label": "More tools" },
  menuItem("Record a live set", "Saves what you play on the decks as MP3", toggleRec, { id: "recBtn" }),
  menuItem("History", "Reopen an earlier render", openHistory),
  menuItem("Projects", "Save and reopen your song lists and edits", openProjects),
  menuItem("MIDI controller", "Map your hardware to the decks", openMidi),
  menuItem("Keyboard shortcuts", "Press ? any time", showHelp));
const moreBtn = el("button", { id: "moreBtn", class: "ghost", "aria-haspopup": "menu", "aria-expanded": "false", text: "More", onclick: e => { e.stopPropagation(); const open = moreMenu.classList.toggle("hidden") === false; moreBtn.setAttribute("aria-expanded", String(open)); } });
function closeMore() { moreMenu.classList.add("hidden"); moreBtn.setAttribute("aria-expanded", "false"); }
document.addEventListener("click", e => { if (!moreMenu.contains(e.target)) closeMore(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") closeMore(); });
$("#hx").append(moreBtn, moreMenu);
(async function health() {
  try {
    const h = await api("/api/health"), bad = h.checks.filter(c => !c.ok && !/optional/i.test(c.name));
    if (!bad.length) return;
    const bar = $("#healthBar"); bar.classList.remove("hidden");
    bar.replaceChildren(el("b", { text: "Setup needed: " }), ...bad.map(c => el("span", { text: `${c.name}. ${c.fix} ` })), el("button", { class: "mini", text: "Dismiss", onclick: () => bar.classList.add("hidden") }));
  } catch { /* backend down: other calls will say so */ }
})();
