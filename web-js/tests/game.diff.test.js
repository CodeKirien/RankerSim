// Cross-check: whole seeded games, played by the same scripted player, must go
// exactly the same way in the Python version and here: every line of text,
// every menu, the screen data, and the final save.
import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { assert } from "./helpers.js";
import { Random } from "../src/rng.js";
import { Game } from "../src/game/game.js";
import { SaveManager } from "../src/game/saves.js";
import * as views from "../src/game/views.js";

const N = Number(process.env.GAME_DIFF_SEEDS || 16);
const LIMIT = 400;

function python() {
  try {
    return JSON.parse(execFileSync("python3", [new URL("./diff/game.py", import.meta.url).pathname, String(N), String(LIMIT)],
      { encoding: "utf8", maxBuffer: 1 << 30 }));
  } catch (e) {
    return null;
  }
}

class Abort extends Error {}

function weight(o, n, limit) {
  if (n >= limit) {
    if (o === "Quit to title" || o === "Quit") return 100;
    if (["Leave the portal", "Leave the base", "Back to the city", "Back", "Done"].includes(o)) return 50;
    return 1;
  }
  if (o === "Quit" || o === "Quit to title") return 0;
  if (["Go to", "Enter", "Go on", "Take the trial", "Anchor"].some((p) => o.startsWith(p))) return 8;
  if (o === "Sleep") return 3;
  return 2;
}

class Scripted extends Game {
  constructor(seed, limit) {
    const out = [];
    super({ saves: new SaveManager(null, { now: () => "2026-01-01T00:00:00+00:00" }), auto: true, seed, write: (l) => out.push(String(l)) });
    this.out = out;
    this.calls = [];
    this.views = [];
    this.pick = new Random(seed + 7919);
    this.limit = limit;
    this.battle = null;
  }

  async menu(title, options) {
    const n = this.calls.length;
    if (n > this.limit + 600) throw new Abort();
    this.calls.push([title, [...options]]);
    let w = options.map((o) => weight(o, n, this.limit));
    if (w.every((x) => x === 0)) w = options.map(() => 1);
    return this.pick.choices(options.map((_, i) => i), w)[0];
  }

  async hubMenu(title, options) {
    if (this.calls.length % 5 === 0) {
      this.views.push({ inventory: views.inventoryData(this), party: views.partyData(this), shop: views.shopData(this), sidebar: views.sidebar(this) });
    }
    return this.menu(title, options);
  }

  async titleMenu(title, options) { return this.menu(title, options); }

  async fight(battle) {
    this.battle = battle;
    this.views.push({ battle_start: views.sidebar(this) });
    try {
      return await super.fight(battle);
    } finally {
      this.views.push({ battle_end: views.sidebar(this) });
      this.battle = null;
    }
  }
}

async function play(seed) {
  const g = new Scripted(seed, LIMIT);
  let error = null;
  try {
    await g.run();
  } catch (e) {
    error = e instanceof Abort ? "abort" : `${e.constructor.name}: ${e.message}\n${e.stack}`;
  }
  return { seed, log: g.out, calls: g.calls, views: g.views, error, state: g.state ? g.state.toDict() : null };
}

/** JSON round trip, so 1.0 and 1 compare equal and Maps become objects. */
const norm = (x) => JSON.parse(JSON.stringify(x));

function firstDiff(a, b, path = "") {
  if (JSON.stringify(a) === JSON.stringify(b)) return null;
  if (a && b && typeof a === "object" && typeof b === "object") {
    for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
      const d = firstDiff(a[k], b[k], `${path}.${k}`);
      if (d) return d;
    }
  }
  return `${path}: python=${JSON.stringify(a)?.slice(0, 300)} js=${JSON.stringify(b)?.slice(0, 300)}`;
}

test("whole games match the Python version", async (t) => {
  const py = python();
  if (py === null) {
    t.skip("python3 not available");
    return;
  }
  for (const want of py) {
    const got = norm(await play(want.seed));
    const where = `seed ${want.seed}`;
    assert.equal(got.error, want.error, `${where}: error`);
    for (let i = 0; i < Math.max(want.log.length, got.log.length); i++) {
      if (want.log[i] !== got.log[i]) {
        assert.fail(`${where}: log line ${i}\n  python: ${want.log[i]}\n  js:     ${got.log[i]}\n` +
          `  before: ${want.log.slice(Math.max(0, i - 6), i).join(" | ")}`);
      }
    }
    for (let i = 0; i < want.calls.length; i++) {
      const d = firstDiff(want.calls[i], got.calls[i]);
      if (d) assert.fail(`${where}: menu ${i} ${d}`);
    }
    assert.equal(got.calls.length, want.calls.length, `${where}: menu count`);
    for (let i = 0; i < want.views.length; i++) {
      const d = firstDiff(want.views[i], got.views[i]);
      if (d) assert.fail(`${where}: view ${i} ${d}`);
    }
    // Python records tags from an unordered set, so their order carries no meaning.
    const sortTags = (st) => st && [...st.party, ...st.bench].forEach((c) => c.tag_counts.sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)));
    sortTags(want.state);
    sortTags(got.state);
    const d = firstDiff(want.state, got.state);
    if (d) assert.fail(`${where}: final state ${d}`);
  }
});

test("rent, trials, bonds and statuses match the Python version", async (t) => {
  const { GameState } = await import("../src/game/state.js");
  const clock = await import("../src/game/clock.js");
  const town = await import("../src/game/town.js");
  const bonds = await import("../src/game/bonds.js");
  const { tickConditions } = await import("../src/game/expedition.js");
  const { runBattle } = await import("../src/combat/run.js");
  let py;
  try {
    py = JSON.parse(execFileSync("python3", [new URL("./diff/game.py", import.meta.url).pathname, "extras"], { encoding: "utf8", maxBuffer: 1 << 28 }));
  } catch {
    t.skip("python3 not available");
    return;
  }
  const out = {};
  for (const money of [0, 950, 1900, 5000]) {
    const s = GameState.new();
    s.money = money;
    const log = [];
    for (let day = 0; day < 95; day++) {
      log.push(...clock.sleep(s));
      if (day === 40 && s.rent.owed && s.money >= s.rent.owed) log.push(`paid ${clock.pay(s)}`);
      if (!s.rent.housed && s.money >= 900) {
        log.push(`home ${clock.rentHome(s)}`);
        s.money += 3000;
      }
    }
    out[`rent${money}`] = { log, state: s.toDict() };
  }
  for (let seed = 0; seed < 6; seed++) {
    const s = GameState.new();
    for (const st of s.protagonist.skills.values()) st.level = 10 + seed * 4;
    const log = [...clock.rankNotice(s), town.rankStatus(s)];
    try {
      const b = town.startTrial(s, new Random(seed));
      await runBattle(b, { auto: true, write: (l) => log.push(l) });
      log.push(town.finishTrial(s, b) ? "True" : "False");
      log.push(town.rankStatus(s));
    } catch (e) {
      log.push(`refused: ${e.message}`);
    }
    out[`trial${seed}`] = { log, state: s.toDict() };
  }
  {
    const s = GameState.new();
    const log = [];
    for (const cid of Object.keys(s.bonds)) {
      log.push(bonds.describe(s, cid));
      for (const pts of [5, 30, 100, 400, -50]) {
        log.push(...bonds.addPoints(s, cid, pts).log);
        log.push(bonds.describe(s, cid));
      }
      log.push(...bonds.offend(s, cid, "test").log, bonds.describe(s, cid));
      bonds.setCeiling(s, cid, 12);
      log.push(bonds.describe(s, cid));
    }
    for (const cid of ["tank", "healer", "mage"]) {
      try { bonds.recruit(s, cid); } catch (e) { log.push(e.message); }
    }
    out.bonds = { log, state: s.toDict() };
  }
  {
    const s = GameState.new();
    s.party.forEach((ch, i) => { ch.conditions.poison = [3, 0, 7, -1][i % 4]; });
    const log = [];
    for (let i = 0; i < 6; i++) log.push(...tickConditions(s));
    out.conditions = { log, state: s.toDict() };
  }
  const got = norm(out);
  for (const k of Object.keys(py)) {
    for (const v of [py[k], got[k]]) [...v.state.party, ...v.state.bench].forEach((c) => c.tag_counts.sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)));
    const d = firstDiff(py[k], got[k]);
    if (d) assert.fail(`${k}: ${d}`);
    // A Python save loads here unchanged.
    const again = norm(GameState.fromDict(py[k].state).toDict());
    [...again.party, ...again.bench].forEach((c) => c.tag_counts.sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)));
    const d2 = firstDiff(py[k].state, again);
    if (d2) assert.fail(`${k} reload: ${d2}`);
  }
});
