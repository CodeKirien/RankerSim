// Full pop-up screens: Inventory, Shop, Party, and the enemy Scan window.
// The game decides what each action does; these only draw and send actions.
"use strict";

const CAT = {
  weapons: { label: "Weapons", icon: "reticle" },
  armor: { label: "Armor", icon: "shield" },
  consumables: { label: "Consumables", icon: "drop" },
  materials: { label: "Materials", icon: "gear" },
  key: { label: "Key items", icon: "star" },
};
const catIcon = (c) => icon((CAT[c] || CAT.materials).icon, `cat-${c}`);
const catLabel = (c) => (CAT[c] || { label: c }).label;
const cap = (w) => String(w).charAt(0).toUpperCase() + String(w).slice(1);
const tierTag = (t) => (t ? `<span class="tier tier-${esc(t)}">${esc(cap(t))}</span>` : "");
const money = (n) => `<span class="coin">${icon("money")}${Number(n).toLocaleString()}</span>`;

// What each screen remembers between redraws (tabs, selection, cart...).
const ui = {
  inventory: { member: 0, cat: "all", q: "", sort: "name", sel: null },
  shop: { tab: "buy", cart: { buy: {}, sell: {} }, sel: null, q: "" },
  party: { sel: 0 },
};

function screenFrame(title, extra, body) {
  return `<div class="scr-head"><h2>${esc(title)}</h2><div class="scr-extra">${extra}</div></div>
    <div class="scr-body">${body}</div><div class="notice" id="scr-notice"></div>`;
}

function showNotice(n) {
  const el = $("scr-notice");
  if (!el) return;
  if (!n) { el.className = "notice"; el.textContent = ""; return; }
  el.className = `notice on ${n.bad ? "bad" : "good"}`;
  el.innerHTML = `${icon(n.bad ? "info" : "check")}<span>${esc(n.text)}</span>`;
}

function itemLines(it) {
  return it.lines && it.lines.length
    ? `<ul class="lines">${it.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : "";
}

function renderScreen(scr) {
  const body = $("window-body");
  const fresh = body.dataset.kind !== scr.kind;
  const keep = {};
  body.querySelectorAll("[data-keep-scroll]").forEach((el) => { keep[el.dataset.keepScroll] = el.scrollTop; });
  $("window-box").className = `window-box screen screen-${scr.kind}`;
  body.dataset.kind = scr.kind;
  ({ inventory: drawInventory, shop: drawShop, party: drawParty }[scr.kind] || drawUnknown)(scr.data, fresh);
  if (!fresh) body.querySelectorAll("[data-keep-scroll]").forEach((el) => {
    if (el.dataset.keepScroll in keep) el.scrollTop = keep[el.dataset.keepScroll];
  });
  showNotice(scr.data.notice);
  $("window-close").hidden = false;
  $("window-close").onclick = () => sendAction({ do: "close" });
  animateBars(body);
  if (fresh) {
    const f = body.querySelector("[data-autofocus]") || body.querySelector("button:not(:disabled)");
    if (f) f.focus({ preventScroll: true });
  }
}

function drawUnknown(data) {
  $("window-body").innerHTML = screenFrame("SCREEN", "", `<pre>${esc(JSON.stringify(data, null, 2))}</pre>`);
}

// --- Inventory -----------------------------------------------------------------------------
function drawInventory(d, fresh) {
  const u = ui.inventory;
  if (fresh) { u.sel = null; u.q = ""; }
  if (u.member >= d.members.length) u.member = 0;
  const m = d.members[u.member];
  // Forget a selection that's gone (used up, equipped away...).
  if (u.sel && u.sel.from === "bag" && !d.bag.some((b) => b.id === u.sel.id)) u.sel = null;
  if (u.sel && u.sel.from === "slot" && !m.equipment[u.sel.slot]) u.sel = null;

  const tabs = d.members.map((x, i) => `<button class="tab${i === u.member ? " on" : ""}${x.down ? " down" : ""}"
      data-member="${i}">${esc(x.name)}</button>`).join("");
  const slots = Object.entries(d.slot_names).map(([slot, name]) => {
    const it = m.equipment[slot];
    const on = u.sel && u.sel.from === "slot" && u.sel.slot === slot;
    return `<button class="slot${it ? "" : " empty"}${on ? " on" : ""}" data-slot="${slot}">
      <span class="slot-name">${esc(name)}</span>
      <span class="slot-item">${it ? `${catIcon(it.cat)}${esc(it.name)}${tierTag(it.tier)}` : "Empty"}</span></button>`;
  }).join("");

  const counts = { all: d.bag.length };
  d.categories.forEach((c) => { counts[c] = d.bag.filter((b) => b.cat === c).length; });
  const cats = ["all", ...d.categories].map((c) => `<button class="tab${u.cat === c ? " on" : ""}" data-cat="${c}">
      ${c === "all" ? "All" : catLabel(c)} <span class="n">${counts[c]}</span></button>`).join("");

  $("window-body").innerHTML = screenFrame("INVENTORY",
    `<span class="chip-stat money">${money(d.money)}</span>
     <span class="chip-stat">${icon("bag")}${d.bag.reduce((a, b) => a + b.count, 0)} carried</span>`,
    `<div class="inv">
      <section class="pane inv-gear">
        <div class="tabs members">${tabs}</div>
        <div class="who">
          <div class="who-name">${esc(m.name)} ${m.down ? '<span class="tag bad">Down</span>' : ""}
            ${m.conditions.map((c) => `<span class="tag bad">${esc(c)}</span>`).join("")}</div>
          ${bar(`inv${m.index}:hp`, "hp", "heart", m.hp, { title: "Health" })}
          ${bar(`inv${m.index}:mp`, "mp", "drop", m.mp, { title: "Mana" })}
          ${bar(`inv${m.index}:sp`, "sp", "bolt", m.sp, { title: "Stamina" })}
        </div>
        <div class="section-title">Equipment</div>
        <div class="slots">${slots}</div>
        <p class="hint">Pick an item in the bag, then equip it to a slot. The bag is shared by the whole party.</p>
      </section>
      <section class="pane inv-bag">
        <div class="tabs cats">${cats}</div>
        <div class="toolbar">
          <label class="search">${icon("list")}<input id="inv-q" type="search" placeholder="Search" value="${esc(u.q)}" autocomplete="off"></label>
          <select id="inv-sort" title="Sort">
            ${[["name", "Name"], ["cat", "Category"], ["value", "Value"], ["count", "Amount"]]
              .map(([k, l]) => `<option value="${k}"${u.sort === k ? " selected" : ""}>Sort: ${l}</option>`).join("")}
          </select>
        </div>
        <div class="rows" id="inv-rows" data-keep-scroll="inv-rows"></div>
      </section>
      <section class="pane inv-detail" id="inv-detail"></section>
    </div>`);

  const w = $("window-body");
  w.querySelectorAll("[data-member]").forEach((b) => { b.onclick = () => { u.member = Number(b.dataset.member); if (u.sel && u.sel.from === "slot") u.sel = null; drawInventory(d); showNotice(d.notice); animateBars(w); }; });
  w.querySelectorAll("[data-slot]").forEach((b) => { b.onclick = () => { u.sel = m.equipment[b.dataset.slot] ? { from: "slot", slot: b.dataset.slot } : null; drawInventory(d); showNotice(d.notice); }; });
  w.querySelectorAll("[data-cat]").forEach((b) => { b.onclick = () => { u.cat = b.dataset.cat; drawInventory(d); showNotice(d.notice); }; });
  $("inv-q").oninput = (e) => { u.q = e.target.value; invRows(d); };
  $("inv-sort").onchange = (e) => { u.sort = e.target.value; invRows(d); };
  invRows(d);
  invDetail(d);
}

function invRows(d) {
  const u = ui.inventory;
  const q = u.q.trim().toLowerCase();
  const order = d.categories;
  const list = d.bag
    .filter((b) => (u.cat === "all" || b.cat === u.cat) && (!q || b.name.toLowerCase().includes(q)))
    .sort({
      name: (a, b) => a.name.localeCompare(b.name),
      cat: (a, b) => order.indexOf(a.cat) - order.indexOf(b.cat) || a.name.localeCompare(b.name),
      value: (a, b) => b.value - a.value || a.name.localeCompare(b.name),
      count: (a, b) => b.count - a.count || a.name.localeCompare(b.name),
    }[u.sort]);
  $("inv-rows").innerHTML = list.length ? list.map((b) => {
    const on = u.sel && u.sel.from === "bag" && u.sel.id === b.id;
    return `<button class="row${on ? " on" : ""}" data-item="${esc(b.id)}">
      <span class="ico">${catIcon(b.cat)}</span>
      <span class="nm">${esc(b.name)}${tierTag(b.tier)}<small>${esc(catLabel(b.cat))}</small></span>
      <span class="ct">×${b.count}</span></button>`;
  }).join("") : `<div class="empty-note">${d.bag.length ? "Nothing matches." : "The bag is empty."}</div>`;
  $("inv-rows").querySelectorAll("[data-item]").forEach((b) => {
    b.onclick = () => { u.sel = { from: "bag", id: b.dataset.item }; invRows(d); invDetail(d); };
    b.ondblclick = () => { // quick action: use on this member, or equip to the first slot
      const it = d.bag.find((x) => x.id === b.dataset.item);
      const m = d.members[u.member];
      if (it.usable) sendAction({ do: "use", item: it.id, member: m.index });
      else if (it.equip.length) sendAction({ do: "equip", item: it.id, member: m.index, slot: it.equip[0] });
    };
  });
}

function invDetail(d) {
  const u = ui.inventory;
  const m = d.members[u.member];
  const el = $("inv-detail");
  if (!u.sel) {
    el.innerHTML = `<div class="section-title">Item</div>
      <div class="empty-note">Select an item to see what it does.</div>`;
    return;
  }
  const it = u.sel.from === "bag" ? d.bag.find((b) => b.id === u.sel.id) : m.equipment[u.sel.slot];
  const acts = [];
  if (u.sel.from === "slot") {
    acts.push(`<div class="act-label">Equipped by ${esc(m.name)} · ${esc(d.slot_names[u.sel.slot])}</div>
      <button class="choice" data-do="unequip">${icon("down")}<span>Unequip</span></button>`);
  } else {
    if (it.usable) {
      acts.push(`<div class="act-label">Use on</div><div class="btn-row">${d.members.map((x) =>
        `<button class="choice small" data-use="${x.index}">${esc(x.name)}</button>`).join("")}</div>`);
    }
    if (it.equip.length) {
      acts.push(`<div class="act-label">Equip on ${esc(m.name)}</div><div class="btn-row">${it.equip.map((s) => {
        const cur = m.equipment[s];
        return `<button class="choice small primary" data-equip="${s}" title="${cur ? `Replaces ${esc(cur.name)}` : ""}">
          ${esc(d.slot_names[s])}${cur ? `<small>swap ${esc(cur.name)}</small>` : ""}</button>`;
      }).join("")}</div>`);
    }
    if (!acts.length) acts.push('<div class="act-label">Can\'t be used or worn here.</div>');
  }
  el.innerHTML = `<div class="section-title">Item</div>
    <div class="detail-head">${catIcon(it.cat)}<div><div class="detail-name">${esc(it.name)}</div>
      <div class="detail-sub">${esc(catLabel(it.cat))}${it.tier ? ` · ${esc(cap(it.tier))}` : ""}
      ${u.sel.from === "bag" ? ` · You have ${it.count}` : ""}</div></div></div>
    ${itemLines(it)}
    <div class="kv"><span>Value</span>${money(it.value)}<span>Sells for</span>${money(it.sell)}</div>
    <div class="acts">${acts.join("")}</div>`;
  el.querySelectorAll("[data-use]").forEach((b) => { b.onclick = () => sendAction({ do: "use", item: it.id, member: Number(b.dataset.use) }); });
  el.querySelectorAll("[data-equip]").forEach((b) => { b.onclick = () => sendAction({ do: "equip", item: it.id, member: m.index, slot: b.dataset.equip }); });
  const un = el.querySelector('[data-do="unequip"]');
  if (un) un.onclick = () => sendAction({ do: "unequip", member: m.index, slot: u.sel.slot });
}

// --- Shop ----------------------------------------------------------------------------------
function drawShop(d, fresh) {
  const u = ui.shop;
  if (fresh) { u.cart = { buy: {}, sell: {} }; u.sel = null; u.q = ""; }
  const list = u.tab === "buy" ? d.stock : d.sellable;
  // Drop cart lines for things no longer there.
  for (const id of Object.keys(u.cart.sell)) {
    const have = d.sellable.find((x) => x.id === id);
    if (!have) delete u.cart.sell[id]; else u.cart.sell[id] = Math.min(u.cart.sell[id], have.count);
  }
  const cart = u.cart[u.tab];
  const total = list.reduce((a, x) => a + (cart[x.id] || 0) * x.price, 0);
  const after = u.tab === "buy" ? d.money - total : d.money + total;
  const lines = Object.values(cart).reduce((a, n) => a + n, 0);
  const sel = list.find((x) => x.id === u.sel) || null;
  const q = u.q.trim().toLowerCase();
  const shown = list.filter((x) => !q || x.name.toLowerCase().includes(q));

  const rows = shown.map((x) => {
    const n = cart[x.id] || 0;
    const max = u.tab === "sell" ? x.count : Infinity;
    const canAdd = d.open && n < max && (u.tab === "sell" || total + x.price <= d.money);
    return `<div class="row shoprow${u.sel === x.id ? " on" : ""}${n ? " in-cart" : ""}" data-pick="${esc(x.id)}">
      <span class="ico">${catIcon(x.cat)}</span>
      <span class="nm">${esc(x.name)}${tierTag(x.tier)}<small>${esc(catLabel(x.cat))}${x.count ? ` · own ${x.count}` : ""}</small></span>
      <span class="price">${money(x.price)}</span>
      <span class="stepper">
        <button class="step" data-dec="${esc(x.id)}" ${n && d.open ? "" : "disabled"} aria-label="One less">−</button>
        <span class="qty">${n}</span>
        <button class="step" data-inc="${esc(x.id)}" ${canAdd ? "" : "disabled"} aria-label="One more"
          title="Shift-click for 5">+</button>
      </span></div>`;
  }).join("") || `<div class="empty-note">${u.tab === "buy" ? "Nothing for sale." : "You have nothing the shop will buy."}</div>`;

  $("window-body").innerHTML = screenFrame("SHOP",
    `<span class="chip-stat money">${money(d.money)}</span>`,
    `<div class="shop">
      <section class="pane shop-side">
        <div class="keeper"><div class="badge">${icon("bag")}</div>
          <div><div class="detail-name">${esc(d.keeper)}</div><div class="placeholder">${esc(d.blurb)}</div></div></div>
        <div class="section-title">Item inspect</div>
        ${sel ? `<div class="detail-head">${catIcon(sel.cat)}<div><div class="detail-name">${esc(sel.name)}</div>
            <div class="detail-sub">${esc(catLabel(sel.cat))}${sel.tier ? ` · ${esc(cap(sel.tier))}` : ""} · You have ${sel.count || 0}</div></div></div>
            ${itemLines(sel)}
            <div class="kv"><span>${u.tab === "buy" ? "Price" : "Shop pays"}</span>${money(sel.price)}
              ${u.tab === "buy" ? `<span>Resale</span>${money(sel.sell)}` : ""}</div>`
          : '<div class="empty-note">Select an item to inspect it.</div>'}
      </section>
      <section class="pane shop-main">
        <div class="tabs">
          <button class="tab${u.tab === "buy" ? " on" : ""}" data-tab="buy">${icon("bag")}Buy</button>
          <button class="tab${u.tab === "sell" ? " on" : ""}" data-tab="sell">${icon("money")}Sell</button>
          <label class="search">${icon("list")}<input id="shop-q" type="search" placeholder="Search" value="${esc(u.q)}" autocomplete="off"></label>
        </div>
        ${d.open ? "" : `<div class="closed">${icon("info")}${esc(d.closed)} Come back in the morning or afternoon.</div>`}
        <div class="rows" data-keep-scroll="shop-rows">${rows}</div>
        <div class="checkout">
          <div class="totals">
            <div><span>${u.tab === "buy" ? "Total cost" : "You get"}</span><b class="${u.tab === "buy" && after < 0 ? "over" : ""}">${money(total)}</b></div>
            <div><span>Money after</span><b>${money(after)}</b></div>
          </div>
          <button class="choice" id="shop-clear" ${lines ? "" : "disabled"}><span>Clear</span></button>
          <button class="choice primary" id="shop-go" ${lines && d.open && after >= 0 ? "" : "disabled"} data-autofocus>
            ${icon("check")}<span>${u.tab === "buy" ? "Buy" : "Sell"}${lines ? ` ${lines} item${lines > 1 ? "s" : ""}` : ""}</span></button>
        </div>
      </section>
    </div>`);

  const w = $("window-body");
  const redraw = () => { drawShop(d); showNotice(d.notice); };
  w.querySelectorAll("[data-tab]").forEach((b) => { b.onclick = () => { u.tab = b.dataset.tab; u.sel = null; redraw(); }; });
  w.querySelectorAll("[data-pick]").forEach((r) => { r.onclick = (e) => { if (e.target.closest(".step")) return; u.sel = r.dataset.pick; redraw(); }; });
  w.querySelectorAll("[data-inc]").forEach((b) => {
    b.onclick = (e) => {
      const x = list.find((y) => y.id === b.dataset.inc);
      let add = e.shiftKey ? 5 : 1;
      if (u.tab === "sell") add = Math.min(add, x.count - (cart[x.id] || 0));
      else add = Math.min(add, Math.floor((d.money - total) / x.price));
      if (add > 0) cart[x.id] = (cart[x.id] || 0) + add;
      u.sel = x.id;
      redraw();
    };
  });
  w.querySelectorAll("[data-dec]").forEach((b) => {
    b.onclick = (e) => {
      const id = b.dataset.dec;
      cart[id] = Math.max(0, (cart[id] || 0) - (e.shiftKey ? 5 : 1));
      if (!cart[id]) delete cart[id];
      u.sel = id;
      redraw();
    };
  });
  $("shop-q").oninput = (e) => {
    u.q = e.target.value;
    const pos = e.target.selectionStart;
    redraw();
    $("shop-q").focus();
    $("shop-q").setSelectionRange(pos, pos);
  };
  $("shop-clear").onclick = () => { u.cart[u.tab] = {}; redraw(); };
  $("shop-go").onclick = async () => {
    const tab = u.tab;
    await sendAction({ do: tab, cart: { ...u.cart[tab] } });
    const n = state.screen && state.screen.data.notice;
    if (n && !n.bad) { u.cart[tab] = {}; if (state.screen) drawShop(state.screen.data); showNotice(n); }
  };
}

// --- Party ---------------------------------------------------------------------------------
const TACTIC_NOTES = {
  manual: "You choose their actions yourself.",
  assault: "Goes for the most damage on whoever is closest to falling.",
  support: "Revives, heals anyone below half HP, cures; otherwise free attacks.",
  conserve: "Basic attacks only; spends Mana and items only to revive.",
};

function drawParty(d, fresh) {
  const u = ui.party;
  if (fresh) u.sel = 0;
  if (u.sel >= d.roster.length) u.sel = 0;
  const inParty = d.roster.filter((c) => c.in_party);
  const bench = d.roster.filter((c) => !c.in_party);
  const card = (c) => {
    const i = d.roster.indexOf(c);
    return `<button class="mcard${i === u.sel ? " on" : ""}${c.down ? " down" : ""}" data-sel="${i}">
      <div class="mc-top"><span class="mc-name">${esc(c.name)}</span>
        ${c.protagonist ? '<span class="tag">You</span>' : c.tactic ? `<span class="tag dim">${esc(c.tactic)}</span>` : ""}
        ${c.down ? '<span class="tag bad">Down</span>' : ""}</div>
      ${bar(`pty${i}:hp`, "hp", "heart", c.hp)}
      ${bar(`pty${i}:mp`, "mp", "drop", c.mp)}</button>`;
  };
  const c = d.roster[u.sel];
  const role = c.protagonist ? "Hunter (you)" : c.in_party ? "Companion · in the party" : "Companion · on the bench";

  const attrs = ["STR", "DEX", "END", "INT", "WIS", "CHA"]
    .map((k) => `<div class="attr"><span>${k}</span><b>${c.attributes[k]}</b></div>`).join("");
  const gear = ["weapon", "offhand", "armor"].map((s) => {
    const it = c.equipment[s];
    return `<div class="slot ro${it ? "" : " empty"}"><span class="slot-name">${{ weapon: "Main hand", offhand: "Off hand", armor: "Armor" }[s]}</span>
      <span class="slot-item">${it ? `${catIcon(it.cat)}${esc(it.name)}` : "Empty"}</span></div>`;
  }).join("");

  let bond = "";
  if (c.bond) {
    const b = c.bond;
    const pips = Array.from({ length: b.ceiling }, (_, i) => `<i class="pip${i < b.rank ? " on" : ""}"></i>`).join("");
    const pct = b.next ? Math.min(100, (100 * b.points) / b.next) : 100;
    bond = `<div class="section-title">Bond</div>
      <div class="bond"><div class="pips" title="Rank ${b.rank} of ${b.ceiling} unlocked">${pips}</div>
        <span class="bond-rank">Rank ${b.rank}</span></div>
      <div class="xpbar"><div style="width:${pct}%"></div></div>
      <div class="sub-note">${b.next ? `${b.points} / ${b.next} bond points to the next rank` : b.rank >= b.ceiling ? "At the highest rank unlocked so far" : ""}</div>`;
  }

  let tactic = "";
  if (c.companion) {
    tactic = `<div class="section-title">Battle tactic</div><div class="btn-row tactics">${d.tactics.map((t) =>
      `<button class="choice small${c.tactic === t ? " primary on" : ""}" data-tactic="${t}" title="${esc(TACTIC_NOTES[t] || "")}">${esc(t[0].toUpperCase() + t.slice(1))}</button>`).join("")}</div>
      <div class="sub-note">${esc(TACTIC_NOTES[c.tactic] || "")}</div>`;
    const full = inParty.length >= d.max_size;
    tactic += `<div class="btn-row" style="margin-top:10px">${c.in_party
      ? `<button class="choice small danger" data-leave ${d.in_town ? "" : "disabled"}>${icon("down")}Move to bench</button>`
      : `<button class="choice small primary" data-join ${d.in_town && !full ? "" : "disabled"}>${icon("up")}Join the party</button>`}</div>
      ${d.in_town ? (full && !c.in_party ? '<div class="sub-note">The party is full.</div>' : "") : '<div class="sub-note">You can change the party in town.</div>'}`;
  }

  const skills = c.skills.map((s) => `<div class="skill${s.parent ? " sub" : ""}">
      <span class="sk-name">${s.parent ? `<small>${esc(s.parent)} ›</small> ` : ""}${esc(s.name)}</span>
      <span class="sk-lv">${s.level}</span>
      <div class="xpbar" title="${Math.round(100 * s.progress)}% to level ${s.level + 1}"><div style="width:${100 * s.progress}%"></div></div>
    </div>`).join("") || '<div class="empty-note">No skills yet.</div>';

  $("window-body").innerHTML = screenFrame("PARTY",
    `<span class="chip-stat">${icon("shield")}${inParty.length} / ${d.max_size} in party</span>`,
    `<div class="party">
      <section class="pane roster" data-keep-scroll="roster">
        <div class="section-title">Party</div>${inParty.map(card).join("")}
        ${bench.length ? `<div class="section-title" style="margin-top:12px">Bench</div>${bench.map(card).join("")}` : ""}
      </section>
      <section class="pane pdetail" data-keep-scroll="pdetail">
        <div class="ph"><div class="badge">${esc((c.name.replace(/[^A-Za-z0-9]/g, "")[0] || "?").toUpperCase())}</div>
          <div><div class="detail-name big">${esc(c.name)}</div><div class="detail-sub">${role}</div></div>
          <div class="ph-tags">${c.conditions.map((x) => `<span class="tag bad">${esc(x)}</span>`).join("")}</div></div>
        <div class="pcols">
          <div>
            ${bar(`ptyd${u.sel}:hp`, "hp", "heart", c.hp, { title: "Health" })}
            ${bar(`ptyd${u.sel}:mp`, "mp", "drop", c.mp, { title: "Mana" })}
            ${bar(`ptyd${u.sel}:sp`, "sp", "bolt", c.sp, { title: "Stamina" })}
            <div class="section-title" style="margin-top:14px">Attributes</div>
            <div class="attrs">${attrs}</div><div class="attr-total">TOTAL ${c.attribute_total}</div>
            <div class="section-title" style="margin-top:12px">Equipment</div>
            <div class="slots">${gear}</div>
            <div class="sub-note">Change gear from Items.</div>
            ${bond}${tactic}
          </div>
          <div class="skills-col">
            <div class="section-title">Skills <span class="n">${c.skills.length}</span></div>
            <div class="skills">${skills}</div>
          </div>
        </div>
      </section>
    </div>`);

  const w = $("window-body");
  w.querySelectorAll("[data-sel]").forEach((b) => { b.onclick = () => { u.sel = Number(b.dataset.sel); drawParty(d); showNotice(d.notice); animateBars(w); }; });
  w.querySelectorAll("[data-tactic]").forEach((b) => { b.onclick = () => sendAction({ do: "tactic", companion: c.companion, tactic: b.dataset.tactic }); });
  const j = w.querySelector("[data-join]");
  if (j) j.onclick = () => sendAction({ do: "join", companion: c.companion });
  const l = w.querySelector("[data-leave]");
  if (l) l.onclick = () => sendAction({ do: "leave", companion: c.companion });
}

// --- Scan (an enemy's analysis, drawn from the battle sidebar) ---------------------------
function scanWindow(e) {
  const s = e.scan;
  const locked = (layer, label) => `<div class="scan-sec locked"><div class="section-title">${label}</div>
    <div class="lockrow"><span>??? <small>${s.scanned ? `Needs Scan level ${layer.needs}` : "Use Scan on it to analyse"}</small></span></div></div>`;
  const L = s.layers;
  const sec = [];
  if (L.stats.open) {
    const st = L.stats;
    const pc = (a) => (a[1] ? (100 * a[0]) / a[1] : 0);
    sec.push(`<div class="scan-sec"><div class="section-title">Vitals</div>
      <div class="bar hp">${icon("heart")}<div class="track"><div class="fill" style="--w:${pc(st.hp)}%"></div></div><span class="val">${st.hp[0]} / ${st.hp[1]}</span></div>
      <div class="bar stg">${icon("target")}<div class="track"><div class="fill" style="--w:${pc(st.stagger)}%"></div></div><span class="val">${st.stagger[0]} / ${st.stagger[1]}</span></div>
      <div class="kv"><span>Rank</span><b>${esc(st.rank)}</b><span>Type</span><b>${esc(st.kind)}</b>
        <span>Weapon</span><b>${esc(st.weapon || "None")}</b><span>Armor</span><b>${esc(st.armor || "None")}</b></div></div>`);
  } else sec.push(locked(L.stats, "Vitals"));
  if (L.affinities.open) {
    const a = L.affinities;
    const tags = (list, cls) => list.length ? list.map((x) => `<span class="tag ${cls}">${esc(x)}</span>`).join(" ") : '<span class="dimtext">None</span>';
    sec.push(`<div class="scan-sec"><div class="section-title">Affinities</div>
      <div class="kv wide"><span>Weak to</span><div>${tags(a.weak, "good")}</div>
        <span>Resists</span><div>${tags(a.resist, "")}</div>
        <span>Immune</span><div>${tags(a.immune, "bad")}</div></div></div>`);
  } else sec.push(locked(L.affinities, "Affinities"));
  if (L.moves.open) {
    sec.push(`<div class="scan-sec"><div class="section-title">Moves</div>${L.moves.list.map((m) =>
      `<div class="share"><span>${esc(m.name)}</span><div class="xpbar"><div style="width:${m.share}%"></div></div><b>${m.share}%</b></div>`).join("")}</div>`);
  } else sec.push(locked(L.moves, "Moves"));
  if (L.drops.open) {
    const d = L.drops;
    sec.push(`<div class="scan-sec"><div class="section-title">Drops</div>
      ${d.money ? `<div class="share"><span>Money</span><b class="wide">${money(d.money[0])} – ${money(d.money[1])}</b></div>` : ""}
      ${d.list.map((x) => `<div class="share"><span>${esc(x.name)}</span><div class="xpbar"><div style="width:${x.chance}%"></div></div><b>${x.chance}%</b></div>`).join("")
        || '<div class="empty-note">Drops nothing.</div>'}</div>`);
  } else sec.push(locked(L.drops, "Drops"));

  showModal(`<div class="scan">
    <div class="scan-head">${icon("reticle")}<div><h2>${esc(e.name)}</h2>
      <div class="detail-sub">${esc(s.type)} · ${s.scanned ? `Scan level ${s.level}` : "Not scanned"}</div></div></div>
    <div class="scan-grid">${sec.join("")}</div>
    <p class="placeholder">${esc(s.text)}</p></div>`, null, "wide");
}
