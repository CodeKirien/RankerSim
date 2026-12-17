// Layer 1: the resolution core. Every uncertain action resolves here: power
// against difficulty, converted to a true chance with two-roll averaging, graded
// by margin, then checked for a critical success or failure. Forecasts use the
// same assess(), so the odds shown are always the odds rolled.

import { defaultConfig } from "./data.js";
import { Random } from "./rng.js";
import { sum } from "./py.js";

export const Quality = Object.freeze({
  CRUDE: "Crude", STANDARD: "Standard", FINE: "Fine", MASTERWORK: "Masterwork",
});

/** One uncertain action, described by numbers only. */
export function Check(power, difficulty, skill_level = 0.0, proficiency = null) {
  return { power, difficulty, skill_level, proficiency };
}

const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

/** % chance that the average of two d100 rolls lands under `raw` (0-100). */
export function trueChance(raw) {
  const r = clamp(raw, 0.0, 100.0);
  if (r <= 50.0) return (2.0 * r * r) / 100.0;
  return 100.0 - (2.0 * (100.0 - r) ** 2) / 100.0;
}

export class Assessment {
  constructor(o) { Object.assign(this, o); Object.freeze(this); }
  /** 100% actions skip the forecast and simply succeed. */
  get automatic() { return this.true_chance >= 100.0; }
  /** Overall % chance of a botch = chance to fail x critical failure rate. */
  get botch_chance() { return ((100.0 - this.true_chance) * this.crit_failure_rate) / 100.0; }
}

export class Outcome {
  constructor(assessment, success, critical, botch, rolls) {
    Object.assign(this, { assessment, success, critical, botch, rolls });
  }
  get automatic() { return this.assessment.automatic; }
  get quality() { return this.success ? this.assessment.quality : null; }
  get margin() { return this.assessment.margin; }
}

export class Resolver {
  constructor(cfg) { this.cfg = cfg; }

  static fromConfig(config = null) {
    return new Resolver((config || defaultConfig()).resolution);
  }

  /** b(X) = 2 * sqrt(X). */
  attributeBonus(attribute) {
    return this.cfg.attribute_bonus_coefficient * Math.sqrt(Math.max(0.0, attribute));
  }

  power(skillLevel, attribute, modifiers = null) {
    const mods = sum(Object.values(modifiers || {}));
    return skillLevel + this.attributeBonus(attribute) + mods;
  }

  /** Sub-skill proficiency lowers difficulty: halved at proficiency 100. */
  effectiveDifficulty(difficulty, proficiency) {
    if (proficiency === null || proficiency === undefined) return difficulty;
    const p = clamp(proficiency, 0.0, 100.0);
    return difficulty * (1.0 - p / this.cfg.subskill_proficiency_divisor);
  }

  rawChance(power, difficulty) {
    const c = this.cfg;
    return clamp(c.raw_base + power - difficulty, c.raw_min, c.raw_max);
  }

  quality(margin) {
    const q = this.cfg.quality;
    if (margin >= q.masterwork) return Quality.MASTERWORK;
    if (margin >= q.fine) return Quality.FINE;
    if (margin >= q.standard) return Quality.STANDARD;
    return Quality.CRUDE;
  }

  critSuccessRate(skillLevel) {
    const c = this.cfg.crit_success;
    const rate = c.base + (c.per_step * Math.max(0.0, skillLevel)) / c.per_levels;
    return Math.min(c.max, rate);
  }

  critFailureRate(level) {
    const c = this.cfg.crit_failure;
    return Math.max(c.min, c.base - c.per_level * Math.max(0.0, level));
  }

  assess(check) {
    const eff = this.effectiveDifficulty(check.difficulty, check.proficiency);
    const raw = this.rawChance(check.power, eff);
    const margin = check.power - eff;
    // No sub-skill: both critical rates use the skill itself.
    const botchLevel = check.proficiency === null || check.proficiency === undefined
      ? check.skill_level : check.proficiency;
    return new Assessment({
      power: check.power,
      effective_difficulty: eff,
      raw_chance: raw,
      true_chance: trueChance(raw),
      margin,
      quality: this.quality(margin),
      crit_success_rate: this.critSuccessRate(check.skill_level),
      crit_failure_rate: this.critFailureRate(botchLevel),
    });
  }

  resolve(check, rng = null) {
    rng = rng || new Random();
    const a = this.assess(check);
    if (a.automatic) {
      const crit = this.cfg.auto_success_can_crit && rng.random() * 100 < a.crit_success_rate;
      return new Outcome(a, true, crit, false, null);
    }
    const rolls = [rng.random() * 100.0, rng.random() * 100.0];
    const success = (rolls[0] + rolls[1]) / 2.0 < a.raw_chance;
    if (success) {
      const crit = rng.random() * 100 < a.crit_success_rate;
      return new Outcome(a, true, crit, false, rolls);
    }
    const botch = rng.random() * 100 < a.crit_failure_rate;
    return new Outcome(a, false, false, botch, rolls);
  }
}
