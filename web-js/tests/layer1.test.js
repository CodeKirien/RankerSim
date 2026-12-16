// Layer 1 (core rules), ported from the Python tests: resolution, skills,
// characters, actions and forecasts.
import { test } from "node:test";
import { assert, approx } from "./helpers.js";
import { defaultConfig } from "../src/data.js";
import { Random } from "../src/rng.js";
import { Check, Quality, Resolver, trueChance } from "../src/resolution.js";
import { Progression, SkillBook, SkillDef, defaultSkillbook } from "../src/skills.js";
import { Character, SkillState, characterFromDict, characterToDict } from "../src/character.js";
import { canAttempt, defaultActions, forecast, perform } from "../src/actions.js";
import { Forecast, RangeOffsets, chanceRange, formatChance, formatPercent, formatValue,
  renderBox, uncertainty, valueRange } from "../src/forecast.js";

const R = Resolver.fromConfig();
const P = Progression.fromConfig();
const A = defaultActions();

// --- resolution
test("true chance matches the design doc and is symmetric", () => {
  [[0, 0], [25, 12.5], [50, 50], [75, 87.5], [100, 100]].forEach(([r, e]) => approx(trueChance(r), e));
  let prev = -1;
  for (let raw = 0; raw <= 100; raw++) {
    approx(trueChance(raw) + trueChance(100 - raw), 100);
    assert.ok(trueChance(raw) >= prev);
    prev = trueChance(raw);
  }
});

test("raw chance, attribute bonus, quality and crit rates", () => {
  assert.equal(R.rawChance(40, 40), 50);
  assert.equal(R.rawChance(65, 40), 75);
  assert.equal(R.rawChance(15, 40), 25);
  assert.equal(R.rawChance(500, 0), 100);
  assert.equal(R.rawChance(0, 500), 0);
  assert.equal(R.attributeBonus(0), 0);
  approx(R.attributeBonus(100), 20);
  approx(R.attributeBonus(120), 21.909, { abs: 1e-3 });
  [[-0.01, Quality.CRUDE], [0, Quality.STANDARD], [14.99, Quality.STANDARD], [15, Quality.FINE],
    [29.99, Quality.FINE], [30, Quality.MASTERWORK]].forEach(([m, q]) => assert.equal(R.quality(m), q));
  [[0, 5], [20, 6], [45, 7.25], [100, 10], [150, 10]].forEach(([l, r]) => approx(R.critSuccessRate(l), r));
  [[0, 20], [50, 10.5], [100, 1], [150, 1]].forEach(([l, r]) => approx(R.critFailureRate(l), r));
});

test("botch examples and the alchemy worked example", () => {
  const beginner = R.assess(Check(10, 10, 1));
  assert.equal(beginner.true_chance, 50);
  approx(beginner.botch_chance, 10, { abs: 0.2 });
  const master = R.assess(Check(66.9, 40, 45, 100));
  approx(1 / (master.botch_chance / 100), 50000, { rel: 0.05 });
  const power = R.power(45, 120);
  approx(power, 66.9, { abs: 0.05 });
  const a = R.assess(Check(power, 40, 45, 100));
  approx(a.effective_difficulty, 20);
  approx(a.true_chance, 99.8, { abs: 0.05 });
  approx(a.margin, 46.9, { abs: 0.05 });
  assert.equal(a.quality, Quality.MASTERWORK);
  approx(a.crit_success_rate, 7.25);
  approx(a.crit_failure_rate, 1);
  assert.equal(R.power(10, 0, { "fine tools": 5, night: -3 }), 12);
});

test("rolls: automatic, impossible, seeded, honest rates", () => {
  const out = R.resolve(Check(200, 0), new Random(1));
  assert.ok(out.success && out.automatic && out.rolls === null);
  const rng = new Random(2);
  for (let i = 0; i < 2000; i++) assert.ok(!R.resolve(Check(0, 500), rng).success);
  const c = Check(30, 40, 30);
  const runs = [1, 2, 3].map(() => R.resolve(c, new Random(7)));
  assert.deepEqual(runs[0], runs[1]);
  for (const power of [20, 50, 80]) {
    const check = Check(power, 50, 40, 10);
    const a = R.assess(check);
    const r = new Random(power);
    const n = 40000;
    let succ = 0, crit = 0, botch = 0;
    for (let i = 0; i < n; i++) {
      const o = R.resolve(check, r);
      succ += o.success; crit += o.critical; botch += o.botch;
    }
    approx((succ / n) * 100, a.true_chance, { abs: 1.0 });
    approx((crit / n) * 100, (a.true_chance * a.crit_success_rate) / 100, { abs: 0.6 });
    approx((botch / n) * 100, a.botch_chance, { abs: 0.6 });
  }
  const custom = { ...defaultConfig(), resolution: { ...defaultConfig().resolution, quality: { standard: 0, fine: 5, masterwork: 10 } } };
  assert.equal(Resolver.fromConfig(custom).quality(6), Quality.FINE);
});

// --- skills
test("XP curve, rarity and XP per use", () => {
  assert.deepEqual([1, 2, 10].map((n) => P.xpToNext(n)), [10, 40, 1000]);
  [[20, 24700], [50, 404250], [100, 3283500]].forEach(([l, t]) => assert.equal(P.totalXp(l), t));
  const half = P.totalXp(100) / 2;
  assert.ok(P.totalXp(79) <= half && half < P.totalXp(80));
  assert.equal(P.xpToNext(10, "secret"), 2 * P.xpToNext(10));
  assert.equal(P.xpToNext(10, "divine"), 3 * P.xpToNext(10));
  approx(P.xpToNext(10, "mundane", true), 100);
  [[0, 3], [25, 2], [50, 1], [75, 0.55], [100, 0.1]].forEach(([r, m]) => approx(P.challenge(r), m));
  assert.equal(P.xpPerUse(20, 50), 200);
  assert.equal(P.xpPerUse(20, 50, "frequent", false), 100);
  approx(P.xpPerUse(20, 50, "frequent", true, true), 20);
  assert.equal(P.xpPerUse(20, 50, "moderate"), 400);
  assert.equal(P.xpPerUse(20, 50, "rare"), 1000);
  for (const [act, uses] of [["frequent", 5000], ["moderate", 2500], ["rare", 1000]]) {
    let total = 0;
    for (let n = 1; n < 100; n++) total += P.xpToNext(n) / P.xpPerUse(n, 50, act);
    approx(total, uses, { rel: 0.02 });
  }
});

test("attribute falloff", () => {
  [[[8, 6, 4], 16.6], [[100], 100], [[60, 50, 40, 30, 20], 170], [Array(10).fill(100), 550],
    [Array(12).fill(100), 570], [[4, 8, 6], 16.6]].forEach(([l, s]) => approx(P.falloff(l), s));
});

test("skill data loads and validates", () => {
  const book = defaultSkillbook();
  assert.deepEqual(book.get("swords").attributes, { STR: 0.5, DEX: 0.5 });
  assert.deepEqual(book.get("flame_blade").parents, { swords: 0.4, fire_magic: 0.4 });
  for (const d of book) { assert.ok(d.tier in P.cfg.rarity); assert.ok(d.activity in P.cfg.activity); }
  assert.throws(() => SkillBook.load([{ id: "x", name: "X", kind: "core", attributes: { STR: 0.6, DEX: 0.6 } }]), /100%/);
  assert.throws(() => new SkillBook([new SkillDef({ id: "y", name: "Y", kind: "subskill", parent: "nope" })]), /unknown skill/);
  const d = SkillDef.fromDict({ id: "desperate_evasion", name: "Desperate Evasion", kind: "core", tier: "secret",
    attribute: "DEX", listens_for: ["evasion"], unlock: { count: 30, tag: "evasion", while: "hp_below_25" }, evolves_at: [10, 25, 50] });
  assert.deepEqual(d.attributes, { DEX: 1 });
  assert.equal(d.unlock.length, 1);
});

// --- characters
function make(levels) {
  const ch = new Character();
  for (const [s, l] of Object.entries(levels)) ch.skills.set(s, new SkillState(s, { level: l }));
  return ch;
}
function fixedAttributes(ch, attrs = {}) {
  const base = { STR: 0, DEX: 0, END: 0, INT: 0, WIS: 0, CHA: 0 };
  ch.attributes = () => ({ ...base, ...attrs });
  return ch;
}

test("unlocks: free, item-gated, catalyst, hidden compound", () => {
  let ch = new Character();
  assert.ok(!ch.has("foraging"));
  let [, use] = perform(ch, A.forage, 5, { rng: new Random(1) });
  assert.deepEqual(use.unlocked, ["foraging"]);
  assert.ok(use.xp.foraging > 0);
  ch = new Character();
  assert.ok(!canAttempt(ch, A.pick_lock));
  ch.giveItem("lockpicks");
  assert.ok(!ch.has("lockpicking"));
  [, use] = perform(ch, A.pick_lock, 10, { rng: new Random(1) });
  assert.ok(use.unlocked.includes("lockpicking"));
  ch = new Character();
  const unlocked = ch.grantFlag("catalyst:fire");
  assert.equal(unlocked[0], "fire_magic");
  assert.ok(unlocked.includes("fireball"));
  ch = new Character();
  for (let i = 0; i < 50; i++) ch.record(["evasion"], 10, 50, true);
  for (let i = 0; i < 29; i++) ch.record(["evasion"], 10, 50, true, false, ["hp_below_25"]);
  assert.ok(!ch.has("desperate_evasion"));
  assert.ok(ch.record(["evasion"], 10, 50, true, false, ["hp_below_25"]).unlocked.includes("desperate_evasion"));
  for (const d of ch.book) for (const c of d.unlock) ch.conditionMet(c);
});

test("XP routing, level ups, rarity", () => {
  let use = make({ swords: 5, one_handed: 5 }).record(["melee", "blade", "swords", "one_handed"], 10, 50, true);
  assert.deepEqual(Object.keys(use.xp).sort(), ["one_handed", "swords"]);
  const win = make({ swords: 5 }).record(["swords"], 10, 50, true).xp.swords;
  const lose = make({ swords: 5 }).record(["swords"], 10, 50, false).xp.swords;
  assert.equal(lose, win / 2);
  const ch = make({ swords: 1 });
  use = ch.gainXp("swords", ch.prog.totalXp(20));
  assert.equal(ch.level("swords"), 20);
  assert.deepEqual(use.level_ups, [["swords", 1, 20]]);
  ch.gainXp("swords", 1e9);
  assert.equal(ch.level("swords"), 100);
  assert.equal(ch.skills.get("swords").xp, 0);
  const r = make({ swords: 10, fire_magic: 10 });
  approx(r.xpNeeded("fire_magic"), 1.1 * r.xpNeeded("swords"));
});

test("attributes from skills", () => {
  const a = make({ swords: 60 }).attributes();
  assert.equal(a.STR, 30); assert.equal(a.DEX, 30);
  assert.equal(make({ bargaining: 100 }).attributes().CHA, 100);
  assert.equal(make({ healing_potion: 100, one_handed: 100, lone_wolf: 100 }).totalAttributes(), 0);
  const fb = make({ flame_blade: 40 }).attributes();
  assert.equal(fb.STR, 20); assert.equal(fb.INT, 20);
});

test("sub-skills: alchemy example, training, faster curve", () => {
  const ch = fixedAttributes(make({ alchemy: 45, healing_potion: 100 }), { INT: 120 });
  ch.giveItem("alchemy_kit");
  const a = forecast(ch, A.brew_healing_potion, 40).assessment;
  approx(a.power, 66.9, { abs: 0.05 });
  approx(a.effective_difficulty, 20);
  approx(a.true_chance, 99.8, { abs: 0.05 });
  assert.equal(a.quality, Quality.MASTERWORK);
  approx(a.crit_success_rate, 7.25);
  const c2 = make({ alchemy: 10, healing_potion: 1 });
  const use = c2.record(["healing_potion"], 10, 50, true);
  assert.deepEqual(Object.keys(use.xp).sort(), ["alchemy", "healing_potion"]);
  assert.deepEqual(c2.subskillsOf("alchemy").map((s) => s.id), ["healing_potion"]);
  assert.ok(!c2.mainList().map((s) => s.id).includes("healing_potion"));
  const c3 = make({ alchemy: 10, healing_potion: 10 });
  approx(c3.xpNeeded("healing_potion"), c3.xpNeeded("alchemy") / 10);
});

test("child skills", () => {
  let ch = make({ swords: 60, fire_magic: 55 });
  assert.ok(ch.record(["swords"], 1, 100, true, true).unlocked.includes("flame_blade"));
  assert.equal(ch.level("flame_blade"), 13);
  for (const [[fb, sw, fire], attrs, flame, sword] of [
    [[1, 60, 55], { STR: 170, DEX: 170, INT: 120 }, 71, 86],
    [[100, 100, 100], { STR: 550, DEX: 550, INT: 550 }, 177, 147]]) {
    ch = fixedAttributes(make({ flame_blade: fb, swords: sw, fire_magic: fire }), attrs);
    approx(ch.power("flame_blade"), flame, { abs: 1 });
    approx(ch.power("swords"), sword, { abs: 1 });
  }
  const book = SkillBook.load();
  book.defs.set("flame_blade", new SkillDef({ ...book.get("flame_blade"), self_weight: 1.0 }));
  ch = new Character("[placeholder]", { book });
  for (const s of ["flame_blade", "swords", "fire_magic"]) ch.skills.set(s, new SkillState(s, { level: 100 }));
  fixedAttributes(ch);
  approx(ch.power("flame_blade"), 130);
  ch = make({ swords: 60, fire_magic: 55, flame_blade: 13 });
  const use = ch.record(["flame_blade"], 50, 50, true);
  approx(use.xp.swords, 0.3 * use.xp.flame_blade);
  approx(use.xp.fire_magic, 0.3 * use.xp.flame_blade);
  ch = make({ one_handed: 10, swords: 10 });
  assert.equal(ch.xpNeeded("one_handed"), ch.xpNeeded("swords"));
  assert.throws(() => ch.power("one_handed"));
});

test("evolution", () => {
  let ch = make({ swords: 9 });
  const use = ch.gainXp("swords", ch.xpNeeded("swords"));
  assert.deepEqual(use.evolutions, [["swords", 10, ["swordsmanship", "brutal_edge"]]]);
  ch.evolve("swords", 10, "brutal_edge");
  const d = ch.definition("swords");
  assert.equal(d.name, "Brutal Edge");
  assert.equal(ch.attributes().STR, 8);
  assert.deepEqual(ch.pendingEvolutions(), []);
  assert.ok(d.listens_for.includes("swords"));
  ch = make({ swords: 10 });
  assert.throws(() => ch.evolve("swords", 10, "flame_blade"));
  ch.evolve("swords", 10, null);
  assert.equal(ch.definition("swords").name, "Swords");
});

test("hidden odds and reveal levels", () => {
  let ch = new Character();
  ch.giveItem("lockpicks");
  assert.ok(forecast(ch, A.pick_lock, 10).render().includes("SUCCESS ??%"));
  perform(ch, A.pick_lock, 10, { rng: new Random(1) });
  assert.ok(!forecast(ch, A.pick_lock, 10).render().includes("??%"));
  for (const [tier, need] of [["common", 1], ["rare", 10], ["epic", 25], ["unique", 40], ["legendary", 60], ["mythic", 80]]) {
    ch = make({ lockpicking: need - 1 });
    ch.giveItem("lockpicks");
    const hidden = forecast(ch, A.pick_lock, 10, { targetTier: tier }).render();
    ch.skills.get("lockpicking").level = need;
    const shown = forecast(ch, A.pick_lock, 10, { targetTier: tier }).render();
    assert.ok(hidden.includes("??%") && !shown.includes("??%"), tier);
  }
  ch = make({ insight: 7 });
  assert.ok(forecast(ch, A.haggle, 10, { targetTier: "common" }).render().includes("??%"));
  ch.skills.get("insight").level = 10;
  assert.ok(!forecast(ch, A.haggle, 10, { targetTier: "mythic" }).render().includes("??%"));
});

test("characters survive a save round trip", () => {
  const ch = make({ swords: 12, alchemy: 3 });
  ch.record(["evasion"], 10, 50, true, false, ["hp_below_25"]);
  ch.giveItem("lockpicks", 2);
  ch.grantFlag("catalyst:fire");
  const back = characterFromDict(JSON.parse(JSON.stringify(characterToDict(ch))));
  assert.deepEqual(characterToDict(back), characterToDict(ch));
});

// --- forecasts
test("forecast formatting and boxes", () => {
  [[0, 25], [60, 10], [100, 0], [140, 0]].forEach(([a, u]) => approx(uncertainty(a), u));
  assert.equal(formatChance(80, 10), "70–90%");
  assert.deepEqual(chanceRange(95, 10), [85, 100]);
  assert.deepEqual(chanceRange(3, 10), [0, 13]);
  assert.equal(formatValue(13, 25), "10–16");
  assert.equal(formatValue(13, 0), "13");
  [[0, "0%"], [0.3, "<1%"], [66.4, "66%"], [66.5, "67%"], [99.8, ">99%"], [100, "100%"]]
    .forEach(([p, s]) => assert.equal(formatPercent(p), s));
  assert.equal(formatChance(66, 0, true), "??%");
  const box = renderBox("LOCKPICK", ["Iron-banded chest", "x".repeat(100)]);
  assert.ok(box.every((l) => l.length === 42));
  assert.ok(box[0].startsWith("┌─ LOCKPICK ─") && box[0].endsWith("┐"));
  assert.ok(box[2].endsWith("… │"));
});

const lockpick = (power, kw = {}) => new Forecast("Lockpick", R.assess(Check(power, 40, 20)),
  { target: "Iron-banded chest", on_fail: ["pick breaks", "noise"], ...kw });

test("lockpick forecasts like the doc", () => {
  let t = lockpick(48.8).render();
  assert.ok(t.includes("SUCCESS 66%") && t.includes("ON FAIL pick breaks · noise") && !t.includes("QUALITY"));
  t = lockpick(48.8, { hidden: true, graded: true, show_crit: true }).render();
  assert.ok(t.includes("SUCCESS ??%") && !t.includes("QUALITY") && !t.includes("CRIT"));
  t = lockpick(80, { graded: true, show_crit: true }).render();
  assert.ok(t.includes("QUALITY Masterwork") && t.includes("CRIT    6%"));
  assert.ok(lockpick(500).skipped);
  assert.ok(lockpick(48.8, { uncertainty: 25 }).render().includes("SUCCESS 41–91%"));
  assert.ok(lockpick(48.8, { uncertainty: 10, offset: 0 }).render().includes("SUCCESS 66–86%"));
});

test("range offsets", () => {
  const rng = new Random(5);
  const a = new RangeOffsets(rng), b = new RangeOffsets(rng);
  assert.equal(a.get("hit"), a.get("hit"));
  assert.notEqual(a.get("hit"), b.get("hit"));
  assert.notEqual(a.get("hit"), a.get("damage"));
  assert.deepEqual(chanceRange(80, 10, 0), [80, 100]);
  assert.deepEqual(chanceRange(80, 10, 1), [60, 80]);
  assert.deepEqual(chanceRange(80, 10, 0.25), [75, 95]);
  for (const off of [0, 0.1, 0.37, 0.5, 0.9, 1]) for (const t of [0, 3, 50, 97, 100]) {
    const [lo, hi] = chanceRange(t, 25, off);
    assert.ok(lo <= t && t <= hi);
    const [vlo, vhi] = valueRange(140, 25, off);
    assert.ok(vlo <= 140 && 140 <= vhi);
  }
  const widths = [0, 40, 80, 100].map((an) => { const [lo, hi] = chanceRange(60, uncertainty(an), 0.3); return hi - lo; });
  assert.deepEqual(widths, [...widths].sort((x, y) => y - x));
  assert.equal(widths[3], 0);
});
