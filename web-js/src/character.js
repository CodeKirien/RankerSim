// Layer 1: a character's skills, attributes, XP, unlocks and evolutions.
// Actions emit tags; skills listen for tags. record() is the one entry point
// that turns a tagged action into unlock progress and XP.

import { Check, Resolver } from "./resolution.js";
import { ATTRIBUTES, Progression, defaultSkillbook } from "./skills.js";
import { Counter } from "./py.js";

const CONDITION_KEYS = [["count", "tag"], ["count", "tag", "while"], ["item"], ["flag"], ["level", "skill"]];
const sameKeys = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

/** Key for tag_counts: a (tag, state) pair, state null when not under a state. */
export const tagKey = (tag, state = null) => JSON.stringify([tag, state ?? null]);

export class SkillState {
  constructor(id, { level = 1, xp = 0.0, form = null, milestones_done = new Set() } = {}) {
    this.id = id;  // the skill's slot; evolved forms keep their original slot id
    this.level = level;
    this.xp = xp;  // progress toward the next level
    this.form = form;
    this.milestones_done = milestones_done;
  }
}

/** What one tagged action did to the character. */
export class UseResult {
  constructor({ xp = {}, level_ups = [], unlocked = [], evolutions = [] } = {}) {
    this.xp = xp;
    this.level_ups = level_ups;  // [skill, old, new]
    this.unlocked = unlocked;
    this.evolutions = evolutions;  // [skill, milestone, options]
  }
}

export class Character {
  constructor(name = "[placeholder]", { book = null, progression = null, resolver = null } = {}) {
    this.name = name;
    this.book = book || defaultSkillbook();
    this.prog = progression || Progression.fromConfig();
    this.resolver = resolver || Resolver.fromConfig();
    this.skills = new Map();
    this.items = new Counter();
    this.flags = new Set();
    this.tag_counts = new Counter();
    // Combat state that outlives a fight.
    this.equipment = { weapon: null, armor: null };
    this.hp = null;  // null = full
    this.mana = null;
    this.down = false;  // stays down until revived, even after a fight
    this.conditions = {};  // statuses that persist (poison)
    this.deaths = 0;
    this.protagonist = false;  // only the protagonist can draw on Lone Wolf
    // Companions: their id in companions.json, and how they act in battle.
    this.companion_id = null;
    this.tactic = "manual";
    this.attribute_override = null;  // fixed attributes (balance builds)
  }

  // --- lookup
  has(skillId) { return this.skills.has(skillId); }

  level(skillId) {
    const s = this.skills.get(skillId);
    return s ? s.level : 0;
  }

  /** The skill's current definition, after any evolution. */
  definition(skillId) {
    const s = this.skills.get(skillId);
    return this.book.form(skillId, s ? s.form : null);
  }

  subskillsOf(skillId) {
    return [...this.skills.values()].filter((s) => this.book.get(s.id).parent === skillId);
  }

  mainList() {
    return [...this.skills.values()].filter((s) => this.book.get(s.id).kind !== "subskill");
  }

  // --- attributes and power
  attributes() {
    if (this.attribute_override !== null) {
      return Object.fromEntries(ATTRIBUTES.map((a) => [a, Number(this.attribute_override[a] ?? 0.0)]));
    }
    const contributions = Object.fromEntries(ATTRIBUTES.map((a) => [a, []]));
    for (const state of this.skills.values()) {
      const d = this.definition(state.id);
      if (d.feeds_attributes) {
        for (const [attr, share] of Object.entries(d.attributes)) contributions[attr].push(state.level * share);
      }
    }
    return Object.fromEntries(ATTRIBUTES.map((a) => [a, this.prog.falloff(contributions[a])]));
  }

  totalAttributes() {
    return Object.values(this.attributes()).reduce((a, b) => a + b, 0);
  }

  /** Attribute bonuses are averaged (weighted by the split), never added. */
  bonus(split, attrs) {
    return Object.entries(split).reduce((s, [a, share]) => s + share * this.resolver.attributeBonus(attrs[a]), 0);
  }

  power(skillId, modifiers = null) {
    const d = this.definition(skillId);
    const attrs = this.attributes();
    const mods = Object.values(modifiers || {}).reduce((a, b) => a + b, 0);
    if (d.kind === "subskill") return this.power(d.parent, modifiers);
    if (d.kind === "child") {
      if (!this.has(skillId)) throw new Error(`${skillId} is not unlocked`);
      const weights = { [skillId]: d.self_weight, ...d.parents };
      const total = Object.values(weights).reduce((a, b) => a + b, 0);
      const scale = Math.min(1.0, this.prog.cfg.child_weight_cap / total);
      const skillPart = Object.entries(weights).reduce((s, [id, w]) => s + w * scale * this.level(id), 0);
      return skillPart + this.bonus(d.attributes, attrs) + mods;
    }
    if (d.kind === "core") return this.level(skillId) + this.bonus(d.attributes, attrs) + mods;
    throw new Error(`${d.kind} skills add no raw power`);
  }

  check(skillId, difficulty, modifiers = null) {
    const d = this.definition(skillId);
    if (d.kind === "subskill") {
      return Check(this.power(skillId, modifiers), difficulty, this.level(d.parent), this.level(skillId));
    }
    return Check(this.power(skillId, modifiers), difficulty, this.level(skillId));
  }

  // --- unlocks
  conditionMet(cond) {
    const keys = Object.keys(cond).sort();
    if (!CONDITION_KEYS.some((k) => sameKeys(k, keys))) {
      throw new Error(`unknown unlock condition ${JSON.stringify(cond)}`);
    }
    if ("tag" in cond) return this.tag_counts.get(tagKey(cond.tag, cond.while ?? null)) >= cond.count;
    if ("item" in cond) return this.items.get(cond.item) > 0;
    if ("flag" in cond) return this.flags.has(cond.flag);
    return this.level(cond.skill) >= cond.level;
  }

  checkUnlocks() {
    const fresh = [];
    for (const d of this.book) {
      if (d.kind === "evolution" || this.has(d.id) || !d.unlock.length) continue;
      if (d.unlock.every((c) => this.conditionMet(c))) {
        this.skills.set(d.id, new SkillState(d.id, { level: this.startingLevel(d) }));
        fresh.push(d.id);
      }
    }
    return fresh;
  }

  startingLevel(d) {
    if (d.kind !== "child") return 1;
    const lowest = Math.min(...Object.keys(d.parents).map((p) => this.level(p)));
    return Math.max(1, Math.floor(this.prog.cfg.child_start_fraction * lowest));
  }

  giveItem(item, count = 1) {
    this.items.add(item, count);
    return this.checkUnlocks();
  }

  /** Catalysts, teachers, discoveries, bond ranks, near-death moments. */
  grantFlag(flag) {
    this.flags.add(flag);
    return this.checkUnlocks();
  }

  // --- XP
  xpNeeded(skillId) {
    const d = this.definition(skillId);
    return this.prog.xpToNext(this.level(skillId), d.tier, d.kind === "subskill");
  }

  gainXp(skillId, xp, result = null) {
    result = result || new UseResult();
    const state = this.skills.get(skillId);
    result.xp[skillId] = (result.xp[skillId] ?? 0.0) + xp;
    const old = state.level;
    state.xp += xp;
    while (state.level < this.prog.max_level && state.xp >= this.xpNeeded(skillId)) {
      state.xp -= this.xpNeeded(skillId);
      state.level += 1;
    }
    if (state.level >= this.prog.max_level) { state.level = this.prog.max_level; state.xp = 0.0; }
    if (state.level !== old) {
      result.level_ups.push([skillId, old, state.level]);
      const d = this.definition(skillId);
      for (const m of d.evolves_at) {
        const options = d.evolutions[String(m)] || [];
        if (old < m && m <= state.level && options.length && !state.milestones_done.has(m)) {
          result.evolutions.push([skillId, m, options]);
        }
      }
    }
    return result;
  }

  /** One tagged action: counts toward unlocks, then trains listening skills. */
  record(tags, difficulty, raw, success, automatic = false, states = []) {
    tags = new Set(tags);
    states = new Set(states);
    for (const tag of tags) {
      this.tag_counts.add(tagKey(tag, null));
      for (const s of states) this.tag_counts.add(tagKey(tag, s));
    }
    const result = new UseResult({ unlocked: this.checkUnlocks() });
    const xpFor = (id) => this.prog.xpPerUse(difficulty, raw, this.definition(id).activity, success, automatic);
    const trained = [...this.skills.keys()].filter((s) => this.definition(s).listens_for.some((t) => tags.has(t)));
    for (const s of trained) this.gainXp(s, xpFor(s), result);
    // Using a sub-skill trains its parent; using a child shares XP with parents.
    for (const s of trained) {
      const d = this.definition(s);
      if (d.kind === "subskill" && !(d.parent in result.xp) && this.has(d.parent)) {
        this.gainXp(d.parent, xpFor(d.parent), result);
      }
      if (d.kind === "child") {
        const share = d.parent_xp_share !== null ? d.parent_xp_share : this.prog.cfg.parent_xp_share;
        for (const p of Object.keys(d.parents)) {
          if (!trained.includes(p) && this.has(p)) this.gainXp(p, share * result.xp[s], result);
        }
      }
    }
    result.unlocked.push(...this.checkUnlocks());  // mastery-based unlocks
    return result;
  }

  /** Resolve a check with this character's skill, then record the tags. */
  attempt(skillId, difficulty, { tags = null, modifiers = null, states = [], rng = null } = {}) {
    const d = this.definition(skillId);
    const outcome = this.resolver.resolve(this.check(skillId, difficulty, modifiers), rng);
    const use = this.record(tags && tags.length ? tags : d.listens_for.length ? d.listens_for : [skillId],
      difficulty, outcome.assessment.raw_chance, outcome.success, outcome.automatic, states);
    return [outcome, use];
  }

  // --- evolution
  pendingEvolutions() {
    const out = [];
    for (const state of this.skills.values()) {
      const d = this.definition(state.id);
      for (const m of d.evolves_at) {
        const options = d.evolutions[String(m)] || [];
        if (options.length && state.level >= m && !state.milestones_done.has(m)) out.push([state.id, m, options]);
      }
    }
    return out;
  }

  /** Pick an evolution path, or pass null to keep the current form. */
  evolve(skillId, milestone, choice) {
    const state = this.skills.get(skillId);
    const options = this.definition(skillId).evolutions[String(milestone)] || [];
    if (!this.pendingEvolutions().some(([s, m]) => s === skillId && m === milestone)) {
      throw new Error(`no evolution pending for ${skillId} at ${milestone}`);
    }
    if (choice !== null) {
      if (!options.includes(choice)) throw new Error(`${choice} is not an option for ${skillId}`);
      state.form = choice;
    }
    state.milestones_done.add(milestone);
  }
}

// --- saving and loading
export function characterToDict(ch) {
  return {
    name: ch.name,
    protagonist: ch.protagonist,
    companion_id: ch.companion_id,
    tactic: ch.tactic,
    skills: Object.fromEntries([...ch.skills.values()].map((s) => [s.id, {
      level: s.level, xp: s.xp, form: s.form, milestones_done: [...s.milestones_done].sort((a, b) => a - b),
    }])),
    items: Object.fromEntries(ch.items),
    flags: [...ch.flags].sort(),
    tag_counts: [...ch.tag_counts].map(([k, n]) => [...JSON.parse(k), n]),
    equipment: Object.fromEntries(Object.entries(ch.equipment).map(([slot, it]) => [slot, it && typeof it === "object" ? it.id : it])),
    hp: ch.hp, mana: ch.mana, down: ch.down,
    conditions: { ...ch.conditions }, deaths: ch.deaths,
  };
}

export function characterFromDict(d, book = null) {
  const ch = new Character(d.name, { book });
  ch.protagonist = d.protagonist ?? false;
  ch.companion_id = d.companion_id ?? null;
  ch.tactic = d.tactic ?? "manual";
  for (const [id, s] of Object.entries(d.skills)) {
    ch.skills.set(id, new SkillState(id, { level: s.level, xp: s.xp, form: s.form, milestones_done: new Set(s.milestones_done) }));
  }
  ch.items = new Counter(d.items);
  ch.flags = new Set(d.flags);
  ch.tag_counts = new Counter(new Map(d.tag_counts.map(([tag, state, n]) => [tagKey(tag, state), n])));
  ch.equipment = { ...d.equipment };
  ch.hp = d.hp; ch.mana = d.mana; ch.down = d.down;
  ch.conditions = { ...d.conditions };
  ch.deaths = d.deaths;
  return ch;
}
