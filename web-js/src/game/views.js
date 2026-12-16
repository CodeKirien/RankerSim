// What the browser's panels and pop-up screens show, built from the game state.
// Every function returns plain JSON-ready data (the same shape the Python
// server sent). Nothing here changes the game.

import { ENEMY, partyPools } from "../combat/battle.js";
import { items, moves, resolveItem } from "../combat/data.js";
import { CombatRules } from "../combat/rules.js";
import { round, sum, title } from "../py.js";
import * as bonds from "./bonds.js";
import * as clock from "./clock.js";
import * as gear from "./gear.js";
import * as town from "./town.js";
import { lootTables } from "./expedition.js";
import { WORLD } from "./state.js";

export const CATEGORY_ORDER = ["weapons", "armor", "consumables", "materials", "key"];

const pool = (cur, top) => ({ cur: round(cur === null ? top : cur), max: round(top) });
const sortedKeys = (o) => Object.keys(o).sort();
const sumOf = (o) => sum(Object.values(o));
const roundAll = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, round(v)]));

/** HP, Mana and Stamina outside a fight (Stamina is always full then). */
function pools(state, ch) {
  const [maxHp, maxMana] = partyPools(ch, state.party.length);
  const a = ch.attributes();
  return { hp: pool(ch.hp, maxHp), mp: pool(ch.mana, maxMana), sp: pool(null, CombatRules.fromConfig().maxStamina(a.END, a.STR)) };
}

// --- items
export function itemCard(itemId, count = null) {
  const it = items()[itemId];
  const usable = it.slot === "consumable" && Boolean(it.heal || it.mana || it.revive || (it.cure && it.cure.length));
  return {
    id: it.id, name: it.name, cat: gear.category(it), slot: it.slot, tier: it.tier, value: it.value,
    sell: town.sellPrice(it.id), lines: gear.describe(it), equip: [...gear.slotsFor(it)], usable, count,
  };
}

function equipment(ch) {
  const out = {};
  for (const slot of gear.SLOTS) {
    const it = resolveItem(ch.equipment[slot] ?? null);
    out[slot] = it ? itemCard(it.id) : null;
  }
  return out;
}

/** Bag entries sorted by item id, like Python's sorted(inventory.items()). */
const bagEntries = (inv) => [...inv].filter(([, n]) => n > 0).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));

export function inventoryData(game, notice = null) {
  const s = game.state;
  const members = s.party.map((ch, i) => ({
    index: i, name: ch.name, down: ch.down, ...pools(s, ch), conditions: sortedKeys(ch.conditions), equipment: equipment(ch),
  }));
  return {
    money: s.money, members, bag: bagEntries(s.inventory).map(([i, n]) => itemCard(i, n)),
    categories: [...CATEGORY_ORDER], slot_names: { ...gear.SLOT_NAMES }, notice,
  };
}

export function shopData(game, notice = null) {
  const s = game.state;
  const isOpen = clock.openNow(s, "shop_slots");
  const stock = town.shopStock().map((i) => ({ ...itemCard(i, s.inventory.get(i)), price: town.buyPrice(i) }));
  const sellable = bagEntries(s.inventory).filter(([i]) => town.sellPrice(i) > 0)
    .map(([i, n]) => ({ ...itemCard(i, n), price: town.sellPrice(i) }));
  return {
    money: s.money, open: isOpen, closed: isOpen ? null : `The shop is closed in the ${clock.slotName(s)}.`,
    stock, sellable, notice, keeper: "[Placeholder shopkeeper]", blurb: "[placeholder shop description]",
  };
}

// --- party
function skills(ch) {
  const list = [...ch.skills.values()].sort((a, b) => b.level - a.level || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return list.map((st) => {
    const d = ch.definition(st.id);
    const need = ch.xpNeeded(st.id);
    return {
      id: st.id, name: d.name, level: st.level, kind: d.kind, parent: d.parent ? ch.definition(d.parent).name : null,
      progress: need ? Math.min(1.0, st.xp / need) : 0.0,
    };
  });
}

function memberCard(s, ch, inParty) {
  const attrs = ch.attributes();
  const cid = ch.companion_id;
  const card = {
    name: ch.name, protagonist: ch.protagonist, companion: cid, in_party: inParty, down: ch.down,
    conditions: sortedKeys(ch.conditions), tactic: ch.tactic, attributes: roundAll(attrs),
    attribute_total: round(sumOf(attrs)), equipment: equipment(ch), skills: skills(ch), ...pools(s, ch), bond: null,
  };
  if (cid && cid in s.bonds) {
    const b = s.bonds[cid];
    const r = bonds.rank(b);
    const need = bonds.cfgOf().bonds.rank_points;
    card.bond = { rank: r, ceiling: b.ceiling, points: b.points, next: r < Math.min(b.ceiling, need.length) ? need[r] : null };
  }
  return card;
}

export function partyData(game, notice = null) {
  const s = game.state;
  return {
    roster: [...s.party.map((ch) => memberCard(s, ch, true)), ...s.bench.map((ch) => memberCard(s, ch, false))],
    tactics: [...bonds.TACTICS], max_size: bonds.cfgOf().party.max_size,
    in_town: s.location.where === WORLD, money: s.money, notice,
  };
}

// --- battle
const BANDS = [["Critical", "Wounded", "Healthy"], ["Low", "Mid", "High"]];

/** An enemy's bar: exact once scanned, otherwise only a rough band. */
function gauge(b, e, cur, top, words) {
  const frac = top ? Math.max(0.0, Math.min(1.0, cur / top)) : 0.0;
  if (b.scanned(e)) return { cur: round(cur), max: round(top), frac, exact: true };
  const band = frac < 1 / 3 ? 0 : frac < 2 / 3 ? 1 : 2;
  return { band: words[band], frac: (band + 1) / 3, exact: false };
}

function moveName(moveId) {
  if (moveId === "basic") return "Basic attack";
  return moveId in moves() ? moves()[moveId].name : title(moveId.replaceAll("_", " "));
}

/** What a scan of this enemy's type has revealed, layer by layer. Locked layers
 * come back with the level they need. */
export function scanInfo(b, e) {
  const d = e.enemy;
  const need = b.rules.cfg.scan_reveal;
  const level = b.scanLevel(e);
  const layers = {};
  const layer = (name, content) => {
    layers[name] = b.reveals(e, name) ? { open: true, ...content } : { open: false, needs: need[name] };
  };
  layer("stats", {
    hp: [round(e.hp), round(e.max_hp)], stagger: [round(e.stagger), round(e.stagger_max)],
    rank: title(d.rank), kind: title(d.profile),
    weapon: resolveItem(d.weapon ?? null)?.name ?? null, armor: resolveItem(d.armor ?? null)?.name ?? null,
  });
  layer("affinities", { weak: [...d.weak], resist: [...d.resist], immune: [...d.immune] });
  const total = sumOf(d.moves) || 1;
  layer("moves", { list: Object.entries(d.moves).map(([m, w]) => ({ name: moveName(m), share: round((100 * w) / total) })) });
  const table = lootTables()[d.id] || {};
  layer("drops", {
    money: table.money ?? null,
    list: (table.drops || []).map((x) => ({ name: items()[x.item].name, chance: round(100 * x.chance) })),
  });
  return { name: e.name, type: d.name, level, scanned: level > 0, layers, text: "[placeholder bestiary entry]" };
}

function battleMember(c, current) {
  return {
    name: c.name, hp: pool(c.hp, c.max_hp), mp: pool(c.mana, c.max_mana), sp: pool(c.stamina, c.max_stamina),
    down: c.down, statuses: sortedKeys(c.statuses), acting: c === current,
  };
}

function battleEnemy(b, e) {
  const state = e.fled ? "fled" : e.down ? "defeated" : "active";
  return {
    name: e.name, state, acting: e === b.current,
    hp: gauge(b, e, e.hp, e.max_hp, BANDS[0]), stagger: gauge(b, e, e.stagger, e.stagger_max, BANDS[1]),
    staggered: e.staggered, pressured: e.pressured, statuses: sortedKeys(e.statuses), scanned: b.scanned(e), scan: scanInfo(b, e),
  };
}

export function sidebar(game) {
  const s = game.state;
  if (s === null) return null;
  const me = s.protagonist;
  const attrs = me.attributes();
  const out = {
    name: me.name, rank: s.rank, money: s.money, when: clock.describe(s), where: game.where(),
    rent_owed: s.rent.owed, housed: s.rent.housed, attributes: roundAll(attrs),
    attribute_total: round(sumOf(attrs)), party: [], battle: null,
  };
  const b = game.battle ?? null;
  if (b !== null) {
    out.party = b.party.map((c) => battleMember(c, b.current));
    out.battle = {
      enemies: b.enemies.map((e) => battleEnemy(b, e)),
      queue: b.queuePreview(6).map((c) => ({ name: c.name, enemy: c.side === ENEMY })),
      insight: b.insight,
    };
  } else {
    for (const ch of s.party) {
      out.party.push({ name: ch.name, ...pools(s, ch), down: ch.down, statuses: sortedKeys(ch.conditions), acting: false });
    }
  }
  return out;
}
