// Cross-check: the same seeded battles in the Python version and here must
// produce exactly the same log, menus, and end state.
import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { assert } from "./helpers.js";
import { Random } from "../src/rng.js";
import { Battle } from "../src/combat/battle.js";
import { sampleParty } from "../src/combat/data.js";
import { SkillState } from "../src/character.js";
import { runBattle } from "../src/combat/run.js";
import { Counter, round } from "../src/py.js";

const ENCOUNTERS = { goblins: ["goblin", "goblin", "goblin_shaman", "hobgoblin"], boss: ["ogre"] };
const TACTICS = ["manual", "assault", "support", "conserve"];
const N = 30;
const r6 = (x) => (x === null ? null : round(x, 6));

function python() {
  try {
    return JSON.parse(execFileSync("python3", [new URL("./diff/combat.py", import.meta.url).pathname, String(N)],
      { encoding: "utf8", maxBuffer: 1 << 28 }));
  } catch (e) {
    return null;
  }
}

const BUILDS = [
  {},
  { weapon: "steel_dagger", offhand: "rusty_dagger", skills: { daggers: 20, dual_wielding: 15 } },
  { weapon: "iron_sword", offhand: "kite_shield", skills: { shields: 20, taunt: 10 } },
  { weapon: "short_bow", skills: { marksmanship: 18, bows: 18 } },
  { weapon: "maul", armor: "iron_plate", skills: { maces: 20, two_handed: 12, heavy_armor: 10, intimidation: 15 } },
  { weapon: "gnarled_wand", skills: { fire_magic: 20, wands: 10, insight: 12 } },
  { weapon: "war_axe", offhand: "buckler", skills: { axes: 15, throwing: 20, lone_wolf: 30 } },
];
const FOES = [["goblin", "goblin", "goblin_shaman", "hobgoblin"], ["ogre"], ["d_rank_examiner"],
  ["goblin_shaman", "goblin_shaman"], ["hobgoblin", "goblin"]];
const EXTRA_INV = { firebomb: 2, throwing_axe: 2, antidote: 1, revive_tonic: 1 };

function* scenarios(n) {
  for (let seed = 0; seed < n; seed++) {
    for (const enc of ["goblins", "boss"]) yield [seed, ENCOUNTERS[enc], {}, false, enc];
    yield [seed, FOES[seed % FOES.length], BUILDS[seed % BUILDS.length], seed % 2 === 0, "mixed"];
  }
}

function equip(party, inv, build) {
  const me = party[0];
  for (const k of ["weapon", "offhand", "armor"]) if (k in build) me.equipment[k] = build[k];
  for (const [sk, lv] of Object.entries(build.skills || {})) {
    if (me.book.has(sk)) me.skills.set(sk, new SkillState(sk, { level: lv }));
  }
  for (const [k, v] of Object.entries(EXTRA_INV)) inv.add(k, v);
}

test("battles match the Python version", { skip: !python() && "python3 not available" }, async () => {
  const want = python();
  const list = [...scenarios(N)];
  assert.equal(list.length, want.length);
  for (const [k, w] of want.entries()) {
    const [seed, foes, build, solo, enc] = list[k];
    const rng = new Random(w.seed);
    let [party, invObj] = sampleParty();
    const inv = new Counter(invObj);
    if (enc === "mixed") {
      equip(party, inv, build);
      if (solo) party = party.slice(0, 1);
    }
    party.slice(1).forEach((c, i) => { c.tactic = TACTICS[(w.seed + i) % 4]; });
    const b = new Battle(party, foes, { inventory: inv, rng, ambush: "roll" });
    const lines = [], calls = [];
    const menu = (title, options) => {
      calls.push([title, [...options]]);
      return title === "Commit?" ? 0 : (calls.length * 7) % options.length;
    };
    const outcome = await runBattle(b, { auto: w.auto, write: (l) => lines.push(l), menu: w.auto ? null : menu });
    const where = `seed ${seed} ${enc}`;
    for (let i = 0; i < Math.max(lines.length, w.log.length); i++) {
      if (lines[i] !== w.log[i]) assert.fail(`${where}: log line ${i}\n  js: ${lines[i]}\n  py: ${w.log[i]}`);
    }
    assert.deepEqual(calls, w.calls, where);
    assert.equal(outcome, w.outcome, where);
    const state = party.map((c) => [c.name, r6(c.hp), r6(c.mana), c.down,
      Object.entries(c.conditions).sort(), [...c.skills.values()].map((s) => [s.id, s.level, round(s.xp, 6)])
        .sort((a, z) => (a[0] < z[0] ? -1 : a[0] > z[0] ? 1 : 0))]);
    assert.deepEqual(state, w.party, where);
    assert.deepEqual(Object.fromEntries(inv), w.inv, where);
  }
});
