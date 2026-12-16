// Town activities: the shop, a job, a crafting session, and the Association.
// Shopping and Association business take no time. A job shift and a crafting
// session each use a slot. A rank trial uses the slot and the day's portal entry.

import { ActionDef, forecast, perform } from "../actions.js";
import { Battle } from "../combat/battle.js";
import { items } from "../combat/data.js";
import { data, defaultConfig } from "../data.js";
import { fixed } from "../py.js";
import { Quality } from "../resolution.js";
import { Random } from "../rng.js";
import * as clock from "./clock.js";

const cfgOf = (config) => config || defaultConfig();

// --- shop
export const shopStock = () => data("shop").stock;
export const buyPrice = (itemId) => items()[itemId].value;
export const sellPrice = (itemId, config = null) => Math.trunc(items()[itemId].value * cfgOf(config).economy.sell_fraction);

function shopOpen(state, config) {
  if (!clock.openNow(state, "shop_slots", config)) throw new Error(`the shop is closed in the ${clock.slotName(state, config)}`);
}

/** Buy from the shop (no time). Tools also go to every party member. */
export function buy(state, itemId, count = 1, config = null) {
  shopOpen(state, config);
  if (!shopStock().includes(itemId)) throw new Error("the shop doesn't sell that");
  const cost = buyPrice(itemId) * count;
  if (state.money < cost) throw new Error(`you need ${cost}`);
  state.money -= cost;
  state.inventory.add(itemId, count);
  if (items()[itemId].slot === "tool") {
    for (const ch of state.party) if (ch.items.get(itemId) === 0) ch.giveItem(itemId);
  }
  return cost;
}

export function sell(state, itemId, count = 1, config = null) {
  shopOpen(state, config);
  if (state.inventory.get(itemId) < count) throw new Error("you don't have that many");
  const price = sellPrice(itemId, config);
  if (price <= 0) throw new Error(`the shop won't buy ${items()[itemId].name}`);
  state.inventory.add(itemId, -count);
  state.money += price * count;
  return price * count;
}

// --- job
/** One job shift (one slot): a check per job skill; pay rises with each success. */
export function workShift(state, job = "errands", rng = null, config = null) {
  const j = cfgOf(config).job[job];
  if (!clock.openNow(state, "job_slots", config)) throw new Error(`no ${j.name} in the ${clock.slotName(state, config)}`);
  clock.spendSlot(state, "a shift", config);
  const me = state.protagonist;
  let successes = 0;
  const log = [`You work a shift: ${j.name}. [placeholder]`];
  for (const [skill, difficulty] of j.checks) {
    const [out, use] = me.attempt(skill, difficulty, { rng });
    successes += out.success ? 1 : 0;
    log.push(`  ${me.definition(skill).name}: ${out.success ? "success" : "failure"}`);
    for (const s of use.unlocked) log.push(`  New skill: ${me.definition(s).name}!`);
    for (const [s, a, b] of use.level_ups) log.push(`  ${me.definition(s).name} ${a} -> ${b}`);
  }
  const payment = j.base_pay + j.pay_per_success * successes;
  state.money += payment;
  log.push(`Earned ${payment}.`);
  return { pay: payment, successes, log };
}

// --- crafting
export class Recipe {
  constructor(d) {
    Object.assign(this, { tool: "alchemy_kit" }, d);
    this.tags = [...d.tags];
  }

  action() {
    return new ActionDef({
      id: this.id, name: `Brew ${this.name}`, skill: this.skill, tags: this.tags,
      on_fail: ["ingredients lost"], requires_item: this.tool, graded: true, reveal: { skill: "alchemy" },
    });
  }
}

let recipeCache = null;
export function recipes() {
  return recipeCache || (recipeCache = Object.fromEntries(data("recipes").map((d) => [d.id, new Recipe(d)])));
}

export function hasInputs(state, recipe) {
  return Object.entries(recipe.inputs).every(([i, n]) => state.inventory.get(i) >= n);
}

/** One slot of crafting: craft as much as the materials allow. Masterwork (or a
 * critical success) makes two; a failure loses the inputs. */
export class CraftingSession {
  constructor(state, crafter, tool = "alchemy_kit", rng = null, config = null) {
    if (state.inventory.get(tool) <= 0) throw new Error(`you need an ${items()[tool].name}`);
    if (!Object.values(recipes()).some((r) => hasInputs(state, r))) throw new Error("you don't have the materials for any recipe");
    clock.spendSlot(state, "crafting", config);
    if (crafter.items.get(tool) === 0) crafter.giveItem(tool);
    this.state = state; this.crafter = crafter; this.rng = rng || new Random();
  }

  available() { return Object.values(recipes()).filter((r) => hasInputs(this.state, r)); }

  forecast(recipe) {
    return forecast(this.crafter, recipe.action(), recipe.difficulty, { target: items()[recipe.output].name });
  }

  craft(recipe) {
    if (!hasInputs(this.state, recipe)) throw new Error("not enough materials");
    for (const [i, n] of Object.entries(recipe.inputs)) this.state.inventory.add(i, -n);
    const [out, use] = perform(this.crafter, recipe.action(), recipe.difficulty, { rng: this.rng });
    const name = items()[recipe.output].name;
    const log = use.unlocked.map((s) => `New skill: ${this.crafter.definition(s).name}!`);
    for (const [s, a, b] of use.level_ups) log.push(`${this.crafter.definition(s).name} ${a} -> ${b}`);
    if (!out.success) return { made: 0, quality: null, log: ["The brew fails; ingredients lost.", ...log] };
    const made = out.quality === Quality.MASTERWORK || out.critical ? 2 : 1;
    this.state.inventory.add(recipe.output, made);
    return { made, quality: out.quality, log: [`Made ${name} x${made} (${out.quality}).`, ...log] };
  }
}

// --- the Association and rank trials
export const trials = () => data("trials");

export function rankStatus(state, config = null) {
  const nxt = clock.nextRank(state, config);
  const total = clock.attributeTotal(state);
  if (nxt === null) return `Rank ${state.rank}. There is no higher rank.`;
  const need = cfgOf(config).ranks.eligible[nxt];
  const word = total >= need ? "eligible for the trial" : "not yet eligible";
  return `Rank ${state.rank}. Total attributes ${fixed(total, 0)} / ${need} for ${nxt}: ${word}.`;
}

/** The rank trial: a solo fight. Uses the slot and the day's portal entry. */
export function startTrial(state, rng = null, config = null) {
  const nxt = clock.nextRank(state, config);
  if (nxt === null || !clock.eligible(state, config)) throw new Error("you are not eligible for a trial");
  if (!(nxt in trials())) throw new Error(`the ${nxt}-rank trial isn't written yet [placeholder]`);
  const me = state.protagonist;
  if (me.down) throw new Error("you can't take the trial while down");
  clock.authorizePortal(state, config);
  return new Battle([me], trials()[nxt].enemies, {
    inventory: state.inventory, rng, bestiary: state.bestiary, scan_depth: state.scan_depth,
  });
}

/** Win: rank up. Lose or flee: no game over; try again another day. */
export function finishTrial(state, battle, config = null) {
  if (battle.outcome === null) throw new Error("the trial isn't over");
  if (battle.outcome === "victory") {
    state.rank = clock.nextRank(state, config);
    return true;
  }
  return false;
}
