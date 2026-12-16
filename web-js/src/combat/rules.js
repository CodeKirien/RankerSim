// Combat formulas from the design doc, as pure functions of the [combat] config.

import { defaultConfig } from "../data.js";

const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

export class CombatRules {
  constructor(cfg) { this.cfg = cfg; }

  static fromConfig(config = null) { return new CombatRules((config || defaultConfig()).combat); }

  // --- pools
  /** HP = 100 + 140 * sqrt(END), already in display units. */
  maxHp(end, enemy = false) {
    const hp = this.cfg.hp_base + this.cfg.hp_per_sqrt_end * Math.sqrt(Math.max(0.0, end));
    return this.cap(hp, enemy ? "enemy_max_hp" : "player_max_hp");
  }

  maxStamina(end, strength) {
    const c = this.cfg;
    return this.cap(c.stamina_base + c.stamina_per_sqrt * Math.sqrt(Math.max(0, end + strength)), "max_stamina");
  }

  maxMana(intelligence, wisdom) {
    const c = this.cfg;
    return this.cap(c.mana_base + c.mana_per_sqrt * Math.sqrt(Math.max(0, intelligence + wisdom)), "max_mana");
  }

  cap(value, key) {
    const caps = this.cfg.caps;
    return caps.enabled ? Math.min(value, caps[key]) : value;
  }

  loneWolfMultiplier(emptySlots, level) {
    const c = this.cfg.lone_wolf;
    const factor = c.level_floor + ((1 - c.level_floor) * Math.min(100.0, Math.max(0.0, level))) / 100;
    return 1 + c.per_empty_slot * emptySlots * factor;
  }

  loneWolfPart(multiplier, stat) { return 1 + this.cfg.lone_wolf.share[stat] * (multiplier - 1); }

  // --- notches, weight, cost
  notchPower(n) { return this.cfg.notches.power[n - 1]; }
  notchStagger(n) { return this.cfg.notches.stagger[n - 1]; }
  notchesAbove(power, stagger) { return Math.max(0, power + stagger - this.cfg.notches.budget); }

  actionWeight(weightClass, power, stagger) {
    const w = this.cfg.weights;
    return w[weightClass] + w.per_notch_above_budget * this.notchesAbove(power, stagger);
  }

  /** Timer increase after acting. Lone Wolf divides it by its multiplier. */
  delay(weight, speed, multiplier = 1.0) {
    const c = this.cfg;
    const divisor = Math.max(c.min_speed_divisor, speed + c.speed_offset);
    return (weight * c.delay_scale) / divisor / multiplier;
  }

  cost(prefix, power, stagger, proficiency) {
    const c = this.cfg.costs;
    const diff = power + stagger - this.cfg.notches.budget;
    let cost;
    if (diff >= 0) cost = c[`${prefix}_base`] + c[`${prefix}_per_notch_above`] * diff;
    else cost = Math.max(c[`${prefix}_min`], c[`${prefix}_base`] + c[`${prefix}_per_notch_below`] * diff);
    const discount = (c.max_proficiency_discount * clamp(proficiency, 0, 100)) / 100;
    return cost * (1 - discount);
  }

  techniqueCost(power, stagger, proficiency = 0) { return this.cost("technique", power, stagger, proficiency); }
  spellCost(power, stagger, proficiency = 0) { return this.cost("spell", power, stagger, proficiency); }

  // --- speed
  weaponBurden(weaponWeight, bStr) { return Math.max(0.0, weaponWeight - bStr / 2); }
  armorBurden(armorWeight, armorSkill) { return armorWeight * (1 - clamp(armorSkill, 0, 100) / 100); }
  speed(bDex, weaponBurden, armorBurden) { return bDex - weaponBurden - armorBurden; }

  // --- hit, damage, defense
  hitRaw(hit, avoid) { return clamp(hit - avoid, 0.0, 100.0); }
  effectiveArmor(rating, armorSkill) { return rating * (0.5 + clamp(armorSkill, 0, 100) / 200); }
  defense(effArmor, toughness) { return effArmor + toughness / this.cfg.toughness_defense_divisor; }
  resistance(bWis, skill) { return bWis / 2 + skill / this.cfg.resistance_skill_divisor; }
  physicalRaw(might, skill, bStr, power) { return (might + skill / 2 + bStr / 2) * this.notchPower(power); }
  spellRaw(base, school, bInt, power) { return (base + school / 2 + bInt / 2) * this.notchPower(power); }

  elementMultiplier(element, weak = [], resist = [], immune = []) {
    const e = this.cfg.elements;
    if (element === null || element === undefined) return 1.0;
    if (immune.includes(element)) return e.immune;
    if (weak.includes(element)) return e.weak;
    if (resist.includes(element)) return e.resist;
    return 1.0;
  }

  /** x10 display scale, capped per hit. */
  display(internal) { return this.cap(Math.max(0.0, internal) * this.cfg.display_scale, "damage"); }

  critChance(weaponCrit, precision = 0, critAvoid = 0, bonus = 0) {
    return clamp(weaponCrit + precision * this.cfg.crit_per_precision_level + bonus - critAvoid, 0.0, 100.0);
  }

  static byLevel(lo, hi, level) { return lo + ((hi - lo) * clamp(level, 0, 100)) / 100; }

  // --- off hand, shields, ranged, thrown
  offhandHitPenalty(dw) { const d = this.cfg.dual_wielding; return CombatRules.byLevel(d.hit_penalty_at_0, d.hit_penalty_at_100, dw); }
  offhandDamage(dw) { const d = this.cfg.dual_wielding; return CombatRules.byLevel(d.damage_at_0, d.damage_at_100, dw); }
  blockChance(shieldBlock, shields) { const s = this.cfg.shields; return Math.min(s.max_block, shieldBlock + shields / s.block_per_level_divisor); }
  blockReduction(shields) { const s = this.cfg.shields; return CombatRules.byLevel(s.reduction_at_0, s.reduction_at_100, shields); }
  firstStrike(m) { const r = this.cfg.ranged; return CombatRules.byLevel(r.first_strike_at_0, r.first_strike_at_100, m); }
  thrownDamage(throwing) { return 1 + throwing / this.cfg.throwing.damage_divisor; }
  recoverChance(throwing) { const t = this.cfg.throwing; return Math.min(t.recover_max, t.recover_base + throwing / t.recover_divisor); }
  parryChance(oneHanded) { const p = this.cfg.parry; return Math.min(p.max, oneHanded / p.per_level_divisor); }

  // --- stagger
  staggerBar(rank, own = null) { return own !== null && own !== undefined ? own : this.cfg.stagger[rank]; }

  staggerAmount(notch, skill, weakness = false, pressured = false, crit = false) {
    const s = this.cfg.stagger;
    let amount = this.notchStagger(notch) * (1 + skill / s.skill_divisor);
    if (weakness) amount *= s.weakness;
    if (pressured) amount *= s.pressured;
    if (crit) amount *= s.crit;
    return amount;
  }

  basicNotches(weaponType, twoHanded = false) {
    let [power, stagger] = this.cfg.basic_attacks[weaponType];
    if (twoHanded) stagger = Math.min(5, stagger + this.cfg.two_handed_stagger_bonus);
    return [power, stagger];
  }

  status(id) { return this.cfg.status[id]; }
}
