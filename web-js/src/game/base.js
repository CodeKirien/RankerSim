// The base: a pocket dimension that holds areas from completed portals.
//
//   anchor(state, biomeId)          spend a completed portal's core to add its area
//   offer(state, biomeId, item, n)  feed materials from that world: growth
//   regrow(state)                   each night: enemies and nodes come back
//   BaseExpedition.enter(...)       the day's one entry, under dungeon rules
//
// A base expedition follows every dungeon rule: it uses the day's portal entry
// and a slot, HP and Mana don't recover inside, items are the only healing,
// statuses tick with each activity, and a wipe is a game over. The hub counts
// as a safe room. Time stands still inside.

import { Battle } from "../combat/battle.js";
import { items } from "../combat/data.js";
import { data, defaultConfig } from "../data.js";
import { Random } from "../rng.js";
import * as clock from "./clock.js";
import { Loot, rollLoot, tickConditions } from "./expedition.js";
import { BASE, BiomeState, WORLD } from "./state.js";

const cfgOf = (config) => config || defaultConfig();

let defs = null;
export function biomeDefs() {
  return defs || (defs = Object.fromEntries(data("biomes").biomes.map((d) => [d.id, d])));
}

// --- levels, caps, regrowth
export function level(b, config = null) {
  const pts = cfgOf(config).base.level_points;
  let best = 0;
  pts.forEach((need, i) => { if (b.growth >= need) best = Math.max(best, i + 1); });
  return best;
}

const bonusCap = (b, config) => cfgOf(config).base.cap_per_level * (level(b, config) - 1);
export const encounterCap = (biomeId, b, config = null) => biomeDefs()[biomeId].encounter_cap + bonusCap(b, config);
export const nodeCap = (node, b, config = null) => node.cap + bonusCap(b, config);
const regrowRate = (rate, b, config) => rate * (1 + cfgOf(config).base.regrow_per_level * (level(b, config) - 1));

/** Called each night: every biome's enemies and nodes grow back, to their caps. */
export function regrow(state, days = 1, config = null) {
  for (const [biomeId, b] of Object.entries(state.base)) {
    const d = biomeDefs()[biomeId];
    b.encounters = Math.min(encounterCap(biomeId, b, config), b.encounters + days * regrowRate(d.encounter_regrow, b, config));
    for (const node of d.nodes) {
      b.nodes[node.id] = Math.min(nodeCap(node, b, config), (b.nodes[node.id] ?? 0.0) + days * regrowRate(node.regrow, b, config));
    }
  }
}

export function addGrowth(state, biomeId, points, config = null) {
  const b = state.base[biomeId];
  const old = level(b, config);
  b.growth += points;
  const now = level(b, config);
  const log = [];
  for (let lvl = old + 1; lvl <= now; lvl++) log.push(`${biomeDefs()[biomeId].name} grows to level ${lvl}. [placeholder]`);
  return log;
}

export function describe(state, biomeId, config = null) {
  const d = biomeDefs()[biomeId], b = state.base[biomeId];
  const nodes = d.nodes.map((n) => `${n.name} ${Math.floor(b.nodes[n.id] ?? 0)}/${nodeCap(n, b, config)}`).join(", ");
  return `${d.name}: level ${level(b, config)} (${b.growth} growth). Enemy groups ` +
    `${Math.floor(b.encounters)}/${encounterCap(biomeId, b, config)}; ${nodes}`;
}

// --- anchoring and offerings (no time)
/** Biomes whose portal is complete and whose core is in the inventory. */
export function anchorable(state) {
  return Object.entries(biomeDefs()).filter(([bid, d]) => !(bid in state.base)
    && state.progress(d.portal).completed && state.inventory.get(d.core) > 0).map(([bid]) => bid);
}

/** Spend the core to anchor a completed portal's area. It arrives full. */
export function anchor(state, biomeId, config = null) {
  if (!(biomeId in biomeDefs())) throw new Error(`no biome '${biomeId}'`);
  const d = biomeDefs()[biomeId];
  if (biomeId in state.base) throw new Error("that area is already anchored");
  if (!state.progress(d.portal).completed) throw new Error("only areas from completed portals can be anchored");
  if (state.inventory.get(d.core) <= 0) throw new Error(`you need the ${items()[d.core].name}`);
  state.inventory.add(d.core, -1);
  const b = state.base[biomeId] = new BiomeState();
  b.encounters = encounterCap(biomeId, b, config);
  b.nodes = Object.fromEntries(d.nodes.map((n) => [n.id, nodeCap(n, b, config)]));
  return `${d.name} is anchored in the base. [placeholder]`;
}

/** Feed a biome materials from its own world (it only takes those). */
export function offer(state, biomeId, itemId, count = 1, config = null) {
  if (!(biomeId in state.base)) throw new Error("that area isn't anchored");
  const value = (biomeDefs()[biomeId].offerings || {})[itemId];
  if (value === undefined) throw new Error(`the biome doesn't take ${items()[itemId].name}`);
  if (state.inventory.get(itemId) < count) throw new Error("you don't have that many");
  state.inventory.add(itemId, -count);
  return [`Offered ${items()[itemId].name} x${count}: +${value * count} growth.`, ...addGrowth(state, biomeId, value * count, config)];
}

// --- the base expedition
export class BaseExpedition {
  constructor(state, rng = null) {
    if (state.location.where !== BASE) throw new Error("the party is not in the base");
    this.state = state;
    this.biome_id = state.location.biome;
    this.rng = rng || new Random();
    this.battle = null;
  }

  /** The day's one entry (shared with portals), and a slot. */
  static enter(state, biomeId, rng = null, config = null) {
    if (state.location.where !== WORLD) throw new Error("go to the base from town");
    if (!(biomeId in state.base)) throw new Error("that area isn't anchored");
    clock.authorizePortal(state, config);
    state.location = { where: BASE, biome: biomeId };
    return new BaseExpedition(state, rng);
  }

  get biome() { return this.state.base[this.biome_id]; }
  get definition() { return biomeDefs()[this.biome_id]; }
  /** Between activities: counts as a safe room (save, leave). */
  get at_hub() { return this.battle === null; }

  leave() {
    if (!this.at_hub) throw new Error("finish the fight first");
    this.state.location = { where: WORLD };
  }

  /** Start a fight with one of the biome's enemy groups (if any remain). */
  fight() {
    if (!this.at_hub) throw new Error("finish the fight first");
    if (this.biome.encounters < 1) throw new Error("no enemies left here today");
    const log = tickConditions(this.state);
    const group = this.rng.choice(this.definition.encounters);
    this.battle = new Battle(this.state.party, group, {
      inventory: this.state.inventory, rng: this.rng, bestiary: this.state.bestiary, scan_depth: this.state.scan_depth,
    });
    return [this.battle, log];
  }

  /** Victory: loot, growth, one group fewer. Fled: nothing changes. Defeat: game over. */
  finishFight(config = null) {
    const b = this.battle;
    if (b === null || b.outcome === null) throw new Error("no finished fight");
    this.battle = null;
    const loot = new Loot(), log = [];
    if (b.outcome === "victory") {
      this.biome.encounters -= 1;
      for (const e of b.enemies) if (e.down) loot.add(rollLoot(e.enemy.id, this.rng));
      const lvl = level(this.biome, config);
      for (const [at, rewards] of Object.entries(this.definition.level_rewards || {})) {
        if (lvl >= Number(at)) {
          for (const r of rewards) if (this.rng.random() < r.chance) loot.items.add(r.item, 1);
        }
      }
      this.state.money += loot.money;
      for (const [k, n] of loot.items) this.state.inventory.add(k, n);
      log.push(...addGrowth(this.state, this.biome_id, cfgOf(config).base.growth_per_fight, config));
    } else if (b.outcome === "defeat") {
      this.state.flags.add("game_over");
    }
    return [b.outcome, loot, log];
  }

  gatherable() {
    return this.definition.nodes.filter((n) => (this.biome.nodes[n.id] ?? 0) >= 1);
  }

  /** Work a node with one party member's skill. The node is used up either way. */
  gather(nodeId, member = 0, config = null) {
    if (!this.at_hub) throw new Error("finish the fight first");
    const node = this.gatherable().find((n) => n.id === nodeId);
    if (!node) throw new Error("nothing left to gather there today");
    const ch = this.state.party[member];
    if (ch.down) throw new Error(`${ch.name} is down`);
    const log = tickConditions(this.state);
    this.biome.nodes[nodeId] -= 1;
    const [out, use] = ch.attempt(node.skill, node.difficulty, { rng: this.rng });
    for (const s of use.unlocked) log.push(`${ch.name} learns ${ch.definition(s).name}!`);
    let found = 0;
    if (out.success) {
      const [lo, hi] = node.yield;
      found = this.rng.randint(lo, hi) + (out.critical ? 1 : 0);
      this.state.inventory.add(node.item, found);
      log.push(`${ch.name} gathers ${items()[node.item].name} x${found}.`);
    } else {
      log.push(`${ch.name} finds nothing usable.`);
    }
    log.push(...addGrowth(this.state, this.biome_id, cfgOf(config).base.growth_per_gather, config));
    return { found, log };
  }
}
