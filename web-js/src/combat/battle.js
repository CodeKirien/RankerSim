// The battle engine: an FFX-style turn queue with honest forecasts.
//
//   const b = new Battle(party, ["goblin", "goblin"], { inventory, rng });
//   let actor;
//   while ((actor = b.advance()) !== null) b.act(<one of b.options(actor)>);
//   b.outcome  ->  "victory" | "defeat" | "fled"
//
// Every number in a forecast comes from the same profile() used to resolve
// the action, so the odds shown are the odds rolled.

import { RangeOffsets } from "../forecast.js";
import { Check, Resolver, trueChance } from "../resolution.js";
import { Progression } from "../skills.js";
import { Random } from "../rng.js";
import { Counter, round, title } from "../py.js";
import { EnemyDef, enemies, enemyCharacter, items, moves, resolveItem } from "./data.js";
import { CombatRules } from "./rules.js";

export const PARTY = "party", ENEMY = "enemy";

/** Compare tuples the way Python does. */
export function cmpTuple(a, b) {
  for (let i = 0; i < Math.min(a.length, b.length); i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return a.length - b.length;
}
/** Python's min(xs, key=...) (first smallest wins). */
export function minBy(xs, key) {
  let best = null, bk = null;
  for (const x of xs) {
    const k = key(x);
    const kk = Array.isArray(k) ? k : [k];
    if (best === null || cmpTuple(kk, bk) < 0) { best = x; bk = kk; }
  }
  if (best === null && !xs.length) throw new Error("min() of an empty sequence");
  return best;
}
/** Python's max(xs, key=...) (first largest wins). */
export function maxBy(xs, key) {
  let best = null, bk = null, first = true;
  for (const x of xs) {
    const k = key(x);
    const kk = Array.isArray(k) ? k : [k];
    if (first || cmpTuple(kk, bk) > 0) { best = x; bk = kk; first = false; }
  }
  if (first) throw new Error("max() of an empty sequence");
  return best;
}

/** Key for a bestiary entry / scan depth: an enemy type and boss phase. */
export const scanKey = (id, phase) => JSON.stringify([id, phase]);

export class Combatant {
  constructor(ch, side, f) {
    Object.assign(this, {
      ch, side, max_hp: 0, hp: 0, max_stamina: 0, stamina: 0, max_mana: 0, mana: 0, enemy: null,
      down: false, fled: false, timer: 0.0, statuses: {}, taunted_by: null,
      stagger: 0.0, stagger_max: 0.0, staggered: false, pressured: false, phase: 0, planned: null,
      offsets: null, label: "", lone_wolf: 1.0, hits_taken: 0, first_stagger_hit: null,
    }, f);
  }
  get name() { return this.label || this.ch.name; }
  get active() { return !this.down && !this.fled; }
  get weapon() { return resolveItem(this.ch.equipment.weapon ?? null); }
  get armor() { return resolveItem(this.ch.equipment.armor ?? null); }
  get offhand() { return resolveItem(this.ch.equipment.offhand ?? null); }
  get shield() { const o = this.offhand; return o && o.slot === "shield" ? o : null; }
  /** The off-hand weapon when dual wielding. */
  get second_weapon() { const o = this.offhand; return o && o.slot === "weapon" ? o : null; }
  level(skill) { return skill ? this.ch.level(skill) : 0; }
  get hp_fraction() { return this.max_hp ? this.hp / this.max_hp : 0.0; }
}

/** Lone Wolf multiplier for the protagonist (combat results only, never attributes). */
export function loneWolfFor(ch, partySize, rules) {
  if (!(ch.protagonist && ch.has("lone_wolf"))) return 1.0;
  const empty = Math.max(0, rules.cfg.lone_wolf.party_size - partySize);
  return rules.loneWolfMultiplier(empty, ch.level("lone_wolf"));
}

/** [max HP, max Mana] for a party member, Lone Wolf included. */
export function partyPools(ch, partySize, rules = null) {
  const r = rules || CombatRules.fromConfig();
  const a = ch.attributes();
  const wolf = loneWolfFor(ch, partySize, r);
  const maxHp = r.cap(r.maxHp(a.END) * r.loneWolfPart(wolf, "hp"), "player_max_hp");
  const maxMana = r.cap(r.maxMana(a.INT, a.WIS) * r.loneWolfPart(wolf, "mana"), "max_mana");
  return [maxHp, maxMana];
}

export class Action {
  constructor(kind, target = null, move = null, item = null) {
    Object.assign(this, { kind, target, move, item });
    Object.freeze(this);
  }
  equals(o) {
    return o.kind === this.kind && o.target === this.target && o.move === this.move && o.item === this.item;
  }
  label() {
    let what = { attack: "Attack", scan: "Scan", flee: "Flee", taunt: "Taunt", intimidate: "Intimidate",
      bash: "Shield Bash" }[this.kind];
    if (this.kind === "move") what = moves()[this.move].name;
    if (this.kind === "item") what = items()[this.item].name;
    if (this.kind === "throw") what = `Throw ${items()[this.item].name}`;
    return this.target ? `${what} → ${this.target.name}` : what;
  }
}

const PROFILE_DEFAULTS = {
  power: 3, stagger: 3, weight: 1.0, cost_stamina: 0.0, cost_mana: 0.0, hit: 0.0, avoid: 0.0,
  hit_raw: 100.0, hit_chance: 100.0, crit: 0.0, damage: 0.0, pre_defense: 0.0, element: null,
  element_mult: 1.0, stagger_amount: 0.0, status: null, status_chance: 0.0, melee: false, skill: null,
  tags: [], heal: 0.0, check: null, block_chance: 0.0, cures: [], follow: null,
};
/** Everything an attack, heal or utility action will do, before rolling. */
export function Profile(name, kind, f = {}) {
  return Object.freeze({ ...PROFILE_DEFAULTS, name, kind, ...f });
}
const replace = (p, f) => Object.freeze({ ...p, ...f });

const inv = {
  get: (m, k) => (m instanceof Map ? m.get(k) ?? 0 : m[k] ?? 0),
  set: (m, k, v) => (m instanceof Map ? m.set(k, v) : (m[k] = v)),
  entries: (m) => (m instanceof Map ? [...m.entries()] : Object.entries(m)),
};

export class Battle {
  constructor(party, foes, { inventory = null, rng = null, bestiary = null, rules = null, ambush = null,
    config = null, scan_depth = null } = {}) {
    this.rng = rng || new Random();
    this.rules = rules || CombatRules.fromConfig(config);
    this.resolver = Resolver.fromConfig(config);
    this.prog = Progression.fromConfig(config);
    this.inventory = inventory !== null ? inventory : new Counter();
    this.bestiary = bestiary !== null ? bestiary : new Set();
    this.scan_depth = scan_depth !== null ? scan_depth : new Map();
    this.log = [];
    this.outcome = null;
    this.current = null;
    this.insight = null;
    this.party_chars = [...party];
    this.thrown = [];
    this.recovered = new Counter();
    this.party = [];
    this.party = party.map((ch) => this.make(ch, PARTY));
    const defs = foes.map((f) => (typeof f === "string" ? enemies()[f] : f));
    this.enemies = defs.map((d) => this.make(enemyCharacter(d), ENEMY, d));
    this.labelEnemies();
    for (const c of this.combatants) {
      c.timer = this.delayFor(c, 1.0);
      if (c.weapon && c.weapon.ranged) c.timer *= 1 - this.rules.firstStrike(c.level("marksmanship"));
    }
    this.boss = this.enemies.some((e) => e.enemy.boss);
    this.doAmbush(ambush);
    for (const e of this.enemies) this.plan(e);
    this.checkOutcome();
  }

  // --- setup
  make(ch, side, enemy = null) {
    const a = ch.attributes();
    const r = this.rules;
    const partySize = this.party_chars.length;
    const wolf = side === PARTY ? loneWolfFor(ch, partySize, r) : 1.0;
    let maxHp, maxMana;
    if (side === PARTY) [maxHp, maxMana] = partyPools(ch, partySize, r);
    else {
      maxHp = r.cap(r.maxHp(a.END, true) * enemy.hp_mult, "enemy_max_hp");
      maxMana = r.maxMana(a.INT, a.WIS);
    }
    const c = new Combatant(ch, side, {
      max_hp: maxHp, hp: maxHp, max_stamina: r.maxStamina(a.END, a.STR), stamina: 0.0,
      max_mana: maxMana, mana: maxMana, enemy, offsets: new RangeOffsets(this.rng), lone_wolf: wolf,
    });
    c.stamina = c.max_stamina;
    if (side === PARTY) {  // HP and Mana carry over; no regeneration in dungeons
      c.hp = ch.hp === null ? maxHp : Math.min(ch.hp, maxHp);
      c.mana = ch.mana === null ? maxMana : Math.min(ch.mana, maxMana);
      c.down = ch.down || c.hp <= 0;
      c.statuses = { ...ch.conditions };
    } else {
      c.stagger_max = r.staggerBar(enemy.rank, enemy.stagger_bar);
    }
    return c;
  }

  labelEnemies() {
    const counts = {};
    for (const e of this.enemies) counts[e.ch.name] = (counts[e.ch.name] || 0) + 1;
    const seen = {};
    for (const e of this.enemies) {
      if (counts[e.ch.name] > 1) {
        seen[e.ch.name] = (seen[e.ch.name] || 0) + 1;
        e.label = `${e.ch.name} ${String.fromCharCode(64 + seen[e.ch.name])}`;
      }
    }
  }

  /** Party's best Stealth vs enemies' best Perception; winners start at 0. */
  doAmbush(mode) {
    if (mode === "roll") {
      const sneak = maxBy(this.party, (c) => c.ch.power("stealth"));
      const watch = maxBy(this.enemies, (c) => c.ch.power("perception"));
      const out = this.resolver.resolve(sneak.ch.check("stealth", watch.ch.power("perception")), this.rng);
      sneak.ch.record(["stealth"], watch.ch.power("perception"), out.assessment.raw_chance, out.success);
      mode = out.success ? PARTY : out.botch ? ENEMY : null;
    }
    if (mode === PARTY || mode === ENEMY) {
      for (const c of mode === PARTY ? this.party : this.enemies) c.timer = 0.0;
      this.log.push("Ambush! " + (mode === PARTY ? "Your party strikes first." : "The enemy strikes first."));
    }
  }

  get combatants() { return [...this.party, ...this.enemies]; }

  // --- derived stats
  b(c, attr) { return this.resolver.attributeBonus(c.ch.attributes()[attr]); }

  speed(c) {
    const r = this.rules;
    const w = c.weapon, a = c.armor, o = c.offhand;
    const held = (w ? w.weight : 0) + (o ? o.weight : 0);
    const wb = r.weaponBurden(held, this.b(c, "STR"));
    const ab = a ? r.armorBurden(a.weight, c.level(a.skill)) : 0.0;
    const bonus = Object.keys(c.statuses).reduce((s, st) => s + (r.status(st).speed ?? 0), 0);
    return r.speed(this.b(c, "DEX"), wb, ab) + bonus;
  }

  wolf(c, what) { return this.rules.loneWolfPart(c.lone_wolf, what); }
  delayFor(c, weight) { return this.rules.delay(weight, this.speed(c), this.wolf(c, "turns")); }

  avoid(c) {
    if (c.staggered) return 0.0;
    return c.level("evasion") + this.b(c, "DEX");
  }

  defense(c) {
    const a = c.armor;
    const eff = a ? this.rules.effectiveArmor(a.rating, c.level(a.skill)) : 0.0;
    return this.rules.defense(eff, c.level("toughness"));
  }

  resistance(c, element) {
    const skill = element ? `${element}_resistance` : null;
    const lvl = skill && c.ch.book.has(skill) ? c.level(skill) : 0;
    return this.rules.resistance(this.b(c, "WIS"), lvl);
  }

  hitMods(c) { return Object.keys(c.statuses).reduce((s, st) => s + (this.rules.status(st).hit ?? 0), 0); }

  weaponSkill(c, weapon = null) {
    const w = weapon || c.weapon;
    return w && w.skill ? w.skill : "brawling";
  }

  bestSchool(c) {
    const schools = [...c.ch.skills.keys()].filter((s) => s.endsWith("_magic"));
    return schools.length ? maxBy(schools, (s) => c.level(s)) : null;
  }

  scanned(e) { return this.bestiary.has(this.scanKeyOf(e)); }

  /** How deep this enemy's type has been scanned (0 = not at all). */
  scanLevel(e) {
    const key = this.scanKeyOf(e);
    return this.bestiary.has(key) ? this.scan_depth.get(key) ?? 1 : 0;
  }

  /** Whether a scan has opened this layer (stats, affinities, moves, drops). */
  reveals(e, layer) {
    const level = this.scanLevel(e);
    return level > 0 && level >= this.rules.cfg.scan_reveal[layer];
  }

  scanKeyOf(e) { return scanKey(e.enemy.id, e.enemy.boss ? e.phase : 0); }

  /** Rarity makes results bigger, never odds better. */
  rarity(c, skill) {
    if (!skill || !c.ch.book.has(skill)) return 1.0;
    return this.prog.effectMultiplier(c.ch.definition(skill).tier);
  }

  // --- turn queue
  orderKey(c) {
    return [c.timer, -this.speed(c), c.side === PARTY ? 0 : 1, this.combatants.indexOf(c)];
  }

  nextActor() {
    const live = this.combatants.filter((c) => c.active);
    return live.length ? minBy(live, (c) => this.orderKey(c)) : null;
  }

  /** The next n turns, assuming standard 1.0-weight actions. */
  queuePreview(n = 6) {
    const live = this.combatants.filter((c) => c.active);
    const timers = new Map(live.map((c) => [c, c.timer]));
    const order = [];
    for (let i = 0; i < (live.length ? n : 0); i++) {
      const c = minBy(live, (x) => [timers.get(x), ...this.orderKey(x).slice(1)]);
      order.push(c);
      timers.set(c, timers.get(c) + this.delayFor(c, 1.0));
    }
    return order;
  }

  // --- options
  foesOf(c) { return (c.side === PARTY ? this.enemies : this.party).filter((e) => e.active); }
  alliesOf(c) { return c.side === PARTY ? this.party : this.enemies; }

  moveCost(c, m) {
    const prof = c.level(m.subskill);
    if (m.uses_mana) return [0.0, this.rules.spellCost(m.power, m.stagger, prof)];
    return [this.rules.techniqueCost(m.power, m.stagger, prof), 0.0];
  }

  canUse(c, m, target = null) {
    if (m.subskill && !c.ch.has(m.subskill)) return false;
    if (m.kind === "technique") {
      if ("fear" in c.statuses) return false;
      if (m.style) {
        const w = c.weapon;
        if (!(w && w.style === m.style && c.ch.has(m.style))) return false;
      } else if (m.skill !== "grappling" && m.skill !== "brawling" && m.skill !== this.weaponSkill(c)) {
        return false;
      }
    }
    if (m.uses_mana && ("silence" in c.statuses || ("fear" in c.statuses && m.offensive))) return false;
    if (m.finisher.requires_staggered && target !== null && !target.staggered) return false;
    const [sp, mp] = this.moveCost(c, m);
    return c.stamina >= sp && c.mana >= mp;
  }

  options(c) {
    const foes = this.foesOf(c), allies = this.alliesOf(c);
    const out = foes.map((t) => new Action("attack", t));
    for (const m of Object.values(moves())) {
      if (m.kind === "technique" || m.kind === "spell") {
        for (const t of foes) if (this.canUse(c, m, t)) out.push(new Action("move", t, m.id));
      } else if (m.kind === "heal") {
        for (const t of allies) if (t.active && this.canUse(c, m)) out.push(new Action("move", t, m.id));
      } else if (m.kind === "revive") {
        for (const t of allies) if (t.down && this.canUse(c, m)) out.push(new Action("move", t, m.id));
      } else if (m.kind === "cure") {
        for (const t of allies) {
          if (t.active && m.cures.some((s) => s in t.statuses) && this.canUse(c, m)) out.push(new Action("move", t, m.id));
        }
      }
    }
    if (c.shield !== null && !("fear" in c.statuses)) for (const t of foes) out.push(new Action("bash", t));
    if (c.side === PARTY) {
      if (c.ch.has("scan") && c.mana >= this.rules.cfg.scan_mana) for (const t of foes) out.push(new Action("scan", t));
      for (const [itemId, n] of inv.entries(this.inventory)) {
        if (n <= 0) continue;
        if (items()[itemId].slot === "thrown") {
          for (const t of foes) out.push(new Action("throw", t, null, itemId));
        } else {
          for (const t of allies) if (this.itemUseful(items()[itemId], t)) out.push(new Action("item", t, null, itemId));
        }
      }
      if (c.ch.has("taunt")) for (const t of foes) out.push(new Action("taunt", t));
      if (c.ch.has("intimidation")) for (const t of foes) if (this.routable(t)) out.push(new Action("intimidate", t));
      if (!this.boss) out.push(new Action("flee"));
    }
    return out;
  }

  itemUseful(it, t) {
    if (it.revive) return t.down;
    if (t.down) return false;
    if (it.cure.length) return it.cure.some((s) => s in t.statuses);
    return Boolean(it.heal || it.mana);
  }

  routable(t) {
    return t.side === ENEMY && !t.enemy.boss && t.hp_fraction < this.rules.cfg.intimidate_hp_below;
  }

  // --- profiles (shared by forecast and resolution)
  profile(c, action) {
    const r = this.rules, t = action.target;
    if (action.kind === "attack" || action.kind === "move") {
      const m = action.kind === "move" ? moves()[action.move] : null;
      const w = c.weapon;
      if (m === null && w !== null && w.implement) return this.spellProfile(c, t, null);
      if (m === null || m.kind === "technique") {
        let p = this.physicalProfile(c, t, m);
        if (p.melee && c.second_weapon !== null) p = replace(p, { follow: this.offhandProfile(c, t) });
        return p;
      }
      if (m.kind === "spell") return this.spellProfile(c, t, m);
      if (m.kind === "cure") {
        return Profile(m.name, "cure", {
          power: m.power, stagger: m.stagger, weight: r.actionWeight("normal", m.power, m.stagger),
          cost_mana: this.moveCost(c, m)[1], skill: m.school, cures: m.cures, tags: [m.school, m.subskill],
        });
      }
      return this.healProfile(c, t, m);
    }
    if (action.kind === "bash") return this.physicalProfile(c, t, null, c.shield, "shield_bash");
    if (action.kind === "throw") return this.thrownProfile(c, t, items()[action.item]);
    if (action.kind === "item") return Profile(items()[action.item].name, "item", { weight: r.cfg.weights.item });
    if (action.kind === "scan") {
      const chk = c.ch.check("scan", t.enemy.concealment);
      return Profile("Scan", "scan", { cost_mana: r.cfg.scan_mana, check: chk, hit_chance: 100.0, skill: "scan" });
    }
    if (action.kind === "flee") {
      const best = Math.max(...this.foesOf(c).map((e) => this.speed(e)));
      const chk = c.ch.check("running", best);
      return Profile("Flee", "check", { check: chk, skill: "running", hit_chance: this.resolver.assess(chk).true_chance });
    }
    const skill = action.kind === "taunt" ? "taunt" : "intimidation";
    const chk = c.ch.check(skill, t.ch.power("resolve"));
    return Profile(title(action.kind), "check", { check: chk, skill, hit_chance: this.resolver.assess(chk).true_chance });
  }

  /** Weapon attacks and techniques. `weapon` swaps in the off-hand weapon or the
   * shield; `basic` names the basic-attack notches to use. */
  physicalProfile(c, t, m, weapon = null, basic = null, offhand = false) {
    const r = this.rules;
    const w = weapon || c.weapon;
    const skill = m && (m.skill === "grappling" || m.skill === "brawling") ? m.skill : this.weaponSkill(c, w);
    let power, stag, wclass, name;
    if (m === null) {
      const two = Boolean(w && w.style === "two_handed");
      [power, stag] = r.basicNotches(basic || (w && w.skill ? w.skill : "brawling"), two);
      wclass = w ? w.weight_class : "normal";
      name = offhand ? "Off-hand" : basic === "shield_bash" ? "Shield Bash" : "Attack";
    } else {
      power = m.power; stag = m.stagger;
      wclass = m.weight !== "normal" ? m.weight : w ? w.weight_class : "normal";
      name = m.name;
    }
    const weight = r.actionWeight(wclass, power, stag);
    const sp = m ? this.moveCost(c, m)[0] : 0.0;
    const own = Boolean(w && w.skill === skill);
    const acc = own ? w.accuracy : r.cfg.unarmed_accuracy;
    const might = own ? w.might : 0.0;
    const ranged = Boolean(own && w.ranged);
    let hit = acc + c.level(skill) + this.b(c, "DEX") + this.hitMods(c);
    hit += m ? m.hit_bonus : 0.0;
    if (offhand) hit -= r.offhandHitPenalty(c.level("dual_wielding"));
    const avoid = this.avoid(t);
    const pre = r.physicalRaw(might, c.level(skill), this.b(c, "STR"), power);
    const crit = r.critChance(w ? w.crit : 0, c.level("precision"), 0, m ? m.crit_bonus : 0.0);
    const element = m ? m.element : null;
    let dmgInternal = Math.max(0.0, pre - this.defense(t));
    if (offhand) dmgInternal *= r.offhandDamage(c.level("dual_wielding"));
    const style = own ? w.style : null;
    const extra = offhand ? ["dual_wielding"] : ranged ? ["ranged"] : ["melee"];
    return this.finish(c, t, Profile(name, "physical", {
      power, stagger: stag, weight, cost_stamina: sp, hit, avoid, crit, pre_defense: pre, element,
      melee: !ranged, skill, status: m ? m.status : null,
      tags: [skill, style, m ? m.subskill : null, "attack", ...extra].filter((x) => x),
    }), dmgInternal, m);
  }

  /** The free off-hand attack that follows a melee weapon action. */
  offhandProfile(c, t) { return this.physicalProfile(c, t, null, c.second_weapon, null, true); }

  /** Throwing an item: the item's weapon skill aims it, Throwing adds damage. */
  thrownProfile(c, t, it) {
    const r = this.rules;
    const skill = it.skill || "throwing";
    const [power, stag] = skill in r.cfg.basic_attacks ? r.basicNotches(skill) : [2, 2];
    const weight = r.actionWeight(it.weight_class, power, stag);
    const hit = it.accuracy + c.level(skill) + this.b(c, "DEX") + this.hitMods(c);
    let pre = r.physicalRaw(it.might, c.level(skill), this.b(c, "STR"), power);
    pre *= r.thrownDamage(c.level("throwing"));
    const dmgInternal = Math.max(0.0, pre - this.defense(t));
    return this.finish(c, t, Profile(`Thrown ${it.name}`, "physical", {
      power, stagger: stag, weight, hit, avoid: this.avoid(t), crit: r.critChance(it.crit, c.level("precision")),
      pre_defense: pre, element: it.element, skill, tags: [skill, "throwing", "attack", "ranged"],
    }), dmgInternal, null);
  }

  spellProfile(c, t, m) {
    const r = this.rules, w = c.weapon;
    let school, power, stag, base, acc, name, element, cost;
    if (m === null) {  // an implement's free magic bolt
      school = this.bestSchool(c);
      [power, stag] = r.basicNotches("implement_bolt");
      base = r.cfg.bolt_base; acc = r.cfg.bolt_accuracy; name = "Bolt"; element = null; cost = 0.0;
    } else {
      school = m.school; power = m.power; stag = m.stagger;
      base = m.base; acc = m.accuracy; name = m.name; element = m.element;
      cost = this.moveCost(c, m)[1];
    }
    const weight = r.actionWeight(m && m.weight === "big" ? "big" : "normal", power, stag);
    const hit = acc + c.level(school) + this.b(c, "INT") + this.hitMods(c);
    const avoid = this.avoid(t);
    const pre = r.spellRaw(base, c.level(school), this.b(c, "INT"), power);
    const dmgInternal = Math.max(0.0, pre - this.resistance(t, element));
    const style = w && w.implement ? w.style : null;
    return this.finish(c, t, Profile(name, "spell", {
      power, stagger: stag, weight, cost_mana: cost, hit, avoid,
      crit: r.critChance(w ? w.crit : 0, c.level("precision")), pre_defense: pre, element, skill: school,
      status: m ? m.status : null,
      tags: [school, style, m ? m.subskill : null, "spell", element].filter((x) => x),
    }), dmgInternal, m);
  }

  /** Apply multipliers common to all attacks and fill in the chances. */
  finish(c, t, p, dmgInternal, m) {
    const r = this.rules;
    const e = t.enemy;
    const mult = e ? r.elementMultiplier(p.element, e.weak, e.resist, e.immune) : r.elementMultiplier(p.element);
    let dmg = dmgInternal * mult * this.rarity(c, p.skill) * this.wolf(c, "damage");
    if (t.staggered) {
      dmg *= r.cfg.staggered_damage;
      if (m && m.finisher.damage) dmg *= m.finisher.damage;
    }
    const raw = r.hitRaw(p.hit, p.avoid);
    const weak = mult > 1.0;
    const stag = t.side === ENEMY ? r.staggerAmount(p.stagger, c.level(p.skill), weak, t.pressured) : 0.0;
    let statusChance = 0.0;
    if (p.status) statusChance = this.resolver.assess(this.statusCheck(c, t, p)).true_chance;
    let block = 0.0;
    if (p.kind === "physical" && t.shield !== null) block = r.blockChance(t.shield.block, t.level("shields"));
    return replace(p, {
      hit_raw: raw, hit_chance: trueChance(raw), damage: r.display(dmg), element_mult: mult,
      stagger_amount: stag, status_chance: statusChance, block_chance: block,
    });
  }

  /** Power: the source skill. Difficulty: the resisting skill + its attribute bonus. */
  statusCheck(c, t, p) {
    const resist = this.rules.status(p.status).resisted_by;
    return Check(c.ch.power(p.skill), t.ch.power(resist), c.level(p.skill));
  }

  healProfile(c, t, m) {
    const r = this.rules;
    const cost = this.moveCost(c, m)[1];
    if (m.kind === "revive") {
      return Profile(m.name, "revive", {
        power: m.power, stagger: m.stagger, weight: r.actionWeight("normal", m.power, m.stagger),
        cost_mana: cost, skill: m.school, heal: m.revive * t.max_hp, tags: [m.school, m.subskill],
      });
    }
    let amount = r.spellRaw(m.base, c.level(m.school), this.b(c, "WIS"), m.power);
    amount *= this.rarity(c, m.school) * this.wolf(c, "damage") * r.cfg.display_scale;
    return Profile(m.name, "heal", {
      power: m.power, stagger: m.stagger, weight: r.actionWeight("normal", m.power, m.stagger),
      cost_mana: cost, skill: m.school, heal: amount, tags: [m.school, m.subskill],
    });
  }

  // --- flow
  /** Run turns until a party member must choose an action, or the battle ends. */
  advance() {
    while (this.outcome === null) {
      const actor = this.nextActor();
      const lost = this.startTurn(actor);
      if (this.outcome !== null) break;
      if (lost || !actor.active) { this.endTurn(actor, 1.0); continue; }
      if (actor.side === ENEMY) { this.enemyTurn(actor); continue; }
      this.current = actor;
      return actor;
    }
    this.current = null;
    return null;
  }

  act(action) {
    const actor = this.current;
    if (actor === null) throw new Error("no party member is waiting to act");
    if (!this.options(actor).some((o) => o.equals(action))) throw new Error(`${action.label()} is not available`);
    const weight = this.execute(actor, action);
    this.current = null;
    if (this.outcome === null) this.endTurn(actor, weight);
  }

  /** Start-of-turn effects. Returns true if the turn is lost. */
  startTurn(c) {
    const r = this.rules;
    this.insight = null;
    if (c.side === PARTY) c.stamina = Math.min(c.max_stamina, c.stamina + r.cfg.stamina_regen * c.max_stamina);
    for (const s of Object.keys(c.statuses)) {
      const dot = r.status(s).dot ?? 0;
      if (dot && c.active) {
        this.log.push(`${c.name} suffers ${s}.`);
        this.damage(c, dot * c.max_hp);
      }
    }
    if (!c.active) return true;
    if (c.side === ENEMY) {
      if (c.staggered) {
        this.log.push(`${c.name} is staggered and loses its turn.`);
        c.staggered = false;
        c.stagger = 0.0;
        c.stagger_max *= r.cfg.stagger.growth;
        return true;
      }
      c.stagger = Math.max(0.0, c.stagger - r.cfg.stagger.drain * c.stagger_max);
    }
    if ("stun" in c.statuses) {
      delete c.statuses.stun;
      this.log.push(`${c.name} is stunned and loses the turn.`);
      return true;
    }
    if (c.side === PARTY) this.doInsight(c);
    return false;
  }

  endTurn(c, weight) {
    c.timer += this.delayFor(c, weight);
    for (const s of Object.keys(c.statuses)) {
      const dur = c.statuses[s];
      if (dur <= 0) continue;  // lasts until cured
      c.statuses[s] = dur - 1;
      if (c.statuses[s] === 0) {
        delete c.statuses[s];
        if (s === "taunted") c.taunted_by = null;
        if (c.side === PARTY && c.active) c.ch.record([`survived_${s}`], 0, 50, true);
      }
    }
    if (c.side === ENEMY) { c.pressured = false; this.plan(c); }
    this.checkOutcome();
  }

  /** Insight + b(WIS) vs the next enemy's cunning to see its next move. */
  doInsight(c) {
    if (!c.ch.has("insight")) return;
    const nxt = this.queuePreview(8).find((x) => x.side === ENEMY);
    if (!nxt) return;
    const out = this.resolver.resolve(c.ch.check("insight", nxt.enemy.cunning), this.rng);
    c.ch.record(["insight"], nxt.enemy.cunning, out.assessment.raw_chance, out.success);
    if (out.success) {
      const move = nxt.planned === "basic" ? "Attack" : moves()[nxt.planned].name;
      this.insight = `${nxt.name} will use ${move}`;
      this.log.push(`INSIGHT: ${this.insight}.`);
    }
  }

  // --- execution
  execute(c, action) {
    const p = this.profile(c, action);
    c.stamina -= p.cost_stamina;
    c.mana -= p.cost_mana;
    const t = action.target;
    if (action.kind === "throw") {
      inv.set(this.inventory, action.item, inv.get(this.inventory, action.item) - 1);
      if (items()[action.item].recoverable) this.thrown.push([c, action.item]);
    }
    if (p.kind === "physical" || p.kind === "spell") {
      this.attack(c, t, p);
      if (p.follow !== null && t.active && c.active && this.outcome === null) {
        this.attack(c, t, this.offhandProfile(c, t));  // re-read: t may be staggered
      }
    } else if (p.kind === "heal") {
      const before = t.hp;
      t.hp = Math.min(t.max_hp, t.hp + p.heal);
      this.log.push(`${c.name} casts ${p.name}: ${t.name} +${round(t.hp - before)} HP.`);
      this.trainHeal(c, p, t.hp - before);
    } else if (p.kind === "revive") {
      this.revive(t, p.heal);
      this.log.push(`${c.name} casts ${p.name}: ${t.name} is back up.`);
      this.trainHeal(c, p, t.hp);
    } else if (p.kind === "cure") {
      const gone = p.cures.filter((s) => { const had = s in t.statuses; delete t.statuses[s]; return had; });
      this.log.push(`${c.name} casts ${p.name}: ${t.name} is cured of ${gone.join(", ")}.`);
      this.trainHeal(c, p, 0.0);
    } else if (p.kind === "item") {
      this.useItem(c, items()[action.item], t);
    } else if (p.kind === "scan") {
      this.doScan(c, t, p);
    } else {
      this.skillCheck(c, action, p);
    }
    return p.weight;
  }

  /** Healing trains like an even match, scaled by the HP actually restored. */
  trainHeal(c, p, restored) {
    if (c.side !== PARTY) return;
    const r = this.rules;
    const difficulty = p.kind !== "cure" ? restored / r.cfg.display_scale : c.level(p.skill);
    c.ch.record(p.tags.filter((x) => x), difficulty, r.cfg.heal_xp_raw, true);
  }

  /** Two-roll averaging, exactly as in the resolution core. */
  roll(raw) {
    if (raw >= 100) return true;
    return (this.rng.random() * 100 + this.rng.random() * 100) / 2 < raw;
  }

  states(c) { return c.hp_fraction < 0.25 ? ["hp_below_25"] : []; }

  attack(c, t, p, counter = false) {
    const r = this.rules;
    const hit = this.roll(p.hit_raw);
    if (c.side === PARTY) {
      const diff = p.kind === "physical" ? p.avoid : this.resistance(t, p.element) + p.avoid / 2;
      const tags = [...p.tags, ...(this.solo(c) ? ["solo_combat"] : [])];
      c.ch.record(tags, diff, p.hit_raw, hit, false, this.states(c));
    }
    if (!hit) {
      this.log.push(`${c.name}'s ${p.name} misses ${t.name}.`);
      if (t.side === PARTY) t.ch.record(["evasion", "dodge"], p.hit, 100 - p.hit_raw, true, false, this.states(t));
      return;
    }
    if (p.melee && !counter && this.parry(t)) {
      this.log.push(`${t.name} parries ${c.name}'s ${p.name}!`);
      if (t.level("one_handed") >= r.cfg.parry.counter_at && c.active) {
        this.attack(t, c, this.profile(t, new Action("attack", c)), true);
      }
      return;
    }
    const crit = this.rng.random() * 100 < p.crit;
    const variance = 1 + this.rng.uniform(-1, 1) * r.cfg.damage_variance;
    let dmg = p.damage * variance * (crit ? r.cfg.crit_multiplier : 1.0);
    const blocked = p.block_chance > 0 && this.rng.random() * 100 < p.block_chance;
    if (blocked) dmg *= 1 - r.blockReduction(t.level("shields"));
    dmg = r.cap(dmg, "damage");
    const tag = crit ? " CRITICAL!" : "";
    const weak = p.element_mult > 1 ? " WEAK!" : "";
    const guard = blocked ? " (blocked)" : "";
    this.log.push(`${c.name}'s ${p.name} hits ${t.name} for ${round(dmg)}${guard}.${tag}${weak}`);
    if (crit && c.side === PARTY) c.ch.record(["critical_hit"], p.avoid, p.hit_raw, true);
    if (t.side === PARTY) {
      const armor = t.armor ? t.armor.skill : null;
      const shield = t.shield !== null ? "shields" : null;
      const defense = p.kind === "physical" ? this.defense(t) : this.resistance(t, p.element);
      t.ch.record(["toughness", armor, shield].filter((x) => x), p.pre_defense,
        Math.max(0.0, Math.min(100.0, 50 + defense - p.pre_defense)), true, false, this.states(t));
    }
    t.hits_taken += 1;
    if (t.side === ENEMY) this.buildStagger(t, p, crit);
    this.damage(t, dmg);
    if (p.status && t.active) this.applyStatus(c, t, p);
  }

  /** The protagonist fighting alone (this is what trains Lone Wolf). */
  solo(c) { return c.ch.protagonist && this.party.length === 1; }

  parry(t) {
    const w = t.weapon;
    if (!w || w.style !== "one_handed" || !t.ch.has("one_handed")) return false;
    return this.rng.random() * 100 < this.rules.parryChance(t.level("one_handed"));
  }

  buildStagger(t, p, crit) {
    const amount = p.stagger_amount * (crit ? this.rules.cfg.stagger.crit : 1.0);
    if (p.element_mult > 1.0) t.pressured = true;
    if (t.staggered) return;
    t.stagger += amount;
    if (t.stagger >= t.stagger_max) {
      t.stagger = t.stagger_max;
      t.staggered = true;
      if (t.first_stagger_hit === null) t.first_stagger_hit = t.hits_taken;
      this.log.push(`${t.name} is STAGGERED!`);
    }
  }

  applyStatus(c, t, p) {
    const chk = this.statusCheck(c, t, p);
    const out = this.resolver.resolve(chk, this.rng);
    const resist = this.rules.status(p.status).resisted_by;
    if (out.success) {
      t.statuses[p.status] = this.rules.status(p.status).duration;
      if (p.status === "taunted") t.taunted_by = c;
      this.log.push(`${t.name} is afflicted with ${p.status}.`);
      if (c.side === PARTY) c.ch.record([p.skill], chk.difficulty, out.assessment.raw_chance, true);
    } else {
      this.log.push(`${t.name} resists ${p.status}.`);
      if (t.side === PARTY) t.ch.record([resist], chk.power, 100 - out.assessment.raw_chance, true);
    }
  }

  damage(t, amount) {
    t.hp = Math.max(0.0, t.hp - amount);
    if (t.side === ENEMY) this.phaseCheck(t);
    if (t.hp <= 0 && !t.down) {
      t.down = true;
      t.staggered = false;
      t.statuses = Object.fromEntries(Object.entries(t.statuses).filter(([k]) => this.rules.status(k).persists));
      if (t.side === PARTY) {
        t.ch.deaths += 1;  // going down counts as a death
        t.ch.record(["death"], 0, 50, true);
        this.log.push(`${t.name} falls!`);
      } else {
        this.log.push(`${t.name} is defeated.`);
      }
    }
    this.checkOutcome();
  }

  /** Bosses change phase at set HP fractions, with an announcement. */
  phaseCheck(e) {
    const phases = e.enemy.phases;
    while (e.phase < phases.length && e.hp > 0 && e.hp_fraction <= phases[e.phase].at) {
      this.log.push(phases[e.phase].announce);
      e.phase += 1;
      this.plan(e);
    }
  }

  revive(t, hp) {
    t.down = false;
    t.hp = Math.max(1.0, Math.min(t.max_hp, hp));
  }

  useItem(c, it, t) {
    inv.set(this.inventory, it.id, inv.get(this.inventory, it.id) - 1);
    if (it.revive) this.revive(t, it.revive * t.max_hp);
    t.hp = t.active ? Math.min(t.max_hp, t.hp + it.heal) : t.hp;
    t.mana = Math.min(t.max_mana, t.mana + it.mana);
    for (const s of it.cure) delete t.statuses[s];
    this.log.push(`${c.name} uses ${it.name} on ${t.name}.`);
  }

  /** Scan never fails; the scanner's level sets how much it reveals. */
  doScan(c, t, p) {
    const level = Math.max(1, c.level("scan"));  // the level it was cast at, before it trains
    const chance = this.resolver.assess(p.check).raw_chance;
    c.ch.record(["scan"], t.enemy.concealment, chance, true);
    const key = this.scanKeyOf(t);
    this.bestiary.add(key);
    this.scan_depth.set(key, Math.max(this.scan_depth.get(key) ?? 0, level));
    this.log.push(`Scan: ${t.name} analysed.`);
  }

  skillCheck(c, action, p) {
    const out = this.resolver.resolve(p.check, this.rng);
    c.ch.record([p.skill], p.check.difficulty, out.assessment.raw_chance, out.success);
    const t = action.target;
    if (action.kind === "flee") {
      this.log.push(out.success ? "The party escapes!" : "Couldn't escape!");
      if (out.success) { this.outcome = "fled"; this.finishBattle(); }
    } else if (action.kind === "taunt") {
      if (out.success) {
        t.statuses.taunted = this.rules.status("taunted").duration;
        t.taunted_by = c;
        this.log.push(`${t.name} is taunted by ${c.name}.`);
      } else {
        this.log.push(`${t.name} ignores the taunt.`);
      }
    } else if (out.success) {
      t.fled = true;
      this.log.push(`${t.name} flees in fear!`);
      this.checkOutcome();
    } else {
      this.log.push(`${t.name} stands its ground.`);
    }
  }

  // --- enemies
  moveset(e) {
    if (e.phase && e.enemy.phases.length) return { ...e.enemy.phases[e.phase - 1].moves };
    const ms = { ...e.enemy.moves };
    return Object.keys(ms).length ? ms : { basic: 1.0 };
  }

  plan(e) {
    if (!e.active) return;
    const ms = this.moveset(e);
    const ids = Object.keys(ms);
    e.planned = this.rng.choices(ids, ids.map((i) => ms[i]))[0];
  }

  chooseTarget(e) {
    const foes = this.foesOf(e);
    if (e.taunted_by !== null && e.taunted_by.active) return e.taunted_by;
    const profile = e.enemy.profile;
    if (profile === "brute") return maxBy(foes, (c) => [c.hp, -this.party.indexOf(c)]);
    if (profile === "predator") return minBy(foes, (c) => [c.hp, this.party.indexOf(c)]);
    if (profile === "hunter") {
      const casters = foes.filter((c) => this.bestSchool(c) || (c.weapon && c.weapon.implement));
      if (casters.length) return this.rng.choice(casters);
    }
    return this.rng.choice(foes);
  }

  enemyTurn(e) {
    const target = this.chooseTarget(e);
    const planned = e.planned || "basic";
    let action = new Action("attack", target);
    if (planned !== "basic") {
      const m = moves()[planned];
      if (this.canUse(e, m, target)) action = new Action("move", target, planned);
    }
    if (action.kind === "move" && ["heal", "revive", "cure"].includes(moves()[planned].kind)) {
      action = new Action("attack", target);
    }
    this.endTurn(e, this.execute(e, action));
  }

  // --- end of battle
  checkOutcome() {
    if (this.outcome !== null) return;
    if (!this.enemies.some((e) => e.active)) this.outcome = "victory";
    else if (!this.party.some((p) => p.active)) this.outcome = "defeat";
    if (this.outcome) {
      this.log.push({ victory: "Victory!", defeat: "The party has fallen." }[this.outcome]);
      this.finishBattle();
    }
  }

  /** HP and Mana carry over; Stamina refills; downed members stay down. After
   * a win, thrown weapons may be picked up again. */
  finishBattle() {
    if (this.outcome === "victory") {
      for (const [thrower, itemId] of this.thrown) {
        if (this.rng.random() < this.rules.recoverChance(thrower.level("throwing"))) {
          inv.set(this.inventory, itemId, inv.get(this.inventory, itemId) + 1);
          this.recovered.add(itemId);
        }
      }
      if (this.recovered.size) {
        this.log.push("Recovered: " + [...this.recovered].map(([i, n]) => `${items()[i].name} x${n}`).join(", "));
      }
    }
    this.thrown = [];
    for (const c of this.party) {
      c.ch.hp = c.hp; c.ch.mana = c.mana; c.ch.down = c.down;
      c.ch.conditions = Object.fromEntries(Object.entries(c.statuses).filter(([k]) => this.rules.status(k).persists));
    }
  }
}

export { EnemyDef };
