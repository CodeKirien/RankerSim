// Combat data: items, moves, enemies, and the starting party (all JSON).

import { data } from "../data.js";
import { Character, SkillState } from "../character.js";
import { defaultSkillbook } from "../skills.js";

const ITEM_DEFAULTS = {
  tier: "common", value: 0, skill: null, style: null, implement: false, might: 0.0, accuracy: 0.0,
  weight: 0.0, crit: 0.0, weight_class: "normal", rating: 0.0, block: 0.0, element: null,
  recoverable: false, heal: 0.0, mana: 0.0, revive: 0.0, cure: [],
};

export class Item {
  constructor(fields) { Object.assign(this, ITEM_DEFAULTS, fields); Object.freeze(this); }
  static fromDict(d) {
    d = { ...d };
    d.weight_class = d.class ?? "normal";
    delete d.class;
    d.cure = [...(d.cure || [])];
    return new Item(d);
  }
  get ranged() { return this.style === "marksmanship"; }
}

const MOVE_DEFAULTS = {
  skill: null, style: null, school: null, subskill: null, base: 0.0, accuracy: 0.0, element: null,
  status: null, weight: "normal", finisher: {}, revive: 0.0, hit_bonus: 0.0, crit_bonus: 0.0, cures: [],
};

/** A technique, spell, heal, or revive. Power and Stagger are 1-5 notches. */
export class Move {
  constructor(fields) { Object.assign(this, MOVE_DEFAULTS, fields); Object.freeze(this); }
  get offensive() { return this.kind === "technique" || this.kind === "spell"; }
  get uses_mana() { return ["spell", "heal", "revive", "cure"].includes(this.kind); }
}

const ENEMY_DEFAULTS = {
  weak: [], resist: [], immune: [], moves: {}, phases: [], attributes: null, offhand: null,
  stagger_bar: null, hp_mult: 1.0,
};

export class EnemyDef {
  constructor(fields) { Object.assign(this, ENEMY_DEFAULTS, fields); Object.freeze(this); }
  get boss() { return this.rank === "boss"; }
}

let cache = null;
function tables() {
  if (cache) return cache;
  cache = {
    items: Object.fromEntries(data("items").map((d) => [d.id, Item.fromDict(d)])),
    moves: Object.fromEntries(data("moves").map((d) => [d.id, new Move({ ...d, cures: [...(d.cures || [])] })])),
    enemies: Object.fromEntries(data("enemies").map((d) => [d.id, new EnemyDef({ ...d })])),
  };
  return cache;
}

export const items = () => tables().items;
export const moves = () => tables().moves;
export const enemies = () => tables().enemies;

/** Equipment is an item id from items.json, or an Item built on the fly. */
export function resolveItem(item) {
  if (item === null || item === undefined || item instanceof Item) return item ?? null;
  const it = items()[item];
  if (!it) throw new Error(`unknown item '${item}'`);
  return it;
}

/** Why this off-hand can't go with this weapon, or null if it can. */
export function offhandProblem(weapon, offhand, dualTypes = ["daggers", "swords"]) {
  const main = resolveItem(weapon), off = resolveItem(offhand);
  if (off === null) return null;
  if (main !== null && main.style !== "one_handed" && !main.implement) return `${main.name} needs both hands`;
  if (off.slot === "shield") return null;
  if (off.slot !== "weapon") return `${off.name} can't be held in the off hand`;
  if (main === null || main.implement) return "dual wielding needs a weapon in each hand";
  for (const w of [main, off]) {
    if (w.style !== "one_handed" || !dualTypes.includes(w.skill)) return `${w.name} can't be dual wielded`;
  }
  return null;
}

/** A character with the given skill levels already learned. */
export function buildCharacter(name, skills, { weapon = null, armor = null, book = null, attributes = null, offhand = null } = {}) {
  const problem = offhandProblem(weapon, offhand);
  if (problem) throw new Error(problem);
  const ch = new Character(name, { book: book || defaultSkillbook() });
  for (const [id, level] of Object.entries(skills)) ch.skills.set(id, new SkillState(id, { level }));
  for (const [slot, it] of [["weapon", weapon], ["armor", armor], ["offhand", offhand]]) {
    if (it) {
      ch.equipment[slot] = it;
      ch.items.add(it instanceof Item ? it.id : it);
    }
  }
  if (attributes !== null && attributes !== undefined) ch.attribute_override = { ...attributes };
  return ch;
}

/** Enemies are built from the same skill system as the party. */
export function enemyCharacter(e) {
  return buildCharacter(e.name, e.skills, { weapon: e.weapon, armor: e.armor, attributes: e.attributes, offhand: e.offhand });
}

export function companionDefs() { return data("companions").companions; }

export function buildCompanion(d) {
  const b = d.build;
  const ch = buildCharacter(d.name, b.skills, { weapon: b.weapon ?? null, armor: b.armor ?? null, offhand: b.offhand ?? null });
  ch.companion_id = d.id;
  return ch;
}

export function buildProtagonist() {
  const m = data("party").members[0];
  const ch = buildCharacter(m.name, m.skills, { weapon: m.weapon ?? null, armor: m.armor ?? null, offhand: m.offhand ?? null });
  ch.protagonist = true;
  return ch;
}

export function startingInventory() { return { ...data("party").inventory }; }

/** The protagonist plus every companion that starts in the party. */
export function sampleParty() {
  const party = [buildProtagonist(), ...companionDefs().filter((d) => d.starts_in_party).map(buildCompanion)];
  return [party, startingInventory()];
}
