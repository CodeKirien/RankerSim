// RankerSim in the browser: draws the game state and sends one click per choice.
"use strict";

const $ = (id) => document.getElementById(id);
let state = null;        // last state from the server
let viewing = null;      // page index being viewed (null = the latest page)
let busy = false;

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  return res.json();
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// --- the text panel --------------------------------------------------------------------
const BOX = /^[┌│└]/;

function lineClass(line) {
  if (/\[placeholder/i.test(line)) return "placeholder";
  if (/CRITICAL!|STAGGERED|WEAK!|reached rank|New skill|learns|Victory!|You pass/.test(line)) return "hit-crit";
  if (/falls!|GAME OVER|has fallen|Can't:|fails|EVICTION|late/.test(line)) return "hit-bad";
  if (/is defeated|Loot:|Earned|Bought|Sold|Made |gathers|Rent paid/.test(line)) return "hit-good";
  return "";
}

// Forecast boxes arrive as text art (┌─ TITLE ─┐ / │ line │ / └───┘); draw them as panels.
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
  return `<div class="forecast"><div class="ftitle">${esc(title)}</div>${body.map(row).join("")}</div>`;
}

function renderText(lines, note) {
  const out = [];
  if (note) out.push(`<div class="history-note">${esc(note)}</div>`);
  let box = [];
  const flush = () => {
    if (box.length) out.push(renderBox(box));
    box = [];
  };
  for (const line of lines) {
    if (BOX.test(line)) { box.push(line); continue; }
    flush();
    if (!line.trim()) { out.push('<div class="gap"></div>'); continue; }
    out.push(`<p class="${lineClass(line)}">${esc(line.trim())}</p>`);
  }
  flush();
  $("text").innerHTML = out.join("");
  $("text").scrollTop = $("text").scrollHeight;
}

// --- the sidebar -------------------------------------------------------------------------
function bar(kind, pool, label) {
  if (!pool) return "";
  const pct = pool.max ? Math.max(0, Math.min(100, (100 * pool.cur) / pool.max)) : 0;
  return `<div class="bar ${kind}"><div class="fill" style="width:${pct}%"></div>
    <div class="label"><span>${label}</span><span>${pool.cur} / ${pool.max}</span></div></div>`;
}

function member(m) {
  const chips = m.statuses.map((s) => `<span class="chip">${esc(s.toUpperCase())}</span>`).join("");
  return `<div class="member${m.acting ? " acting" : ""}${m.down ? " down" : ""}">
    <div class="top"><span>${esc(m.name)}${chips}</span>${m.down ? '<span class="tag">DOWN</span>' : ""}</div>
    ${bar("hp", m.hp, "HP")}${bar("mp", m.mp, "MP")}${bar("sp", m.sp, "SP")}</div>`;
}

function renderSidebar(sb) {
  if (!sb) {
    $("sidebar").innerHTML = '<div class="side-empty">RankerSim</div>';
    return;
  }
  const parts = [];
  parts.push(`<div class="who"><span class="name">${esc(sb.name)}</span>
    <span class="rank" title="Hunter rank">${esc(sb.rank)}</span></div>`);
  parts.push(`<dl class="facts">
    <dt>Money</dt><dd>${sb.money.toLocaleString()}</dd>
    <dt>When</dt><dd>${esc(sb.when)}</dd>
    <dt>Where</dt><dd>${esc(sb.where)}</dd>
    ${sb.rent_owed ? `<dt>Rent owed</dt><dd class="warn">${sb.rent_owed}</dd>` : ""}
  </dl>`);
  if (sb.battle) {
    const b = sb.battle;
    parts.push(`<div><div class="section-title">Enemies</div>${b.enemies.map((e) =>
      `<div class="enemy${e.out ? " out" : ""}"><div class="ename">${esc(e.name)}</div>${esc(e.line)}</div>`).join("")}
      <div class="queue">Next: ${b.queue.map(esc).join(" → ")}</div>
      ${b.insight ? `<div class="insight">Insight: ${esc(b.insight)}</div>` : ""}</div>`);
  }
  parts.push(`<div><div class="section-title">Party</div>${sb.party.map(member).join("")}</div>`);
  const a = sb.attributes;
  parts.push(`<div><div class="section-title">Attributes</div><div class="attrs">
    ${["STR", "DEX", "END", "INT", "WIS", "CHA"].map((k) => `<div class="attr"><span>${k}</span><b>${a[k]}</b></div>`).join("")}
    </div><div class="attr-total">Total ${sb.attribute_total}</div></div>`);
  $("sidebar").innerHTML = parts.join("");
}

// --- choices -------------------------------------------------------------------------------
function renderChoices() {
  const grid = $("grid");
  if (state.finished) {
    $("prompt").textContent = state.error ? "Something went wrong." : "The game has ended.";
    grid.innerHTML = '<button class="choice" id="restart"><kbd>1</kbd>Start again</button>';
    $("restart").onclick = restart;
    return;
  }
  $("prompt").textContent = state.prompt.title;
  grid.innerHTML = state.prompt.options.map((o, i) => {
    const key = i < 9 ? i + 1 : i === 9 ? 0 : null;
    return `<button class="choice" data-i="${i}" ${busy ? "disabled" : ""}>${key !== null ? `<kbd>${key}</kbd>` : ""}${esc(o)}</button>`;
  }).join("");
  grid.querySelectorAll(".choice").forEach((btn) => {
    btn.onclick = () => choose(Number(btn.dataset.i));
  });
}

function renderPager() {
  const last = state.page_count - 1;
  const at = viewing === null ? last : viewing;
  $("prev").disabled = at <= 0;
  $("next").disabled = viewing === null;
  $("page-label").textContent = viewing === null ? "" : `Earlier text: page ${at + 1} of ${last + 1}`;
}

function render() {
  viewing = null;
  renderText(state.page);
  renderSidebar(state.sidebar);
  renderChoices();
  renderPager();
}

async function choose(i) {
  if (busy || !state || state.finished || i >= state.prompt.options.length) return;
  busy = true;
  renderChoices();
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
  render();
}

async function showPage(i) {
  const last = state.page_count - 1;
  if (i >= last) { render(); return; }
  if (i < 0) return;
  const data = await api(`/api/page?i=${i}`);
  viewing = i;
  renderText(data.page, "Earlier text. Choosing an option returns to the present.");
  renderPager();
}

$("prev").onclick = () => showPage((viewing === null ? state.page_count - 1 : viewing) - 1);
$("next").onclick = () => showPage(viewing + 1);

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (/^[0-9]$/.test(e.key)) {
    const i = e.key === "0" ? 9 : Number(e.key) - 1;
    if (state && state.finished) { if (i === 0) restart(); return; }
    choose(i);
  } else if (e.key === "[" && !$("prev").disabled) {
    $("prev").click();
  } else if (e.key === "]" && !$("next").disabled) {
    $("next").click();
  }
});

(async () => {
  state = await api("/api/state");
  render();
})();
