// Companions and bonds: a data-driven engine. The characters and their writing
// live in data/companions.json; this module only runs the rules. See the Python
// version (rankersim/game/bonds.py) for the full companions.json format.
//
// Bonds rank up from points earned by spending time together (one slot). The
// rank is the highest rank whose point total is reached (config
// bonds.rank_points), never above the bond's ceiling. Offenses lower the
// ceiling for good. Story code can call addPoints, offend, setCeiling, recruit
// and setTerms directly; none of them write any text.

import { SkillState } from "../character.js";
import { buildCompanion, companionDefs, items } from "../combat/data.js";
import { defaultConfig } from "../data.js";
import * as clock from "./clock.js";
import { BondState, WORLD } from "./state.js";

export const TACTICS = ["manual", "assault", "support", "conserve"];

export const cfgOf = (config) => config || defaultConfig();

export function definition(companionId) {
  const d = companionDefs().find((x) => x.id === companionId);
  if (!d) throw new Error(`no companion '${companionId}' in companions.json`);
  return d;
}

// --- ranks
export function rankFromPoints(points, config = null) {
  const thresholds = cfgOf(config).bonds.rank_points;
  if (points < thresholds[0]) return 0;
  let best = 0;
  thresholds.forEach((need, i) => { if (points >= need) best = Math.max(best, i + 1); });
  return best;
}

export const rank = (bond, config = null) => Math.min(rankFromPoints(bond.points, config), bond.ceiling);

/** Points can't bank past the ceiling: the next rank's threshold - 1. */
export function pointsCap(bond, config = null) {
  const thresholds = cfgOf(config).bonds.rank_points;
  if (bond.ceiling >= thresholds.length) return 10 ** 9;
  return thresholds[bond.ceiling] - 1;
}

export function describe(state, companionId, config = null) {
  const b = state.bonds[companionId];
  const r = rank(b, config);
  const thresholds = cfgOf(config).bonds.rank_points;
  const nxt = r < Math.min(b.ceiling, thresholds.length) ? `, next rank at ${thresholds[r]} pts`
    : b.ceiling < thresholds.length ? " (at its ceiling)" : " (max)";
  return `${definition(companionId).name}: bond rank ${r}/${b.ceiling}, ${b.points} pts${nxt}`;
}

/** Change bond points (never below 0 or past the ceiling) and pay out the
 * rewards of every rank newly reached. Rewards are given only once. */
export function addPoints(state, companionId, points, config = null) {
  const b = state.bonds[companionId];
  const old = rank(b, config);
  b.points = Math.max(0, Math.min(pointsCap(b, config), b.points + points));
  const now = rank(b, config);
  const result = { old_rank: old, new_rank: now, log: [] };
  const d = definition(companionId);
  for (let r = old + 1; r <= now; r++) {
    result.log.push(`Bond with ${d.name} reached rank ${r}.`);
    if (String(r) in (d.rank_text || {})) result.log.push(d.rank_text[String(r)]);
    if (!b.rewards_done.includes(r)) {
      b.rewards_done.push(r);
      for (const reward of (d.rank_rewards || {})[String(r)] || []) result.log.push(...give(state, companionId, reward));
    }
  }
  if (now < old) result.log.push(`Bond with ${d.name} fell to rank ${now}.`);
  return result;
}

function give(state, companionId, reward) {
  const who = reward.to === "companion" ? state.companion(companionId) : state.protagonist;
  const log = reward.text ? [reward.text] : [];
  let fresh = [];
  if ("flag" in reward) {
    fresh = who.grantFlag(reward.flag);
  } else if ("skill" in reward) {
    if (!who.has(reward.skill)) {
      who.skills.set(reward.skill, new SkillState(reward.skill, { level: 1 }));
      fresh = [reward.skill, ...who.checkUnlocks()];
    }
  } else if ("item" in reward) {
    state.inventory.add(reward.item, 1);
    log.push(`Received ${items()[reward.item].name}.`);
  }
  for (const s of fresh) log.push(`${who.name} learns ${who.definition(s).name}!`);
  return log;
}

/** An offense lowers the ceiling for good (repair only reaches it). */
export function offend(state, companionId, offense, drop = null, config = null) {
  const c = cfgOf(config).bonds;
  const b = state.bonds[companionId];
  const old = rank(b, config);
  b.offenses.push(offense);
  b.ceiling = Math.max(c.min_ceiling, b.ceiling - (drop === null || drop === undefined ? c.offense_ceiling_drop : drop));
  b.points = Math.min(b.points, pointsCap(b, config));
  return { old_rank: old, new_rank: rank(b, config),
    log: [`Something has changed between you and ${definition(companionId).name}. [placeholder]`] };
}

/** For story events that fix a ceiling directly (raising one included). */
export function setCeiling(state, companionId, ceiling, config = null) {
  const b = state.bonds[companionId];
  b.ceiling = Math.max(cfgOf(config).bonds.min_ceiling, Math.min(ceiling, cfgOf(config).bonds.max_rank));
  b.points = Math.min(b.points, pointsCap(b, config));
}

/** Store a relationship's agreed terms (e.g. "exclusive" or "open"). */
export function setTerms(state, companionId, terms) { state.bonds[companionId].terms = terms; }

// --- recruiting and the party
/** Meet a companion: they go on the bench (or into the party if there's room and
 * join is true) with a fresh bond. */
export function recruit(state, companionId, join = false, config = null) {
  if (companionId in state.bonds) throw new Error(`${companionId} is already recruited`);
  const d = definition(companionId);
  const ch = buildCompanion(d);
  state.bonds[companionId] = new BondState({ ceiling: d.ceiling ?? cfgOf(config).bonds.max_rank });
  if (join && state.party.length < cfgOf(config).party.max_size) state.party.push(ch);
  else state.bench.push(ch);
  return ch;
}

function inTown(state) {
  if (state.location.where !== WORLD) throw new Error("change the party in town");
}

/** Party changes take no time, but only in town. Max four, with you. */
export function join(state, companionId, config = null) {
  inTown(state);
  const ch = state.companion(companionId);
  if (state.party.includes(ch)) throw new Error(`${ch.name} is already in the party`);
  if (state.party.length >= cfgOf(config).party.max_size) throw new Error("the party is full");
  state.bench.splice(state.bench.indexOf(ch), 1);
  state.party.push(ch);
}

export function leave(state, companionId) {
  inTown(state);
  const ch = state.companion(companionId);
  if (!state.party.includes(ch)) throw new Error(`${ch.name} isn't in the party`);
  state.party.splice(state.party.indexOf(ch), 1);
  state.bench.push(ch);
}

export function setTactic(state, companionId, tactic) {
  if (!TACTICS.includes(tactic)) throw new Error(`tactic must be one of ${TACTICS.join(", ")}`);
  state.companion(companionId).tactic = tactic;
}

// --- time together
/** The choices on offer now (by slot and bond rank). */
export function hangouts(state, companionId, config = null) {
  const r = rank(state.bonds[companionId], config);
  const now = clock.slotName(state, config);
  return (definition(companionId).hangouts || []).filter((h) => (h.slots || [now]).includes(now)
    && (h.min_rank ?? 0) <= r && r <= (h.max_rank ?? 99));
}

/** Time with a companion: one slot. Earns (or loses) bond points, may lower the
 * ceiling, and trains whatever the choice practises. */
export function spendTime(state, companionId, hangoutId, rng = null, config = null) {
  if (!(companionId in state.bonds)) throw new Error(`${companionId} has not been recruited`);
  if (state.location.where !== WORLD) throw new Error("you can only spend time together in town");
  const h = hangouts(state, companionId, config).find((x) => x.id === hangoutId);
  if (!h) throw new Error("that isn't something you can do together now");
  clock.spendSlot(state, "time together", config);
  const ch = state.companion(companionId);
  const log = [h.text];
  for (const [skill, difficulty] of h.trains || []) {
    const [, use] = ch.attempt(skill, difficulty, { rng });
    for (const s of use.unlocked) log.push(`${ch.name} learns ${ch.definition(s).name}!`);
    for (const [s, a, b] of use.level_ups) log.push(`${ch.name}'s ${ch.definition(s).name} ${a} -> ${b}`);
  }
  const before = state.bonds[companionId].points;
  const result = addPoints(state, companionId, h.points ?? 0, config);
  const gained = state.bonds[companionId].points - before;
  log.push(`Bond with ${definition(companionId).name}: ${gained >= 0 ? "+" : ""}${gained} (${state.bonds[companionId].points} pts).`);
  if (h.offense) {
    const hurt = offend(state, companionId, h.id, h.ceiling_drop ?? null, config);
    result.log.push(...hurt.log);
    result.new_rank = hurt.new_rank;
  }
  result.log = [...log, ...result.log];
  return result;
}
