// RankerSim in the browser: draws the game state and sends one click per choice.
// The main buttons sit in the command panel; every other menu and screen opens
// as its own pop-up window (screens.js), and effects live in fx.js.
"use strict";

const $ = (id) => document.getElementById(id);
let state = null;        // last state from the server
let viewing = null;      // page index being viewed (null = the latest page)
let busy = false;
let view = null;         // what the choice area shows: {grid, system, back, targets}
const lastBars = new Map();  // bar key -> last width, so changes animate
let storyStart = 0;          // first page of this play-through (older text belongs to the last one)
let lastEvent = null;        // id of the last effect played (null until the first state arrives)
const scanSeen = new Map();  // enemy name -> scan level last drawn, to pop up fresh scans

// Menus that are always in the top bar instead of the button grid.
const SYSTEM = [
  { id: "party", label: "Party", icon: "shield", key: "P", match: (o) => o === "Party" },
  { id: "items", label: "Items", icon: "bag", key: "I", match: (o) => o === "Items" },
  { id: "bonds", label: "Companions", icon: "bonds", key: "C", match: (o) => o === "Companions" },
  null,
  { id: "save", label: "Save", icon: "save", key: "S", match: (o) => o.startsWith("Save") },
  { id: "load", label: "Load", icon: "load", key: "L", match: (o) => o === "Load" },
  { id: "quit", label: "Quit", icon: "exit", key: "Q", match: (o) => o === "Quit to title", confirm: true },
  null,
  { id: "files", label: "Files", icon: "list", key: "F", always: true },
  { id: "sound", label: "Sound", icon: "star", key: "M", always: true },
  { id: "help", label: "Help", icon: "help", key: "H", always: true },
];
const PRIMARY = /^(New game|Commit|Go on|Go to|Enter|Brew|Continue|Attack)\b/;

// --- talking to the game -------------------------------------------------------------------
// The game runs inside this page (src/ui/runner.js). boot.js hands it over once
// the game data has loaded; until then every request waits.
window.gameApp = window.gameApp || new Promise((resolve, reject) => {
  window.gameReady = resolve;
  window.gameFailed = reject;
});

async function api(path, body) {
  try {
    const app = await window.gameApp;
    return await app.request(path, body);
  } catch (e) {
    showModal(`<h2>Something went wrong</h2><p>${esc(e && e.message ? e.message : e)}</p>
      <p>Refresh the page to start again. Your saves are kept.</p>`);
    throw e;
  }
}

// Opened straight from the disk, browsers refuse to load the game's files.
setTimeout(() => {
  if (!state && location.protocol === "file:") {
    showModal(`<h2>Start it with play.bat</h2><p>Browsers won't run this game from a file on
      your disk. Double-click <b>play.bat</b> in the game folder instead (or put the game on a
      website, such as itch.io).</p>`);
  }
}, 3000);

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
const icon = (name, cls = "") => `<i class="icon i-${name} ${cls}"></i>`;

// --- the text log --------------------------------------------------------------------------
const BOX = /^[┌│└]/;

function lineClass(line) {
  if (/\[placeholder/i.test(line)) return "placeholder";
  if (/CRITICAL!|STAGGERED|WEAK!|reached rank|New skill|learns|Victory!|You pass|INSIGHT|analysed/.test(line)) return "hit-crit";
  if (/falls!|GAME OVER|has fallen|Can't:|fails|EVICTION|late|misses/.test(line)) return "hit-bad";
  if (/is defeated|Loot:|Earned|Bought|Sold|Made |gathers|Rent paid|recovers|restored|equips|joins/.test(line)) return "hit-good";
  return "";
}

// Text-art boxes (crafting forecasts) are drawn as small panels.
function renderBox(lines) {
  const title = lines[0].replace(/^┌─*\s*/, "").replace(/\s*─*┐?$/, "");
  const body = lines.slice(1)
    .filter((l) => l.startsWith("│"))
    .map((l) => l.replace(/^│\s?/, "").replace(/\s*│$/, ""));
  const row = (l) => {
    const m = l.match(/^([A-Z][A-Z ]*?)\s{1,}(.*)$/);
    return m && m[1].length <= 10
      ? `<div class="frow"><span class="fkey">${esc(m[1])}</span><span>${esc(m[2].replace(/\s{2,}/g, "   ·   "))}</span></div>`
      : `<div class="frow"><span>${esc(l)}</span></div>`;
  };
  return `<div class="forecast"><div class="ftitle">${icon("target")}${esc(title)}</div>${body.map(row).join("")}</div>`;
}

function renderLines(lines, cls) {
  const out = [];
  let box = [];
  const flush = () => {
    if (box.length) out.push(renderBox(box));
    box = [];
  };
  let n = 0;
  for (const line of lines) {
    if (BOX.test(line)) { box.push(line); continue; }
    flush();
    if (!line.trim()) { out.push('<div class="gap"></div>'); continue; }
    const delay = cls === "fresh" ? Math.min(n++ * 25, 400) : 0;
    out.push(`<p class="${lineClass(line)}" style="animation-delay:${delay}ms">${esc(line.trim())}</p>`);
  }
  flush();
  return `<div class="page ${cls}">${out.join("")}</div>`;
}

// The current page, with the few pages before it faded above, reads as one running log.
function renderText(lines, note, earlier = []) {
  const parts = [];
  if (note) parts.push(`<div class="history-note">${esc(note)}</div>`);
  earlier.filter((p) => p.some((l) => l.trim())).forEach((p) => parts.push(renderLines(p, "old")));
  parts.push(renderLines(lines, note ? "" : "fresh"));
  $("text").innerHTML = parts.join("");
  const fresh = $("text").querySelector(".page.fresh");
  $("text").scrollTop = fresh && fresh.offsetTop > 0 && fresh.offsetHeight < $("text").clientHeight
    ? $("text").scrollHeight : (fresh ? fresh.offsetTop - 8 : 0);
  document.body.classList.toggle("has-text", lines.some((l) => l.trim()));
}

// --- bars ------------------------------------------------------------------------------------
// Each bar starts at its last width and slides to the new one; a pale "ghost" shows damage taken.
function bar(key, kind, iconName, pool, opts = {}) {
  if (!pool) return "";
  let pct, val, rough = false;
  if (pool.exact === false) {           // an enemy not yet scanned: only a rough reading
    pct = 100 * pool.frac; val = pool.band; rough = true;
  } else {
    pct = pool.max ? Math.max(0, Math.min(100, (100 * pool.cur) / pool.max)) : 0;
    val = `${pool.cur}<span style="opacity:.55"> / ${pool.max}</span>`;
  }
  const from = lastBars.has(key) ? lastBars.get(key) : pct;
  lastBars.set(key, pct);
  const cls = [kind, rough ? "rough" : "", !rough && kind === "hp" && pct <= 25 && pct > 0 ? "low" : "",
    opts.extra || ""].join(" ");
  return `<div class="bar ${cls}" title="${esc(opts.title || "")}">${icon(iconName)}
    <div class="track"><div class="ghost" style="--w:${Math.max(from, pct)}%" data-to="${pct}"></div>
    <div class="fill" style="--w:${from}%" data-to="${pct}"></div></div>
    <span class="val">${val}</span></div>`;
}

function animateBars(root) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    root.querySelectorAll(".fill[data-to], .ghost[data-to]").forEach((el) => el.style.setProperty("--w", `${el.dataset.to}%`));
  }));
}

// --- top bar ---------------------------------------------------------------------------------
function renderStatus(sb) {
  if (!sb) { $("status").innerHTML = ""; return; }
  const chips = [
    `<span class="chip-stat">${icon("home")}${esc(sb.where)}</span>`,
    `<span class="chip-stat">${icon("list")}${esc(sb.when)}</span>`,
    `<span class="chip-stat money" title="Money">${icon("money")}${sb.money.toLocaleString()}</span>`,
  ];
  if (sb.rent_owed) chips.push(`<span class="chip-stat warn" title="Unpaid rent">${icon("info")}Rent owed ${sb.rent_owed.toLocaleString()}</span>`);
  if (sb.housed === false) chips.push(`<span class="chip-stat warn">${icon("home")}No home</span>`);
  $("status").innerHTML = chips.join("");
}

function renderSysbar() {
  $("sysbar").innerHTML = SYSTEM.map((s) => {
    if (!s) return '<span class="sep"></span>';
    const slot = view.system[s.id];
    const on = s.always || (slot && !slot.locked);
    const tip = s.id === "sound" ? `Sound is ${FX.sound ? "on" : "off"}` : s.always ? s.label :
      slot && slot.locked ? `${s.label}: ${slot.note}` : slot ? s.label : `${s.label}: not available right now`;
    const off = s.id === "sound" && !FX.sound;
    return `<button class="sys ${s.id === "quit" ? "danger" : ""}${off ? " off" : ""}" data-sys="${s.id}" ${on && !busy ? "" : "disabled"}
      title="${esc(tip)}   (${s.key})"><span class="ring">${icon(s.icon)}</span>
      <span class="cap">${s.label}</span></button>`;
  }).join("");
  $("sysbar").querySelectorAll(".sys").forEach((b) => { b.onclick = () => system(b.dataset.sys); });
}

function system(id) {
  const s = SYSTEM.find((x) => x && x.id === id);
  if (!s || busy) return;
  if (id === "help") { showHelp(); return; }
  if (id === "files") { showFiles(); return; }
  if (id === "sound") {
    FX.setSound(!FX.sound);
    renderSysbar();
    if (FX.sound) FX.lullaby();
    return;
  }
  const slot = view && view.system[id];
  if (!slot || slot.locked) return;
  if (s.confirm) {
    confirmBox("Quit to title?", "Anything you haven't saved will be lost.", "Quit", () => choose(slot.index));
    return;
  }
  choose(slot.index);
}

// --- side panel ------------------------------------------------------------------------------
function member(m, i) {
  const chips = m.statuses.map((s) => `<span class="tag bad">${esc(s)}</span>`).join("");
  const k = `p${i}:${m.name}`;
  return `<div class="member${m.acting ? " acting" : ""}${m.down ? " down" : ""}">
    <div class="mname">${esc(m.name)} ${chips}${m.down ? '<span class="tag bad">Down</span>' : ""}</div>
    ${bar(k + ":hp", "hp", "heart", m.hp, { title: "Health" })}
    ${bar(k + ":mp", "mp", "drop", m.mp, { title: "Mana" })}
    ${bar(k + ":sp", "sp", "bolt", m.sp, { title: "Stamina" })}</div>`;
}

function renderSide(sb) {
  if (!sb) { $("side").innerHTML = ""; return; }
  const a = sb.attributes;
  $("side").innerHTML = `
    <div class="hunter"><div class="badge" title="Hunter rank">${esc(sb.rank)}</div>
      <div><div class="name">${esc(sb.name)}</div><div class="sub">${esc(sb.rank)}-rank hunter</div></div></div>
    <div><div class="section-title">Attributes</div><div class="attrs">
      ${["STR", "DEX", "END", "INT", "WIS", "CHA"].map((k) => `<div class="attr"><span>${k}</span><b>${a[k]}</b></div>`).join("")}
      </div><div class="attr-total">TOTAL ${sb.attribute_total}</div></div>
    <div><div class="section-title">Party</div>${sb.party.map(member).join("")}</div>`;
  animateBars($("side"));
}

// --- encounter -------------------------------------------------------------------------------
function renderEncounter(sb) {
  const enc = $("encounter");
  const b = sb && sb.battle;
  if (!b) { enc.hidden = true; enc.innerHTML = ""; scanSeen.clear(); return; }
  enc.hidden = false;
  const pick = view.targets;  // enemy name -> option index, when choosing a target
  const foes = b.enemies.map((e, i) => {
    const k = `e${i}:${e.name}`;
    const out = e.state !== "active";
    const tags = [];
    if (e.staggered) tags.push('<span class="tag stg">Staggered</span>');
    if (e.pressured) tags.push('<span class="tag">Pressured</span>');
    e.statuses.forEach((s) => tags.push(`<span class="tag bad">${esc(s)}</span>`));
    if (out) tags.push(`<span class="tag bad">${esc(e.state)}</span>`);
    if (!e.scanned && !out) tags.push('<span class="tag" title="Scan it to see exact numbers">Unscanned</span>');
    const n = pick && e.name in pick ? keyFor(view.grid.findIndex((g) => g.index === pick[e.name])) : null;
    return `<div class="foe${out ? " out" : ""}${e.acting ? " acting" : ""}${e.staggered ? " staggered" : ""}${n !== null ? " pickable" : ""}"
      data-name="${esc(e.name)}" data-foe="${i}" ${n !== null ? `data-key="${n}"` : ""} role="button" tabindex="-1"
      title="${n !== null ? "Target this enemy" : "Show what Scan knows about it"}">
      <div class="fname">${icon("reticle")}${esc(e.name)}
        <button class="scan-btn" data-scan="${i}" title="Scan info">${icon("info")}</button></div>
      ${bar(k + ":hp", "hp", "heart", e.hp, { title: "Health" })}
      ${bar(k + ":stg", "stg", "target", e.stagger, { title: "Stagger: fill it to stagger the enemy",
        extra: e.staggered ? "full-stagger" : "" })}
      <div class="tags">${tags.join("")}</div></div>`;
  }).join("");
  const q = b.queue.map((c, i) => `<span class="qpill${c.enemy ? " enemy" : ""}${i === 0 ? " now" : ""}">${esc(c.name)}</span>`)
    .join(icon("right", "qsep"));
  enc.innerHTML = `<div class="foes">${foes}</div>
    <div class="queue"><span class="label">TURN ORDER</span>${q}</div>
    ${b.insight ? `<div class="insight">${icon("info")} Insight: ${esc(b.insight)}</div>` : ""}`;
  enc.querySelectorAll(".foe").forEach((el) => {
    const e = b.enemies[Number(el.dataset.foe)];
    el.onclick = () => (el.classList.contains("pickable") ? choose(pick[e.name]) : scanWindow(e));
    if (el.classList.contains("pickable")) {
      el.onmouseenter = () => light(e.name, true);
      el.onmouseleave = () => light(e.name, false);
    }
  });
  enc.querySelectorAll(".scan-btn").forEach((btn) => {
    btn.onclick = (ev) => { ev.stopPropagation(); scanWindow(b.enemies[Number(btn.dataset.scan)]); };
  });
  animateBars(enc);
}

// A scan that just learned more about an enemy opens its window.
function popFreshScan(sb) {
  const b = sb && sb.battle;
  if (!b) return;
  let fresh = null;
  for (const e of b.enemies) {
    const before = scanSeen.get(e.name);
    if (before !== undefined && e.scan.level > before) fresh = fresh || e;
    scanSeen.set(e.name, e.scan.level);
  }
  if (fresh && $("modal").hidden) scanWindow(fresh);
}

function light(name, on) {
  document.querySelectorAll(`[data-name="${CSS.escape(name)}"]`).forEach((el) => el.classList.toggle("lit", on));
}

// --- the battle forecast ---------------------------------------------------------------------
function gauge(label, cls, g, note) {
  const cells = Array.from({ length: 5 }, (_, i) => `<i class="${i < g.n ? "on" : ""}"></i>`).join("");
  return `<div class="gauge ${cls} g${g.n}"><span class="g-label">${label}</span>
    <span class="cells">${cells}</span><span class="g-word">${esc(g.word)}</span>${note || ""}</div>`;
}

function renderForecast(f) {
  if (!f) return "";
  let gauges = "";
  if (f.power) {
    let note = "";
    const s = f.stagger;
    if (s && s.adds !== undefined) {
      const now = Math.min(100, s.now), adds = Math.max(0, Math.min(100 - now, s.adds));
      note = `<div class="stg-preview" title="Its stagger bar: now, and what this hit adds">
          <div class="track"><div class="now" style="width:${now}%"></div><div class="adds" style="left:${now}%;width:${adds}%"></div></div>
          <span>+${Math.round(s.adds)}% of its bar${s.breaks ? ' <b class="breaks">BREAKS IT</b>' : ""}</span></div>`;
    } else if (s && !f.exact) {
      note = '<span class="g-note">Scan it to see how much this fills</span>';
    }
    gauges = `<div class="gauges">${gauge("Power", "pow", f.power)}${s ? gauge("Stagger", "stg", s, note) : ""}</div>`;
  }
  const rows = f.rows.map(([k, v]) => `<span class="fk">${esc(k)}</span><span class="fv">${esc(v)}</span>`).join("");
  return `<div class="fcard">
    <div class="ftitle">${icon("target")}<span>${esc(f.name)}</span>
      ${f.target ? `${icon("right", "fsep")}<span class="ftarget">${esc(f.target)}</span>` : ""}
      ${f.exact ? "" : '<span class="tag" title="Numbers are ranges until you Scan the target">Estimate</span>'}</div>
    ${gauges}<div class="frows">${rows}</div></div>`;
}

// --- choices ---------------------------------------------------------------------------------
const keyFor = (i) => (i >= 0 && i < 9 ? String(i + 1) : i === 9 ? "0" : null);

// Split the game's options into: top-bar menus, a Back button, and the button grid.
function buildView() {
  const opts = state.finished ? [] : state.prompt.options;
  const style = state.finished ? "end" : state.prompt.style;
  const v = { grid: [], system: {}, back: null, targets: null, style };
  const inGame = !!state.sidebar && style === "hub";
  opts.forEach((label, index) => {
    if (label === "Back") { v.back = index; return; }
    const sys = inGame && SYSTEM.find((s) => s && !s.always && s.match(label));
    if (sys) {
      const m = label.match(/\((.*)\)$/);
      v.system[sys.id] = { index, locked: !!m, note: m ? m[1] : "" };
      return;
    }
    v.grid.push({ index, label });
  });
  if (!v.grid.length && Object.keys(v.system).length) {  // never leave the grid empty
    v.grid = opts.map((label, index) => ({ index, label })).filter((g) => g.index !== v.back);
    v.system = {};
  }
  const b = state.sidebar && state.sidebar.battle;
  if (b && style === "battle") {
    const names = new Set(b.enemies.map((e) => e.name));
    const t = {};
    v.grid.forEach((g) => { if (names.has(g.label)) t[g.label] = g.index; });
    if (Object.keys(t).length) v.targets = t;
  }
  return v;
}

function choiceButtons(list, enemies = {}) {
  return list.map((g, i) => {
    const key = keyFor(i);
    const m = g.label.match(/^(.*?)\s+\((.+)\)$/);
    const main = m ? m[1] : g.label;
    const locked = m && /only\)?$/.test(m[2]);
    const isFoe = g.label in enemies;
    const cls = ["choice", PRIMARY.test(g.label) ? "primary" : "", isFoe ? "target" : "",
      /^(Flee|Quit)/.test(g.label) ? "danger" : ""].join(" ");
    return `<button class="${cls}" data-i="${g.index}" ${isFoe ? `data-name="${esc(g.label)}"` : ""}
      ${busy || locked ? "disabled" : ""} title="${locked ? esc(m[2]) : ""}">
      ${key !== null ? `<kbd>${key}</kbd>` : '<kbd style="visibility:hidden">0</kbd>'}
      ${isFoe ? icon("reticle") : ""}<span>${esc(main)}${m ? `<span class="note">${esc(m[2])}</span>` : ""}</span></button>`;
  }).join("");
}

function wireChoices(root) {
  root.querySelectorAll(".choice[data-i]").forEach((btn) => {
    btn.onclick = () => choose(Number(btn.dataset.i));
    if (btn.dataset.name) {
      btn.onmouseenter = () => light(btn.dataset.name, true);
      btn.onmouseleave = () => light(btn.dataset.name, false);
      btn.onfocus = () => light(btn.dataset.name, true);
      btn.onblur = () => light(btn.dataset.name, false);
    }
  });
}

function renderChoices() {
  const grid = $("grid");
  $("busy").hidden = !busy;
  $("forecast").innerHTML = "";
  if (state.finished) {
    $("prompt").textContent = state.error ? "Something went wrong." : "The game has ended.";
    grid.innerHTML = `<button class="choice primary" id="restart"><kbd>1</kbd><span>Start again</span></button>`;
    $("restart").onclick = restart;
    $("back").hidden = true;
    return;
  }
  const inline = ["hub", "battle", "title"].includes(view.style);
  document.body.classList.toggle("waiting", !inline);
  if (!inline) {  // a pop-up or screen has the question; the panel waits under it
    $("prompt").textContent = "";
    grid.innerHTML = "";
    $("back").hidden = true;
    return;
  }
  $("prompt").textContent = state.prompt.title;
  if (view.style === "battle" && state.forecast) $("forecast").innerHTML = renderForecast(state.forecast);
  grid.innerHTML = choiceButtons(view.grid, view.targets || {});
  wireChoices(grid);
  $("back").hidden = view.back === null;
  $("back").disabled = busy;
}

function renderPager() {
  const last = state.page_count - 1;
  const at = viewing === null ? last : viewing;
  $("prev").disabled = at <= 0;
  $("next").disabled = viewing === null;
  $("page-label").textContent = viewing === null ? "" : `PAGE ${at + 1} / ${last + 1}`;
}

// --- the pop-up window (game menus and screens) ----------------------------------------------
function renderWindow() {
  const win = $("window");
  if (state.screen) {
    win.hidden = false;
    renderScreen(state.screen);
    return;
  }
  delete $("window-body").dataset.kind;
  if (view.style !== "popup") { win.hidden = true; return; }
  win.hidden = false;
  $("window-box").className = "window-box popup";
  const said = state.page.filter((l) => l.trim());
  $("window-body").innerHTML = `<h2 class="pop-title">${esc(state.prompt.title)}</h2>
    ${said.length ? `<div class="pop-text">${renderLines(state.page, "fresh")}</div>` : ""}
    <div class="pop-list">${choiceButtons(view.grid)}</div>
    ${view.back !== null ? `<button class="back" id="pop-back"><i class="icon i-left"></i><span>Back</span><kbd>Esc</kbd></button>` : ""}`;
  wireChoices($("window-body"));
  if ($("pop-back")) $("pop-back").onclick = () => choose(view.back);
  $("window-close").hidden = view.back === null;
  $("window-close").onclick = () => choose(view.back);
}

const windowOpen = () => !$("window").hidden;

async function sendAction(action) {
  if (busy || !state || !state.screen) return;
  busy = true;
  try {
    const next = await api("/api/act", { action });
    if (next.error && !next.prompt) {
      showNotice({ text: next.error, bad: true });
      return;
    }
    state = next;
  } finally {
    busy = false;
  }
  render();
}

// --- drawing everything ----------------------------------------------------------------------
function render() {
  viewing = null;
  view = buildView();
  document.body.classList.toggle("title-screen", !state.sidebar);
  document.body.classList.toggle("in-battle", !!(state.sidebar && state.sidebar.battle));
  if (!state.sidebar) storyStart = state.page_count;  // the title screen starts a new story
  const recent = state.recent || [];
  const first = state.page_count - 1 - recent.length;  // page number of recent[0]
  renderText(state.page, null, recent.filter((_, i) => first + i >= storyStart));
  renderStatus(state.sidebar);
  renderSide(state.sidebar);
  renderEncounter(state.sidebar);
  renderSysbar();
  renderChoices();
  renderPager();
  renderWindow();
  playEvents();
  popFreshScan(state.sidebar);
  focusFirst();
}

function focusFirst() {
  if (!$("modal").hidden) return;
  if (windowOpen()) {
    if (state.screen) return;  // screens keep their own focus
    const b = $("window-body").querySelector(".choice:not(:disabled)");
    if (b) b.focus({ preventScroll: true });
    return;
  }
  const btn = $("grid").querySelector(".choice:not(:disabled)");
  if (btn) btn.focus({ preventScroll: true });
}

function playEvents() {
  const evs = state.events || [];
  const top = evs.reduce((a, e) => Math.max(a, e.id), 0);
  if (lastEvent === null || top < lastEvent) { lastEvent = top; return; }  // first load or a new game
  evs.filter((e) => e.id > lastEvent).forEach((e) => {
    if (e.kind === "sleep") FX.sleep(e);
  });
  lastEvent = top;
}

async function choose(i) {
  if (busy || FX.busy || !state || state.finished || i === null || i === undefined || i >= state.prompt.options.length) return;
  busy = true;
  renderChoices();
  renderSysbar();
  try {
    const next = await api("/api/choose", { index: i });
    if (!next.error || next.prompt) state = next;
  } finally {
    busy = false;
    render();
  }
}

async function restart() {
  state = await api("/api/restart", {});
  lastBars.clear();
  lastEvent = null;
  render();
}

async function showPage(i) {
  const last = state.page_count - 1;
  if (i >= last) { render(); return; }
  if (i < 0) return;
  const data = await api(`/api/page?i=${i}`);
  viewing = i;
  renderText(data.page, "Earlier text. Press ] or choose an option to come back.");
  renderPager();
}

$("prev").onclick = () => showPage((viewing === null ? state.page_count - 1 : viewing) - 1);
$("next").onclick = () => showPage(viewing + 1);
$("back").onclick = () => choose(view.back);

// --- small modal (help, confirmations, scan) -----------------------------------------------
let onModalClose = null;
function showModal(html, onClose = null, size = "") {
  $("modal-body").innerHTML = html;
  $("modal").querySelector(".modal-box").className = `modal-box ${size}`;
  $("modal").hidden = false;
  onModalClose = onClose;
  const b = $("modal-body").querySelector("button");
  (b || $("modal-close")).focus();
}
function closeModal() {
  $("modal").hidden = true;
  const f = onModalClose;
  onModalClose = null;
  if (f) f();
  focusFirst();
}
$("modal-close").onclick = closeModal;
$("modal").onclick = (e) => { if (e.target === $("modal")) closeModal(); };
$("window").onclick = (e) => {
  if (e.target !== $("window")) return;
  if (state.screen) sendAction({ do: "close" });
  else if (view.back !== null) choose(view.back);
};

function confirmBox(title, text, yes, action) {
  showModal(`<h2>${esc(title)}</h2><p>${esc(text)}</p>
    <div class="row"><button class="choice" id="m-no"><span>Cancel</span><kbd>Esc</kbd></button>
    <button class="choice danger" id="m-yes"><span>${esc(yes)}</span><kbd>Enter</kbd></button></div>`);
  $("m-no").onclick = closeModal;
  $("m-yes").onclick = () => { closeModal(); action(); };
  $("m-yes").focus();
}

function showHelp() {
  const k = (keys, what) => `<span>${keys.map((x) => `<kbd>${x}</kbd>`).join(" ")}</span><span>${what}</span>`;
  showModal(`<h2>CONTROLS</h2><div class="keys">
    ${k(["1", "…", "9", "0"], "Pick a numbered option")}
    ${k(["←", "↑", "→", "↓"], "Move between options, then Enter")}
    ${k(["Esc"], "Back, or close a window")}
    ${k(["P", "I", "C"], "Party, Items, Companions")}
    ${k(["S", "L", "Q"], "Save, Load, Quit to title")}
    ${k(["F"], "Save files: download a save, or load one from a file")}
    ${k(["M"], "Sound on / off")}
    ${k(["[", "]"], "Read earlier / later text")}
    ${k(["H"], "This help")}
    </div><p style="margin-top:14px;color:var(--dim)">In battle, pick an action, then click an enemy
    (or its button) to target it. Click an enemy at any other time, or its ⓘ button, to see what
    Scan has learned about it. Grey round buttons aren't available right now: hover them to see why.</p>`);
}

// --- save files: download a save, or upload one ---------------------------------------------
// Saves live in this browser. Downloading one keeps a copy safe (or moves it to
// another device); uploading puts a save file into a slot.
async function showFiles(msg = null) {
  const app = await window.gameApp;
  const saves = app.saves;
  const rows = saves.listSlots().map(([n, m]) => `<div class="file-row">
      <span class="file-slot">Slot ${n}</span>
      <span class="file-label">${m ? `${esc(m.label)}<small>${esc(m.saved_at.replace("T", " ").slice(0, 16))}</small>` : '<span class="empty">empty</span>'}</span>
      <button class="mini-btn" data-down="${n}" ${m ? "" : "disabled"}>${icon("down")}Download</button>
      <button class="mini-btn" data-up="${n}">${icon("up")}Upload</button></div>`).join("");
  showModal(`<h2>SAVE FILES</h2>
    <p class="files-note">Saves are kept in this browser. Download one to keep a copy or to move it to
    another device; upload a save file to put it in a slot (that slot's save is replaced).</p>
    ${msg ? `<div class="notice on ${msg.bad ? "bad" : "good"}">${esc(msg.text)}</div>` : ""}
    <div class="files">${rows}</div><input type="file" id="file-pick" accept=".json,application/json" hidden>`, null, "wide");
  $("modal-body").querySelectorAll("[data-down]").forEach((b) => {
    b.onclick = () => {
      const n = Number(b.dataset.down);
      const blob = new Blob([saves.exportSlot(n)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `rankersim-slot-${String(n).padStart(2, "0")}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    };
  });
  $("modal-body").querySelectorAll("[data-up]").forEach((b) => {
    b.onclick = () => {
      const pickFile = $("file-pick");
      pickFile.onchange = async () => {
        const f = pickFile.files[0];
        if (!f) return;
        const n = Number(b.dataset.up);
        try {
          saves.importSlot(n, await f.text());
          showFiles({ text: `Slot ${n} now holds ${f.name}. Use Load to play it.` });
        } catch (e) {
          showFiles({ text: `That file couldn't be used: ${e.message}`, bad: true });
        }
      };
      pickFile.click();
    };
  });
}

$("rotate").onclick = () => document.body.classList.add("portrait-ok");

// --- keyboard --------------------------------------------------------------------------------
function moveFocus(dx, dy) {
  const root = windowOpen() ? $("window-body") : $("grid");
  const btns = [...root.querySelectorAll("button:not(:disabled)")].filter((b) => b.offsetParent);
  if (!btns.length) return;
  const cur = btns.indexOf(document.activeElement);
  if (cur < 0) { btns[0].focus(); return; }
  const r = btns[cur].getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  let best = null, bestD = Infinity;
  btns.forEach((b, i) => {
    if (i === cur) return;
    const q = b.getBoundingClientRect();
    const x = q.left + q.width / 2 - cx, y = q.top + q.height / 2 - cy;
    if (dx && Math.sign(x) !== dx) return;
    if (dy && Math.sign(y) !== dy) return;
    if (dx && Math.abs(y) > r.height / 2) return;          // left/right stay on the row
    const d = dx ? Math.abs(x) : Math.abs(y) * 4 + Math.abs(x);
    if (d < bestD) { best = b; bestD = d; }
  });
  if (!best && dx) best = btns[(cur + dx + btns.length) % btns.length];  // wrap along the row
  if (best) best.focus();
}

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || FX.busy) return;
  if (!$("modal").hidden) {
    if (e.key === "Escape") { e.preventDefault(); closeModal(); }
    return;
  }
  if (!state) return;
  const k = e.key;
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName);
  if (state.screen) {  // screens: Esc closes, the rest is mouse and Tab
    if (k === "Escape") {
      e.preventDefault();
      if (typing) document.activeElement.blur(); else sendAction({ do: "close" });
    } else if (!typing && k.startsWith("Arrow")) {
      e.preventDefault();
      moveFocus(k === "ArrowLeft" ? -1 : k === "ArrowRight" ? 1 : 0, k === "ArrowUp" ? -1 : k === "ArrowDown" ? 1 : 0);
    }
    return;
  }
  if (typing) return;
  if (/^[0-9]$/.test(k)) {
    const i = k === "0" ? 9 : Number(k) - 1;
    if (state.finished) { if (i === 0) restart(); return; }
    const g = view.grid[i];
    if (g) {
      const btn = document.querySelector(`.choice[data-i="${g.index}"]`);
      if (btn && !btn.disabled) choose(g.index);
    }
  } else if (k === "Escape" || k === "Backspace") {
    if (view.back !== null) { e.preventDefault(); choose(view.back); }
  } else if (k === "[" && !$("prev").disabled && !windowOpen()) {
    $("prev").click();
  } else if (k === "]" && !$("next").disabled && !windowOpen()) {
    $("next").click();
  } else if (k.startsWith("Arrow")) {
    e.preventDefault();
    moveFocus(k === "ArrowLeft" ? -1 : k === "ArrowRight" ? 1 : 0, k === "ArrowUp" ? -1 : k === "ArrowDown" ? 1 : 0);
  } else if (k === "?" || k.toUpperCase() === "H") {
    showHelp();
  } else if (!windowOpen() || k.toUpperCase() === "M") {
    const s = SYSTEM.find((x) => x && x.key === k.toUpperCase());
    if (s) system(s.id);
  }
});

document.addEventListener("DOMContentLoaded", async () => {
  state = await api("/api/state");
  render();
});
