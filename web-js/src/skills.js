// Layer 1: skill definitions (data/skills.json) and progression math.

import { data, defaultConfig } from "./data.js";
import { sum } from "./py.js";

export const ATTRIBUTES = ["STR", "DEX", "END", "INT", "WIS", "CHA"];
export const KINDS = ["core", "child", "subskill", "style", "system", "evolution"];
const FEEDS_ATTRIBUTES = ["core", "child"];

const DEFAULTS = {
  tier: "mundane", activity: "frequent", attributes: {}, listens_for: [], unlock: [],
  parent: null, parents: {}, self_weight: 1.0, parent_xp_share: null, evolves_at: [],
  evolutions: {}, evolves_from: null, given: [],
};

export class SkillDef {
  constructor(fields) {
    Object.assign(this, DEFAULTS, fields);
    Object.freeze(this);
  }

  get feeds_attributes() { return FEEDS_ATTRIBUTES.includes(this.kind); }

  static fromDict(d) {
    d = { ...d };
    const given = Object.keys(d).map((k) => (k === "attribute" ? "attributes" : k));
    let attrs = d.attributes || d.attribute || {};
    delete d.attributes; delete d.attribute;
    if (typeof attrs === "string") attrs = [attrs];
    if (Array.isArray(attrs)) attrs = Object.fromEntries(attrs.map((a) => [a, 1 / attrs.length]));
    let unlock = d.unlock || [];
    delete d.unlock;
    if (!Array.isArray(unlock)) unlock = [unlock];
    delete d.starts_at;
    return new SkillDef({
      ...d,
      attributes: { ...attrs },
      unlock,
      listens_for: [...(d.listens_for || [])],
      evolves_at: [...(d.evolves_at || [])],
      evolutions: Object.fromEntries(Object.entries(d.evolutions || {}).map(([k, v]) => [k, [...v]])),
      given,
    });
  }
}

export class SkillBook {
  constructor(defs) {
    this.defs = new Map(defs.map((d) => [d.id, d]));
    if (this.defs.size !== defs.length) throw new Error("duplicate skill id");
    defs.forEach((d) => this.validate(d));
  }

  validate(d) {
    if (!KINDS.includes(d.kind)) throw new Error(`${d.id}: unknown kind '${d.kind}'`);
    const keys = Object.keys(d.attributes);
    if (keys.length) {
      if (keys.some((a) => !ATTRIBUTES.includes(a))) throw new Error(`${d.id}: unknown attribute`);
      const total = sum(Object.values(d.attributes));
      if (Math.abs(total - 1) > 1e-3) throw new Error(`${d.id}: attribute split must total 100%`);
    }
    if (d.feeds_attributes && !keys.length) throw new Error(`${d.id}: ${d.kind} skills need attributes`);
    const refs = [d.parent, d.evolves_from, ...Object.keys(d.parents),
      ...Object.values(d.evolutions).flat()];
    for (const ref of refs) {
      if (ref !== null && ref !== undefined && !this.defs.has(ref)) {
        throw new Error(`${d.id}: unknown skill reference '${ref}'`);
      }
    }
  }

  get(id) {
    const d = this.defs.get(id);
    if (!d) throw new Error(`unknown skill '${id}'`);
    return d;
  }

  has(id) { return this.defs.has(id); }

  [Symbol.iterator]() { return this.defs.values(); }

  /** An evolved form inherits everything it does not override. */
  form(baseId, formId) {
    const base = this.get(baseId);
    if (!formId || formId === baseId) return base;
    const evo = this.get(formId);
    const keep = ["kind", "evolves_from", "given", "unlock"];
    const overrides = {};
    for (const k of evo.given) if (!keep.includes(k)) overrides[k] = evo[k];
    return new SkillDef({ ...base, ...overrides });
  }

  static load(list = null) {
    return new SkillBook((list || data("skills")).map((d) => SkillDef.fromDict(d)));
  }
}

let book = null;
export function defaultSkillbook() {
  return book || (book = SkillBook.load());
}

/** XP curve and XP-per-use rules, read from [skills] and [attributes]. */
export class Progression {
  constructor(cfg, attrCfg) { this.cfg = cfg; this.attr_cfg = attrCfg; }

  static fromConfig(config = null) {
    config = config || defaultConfig();
    return new Progression(config.skills, config.attributes);
  }

  get max_level() { return this.cfg.max_level; }

  /** 10 x level^2, slowed by rarity; sub-skills on a tenth of the curve. */
  xpToNext(level, tier = "mundane", subskill = false) {
    const need = this.cfg.curve_coefficient * level * level * this.cfg.rarity[tier].xp;
    return subskill ? need * this.cfg.subskill_curve_factor : need;
  }

  totalXp(level, tier = "mundane", subskill = false) {
    const parts = [];
    for (let n = 1; n < level; n++) parts.push(this.xpToNext(n, tier, subskill));
    return sum(parts);
  }

  challenge(raw) {
    const c = this.cfg.challenge;
    raw = Math.max(0.0, Math.min(100.0, raw));
    if (raw <= 50) return c.at_raw_0 + ((c.at_raw_50 - c.at_raw_0) * raw) / 50;
    return c.at_raw_50 + ((c.at_raw_100 - c.at_raw_50) * (raw - 50)) / 50;
  }

  xpPerUse(difficulty, raw, activity = "frequent", success = true, automatic = false) {
    const challenge = this.challenge(automatic ? 100.0 : raw);
    let xp = this.cfg.xp_coefficient * Math.max(0.0, difficulty) * challenge;
    xp *= this.cfg.activity[activity];
    return success ? xp : xp * this.cfg.failure_xp_factor;
  }

  effectMultiplier(tier) { return this.cfg.rarity[tier].effect; }

  /** Sort high to low; each counts for a declining share. */
  falloff(contributions) {
    const shares = this.attr_cfg.falloff;
    const tail = this.attr_cfg.tail;
    const ordered = [...contributions].sort((a, b) => b - a);
    return sum(ordered.map((v, i) => v * (i < shares.length ? shares[i] : tail)));
  }
}
