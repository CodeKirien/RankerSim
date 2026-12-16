// Layer 4: saves in the browser. Slots, arc checkpoints, old-version saves,
// where saving is allowed, localStorage, and moving a save file in and out.
import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { assert } from "./helpers.js";
import { Random } from "../src/rng.js";
import { defaultConfig } from "../src/data.js";
import { GameState, GATE } from "../src/game/state.js";
import { Expedition, openPortal, portals } from "../src/game/expedition.js";
import {
  LocalStorage, MemoryStorage, SAVE_VERSION, SaveManager, canSave, migrate, stateFromSave,
} from "../src/game/saves.js";

const PORTAL_ID = "e_rank_portal";
const plain = (x) => JSON.parse(JSON.stringify(x));

function fresh() {
  const saves = new SaveManager();
  const state = GameState.new();
  openPortal(state, PORTAL_ID, saves);
  return { saves, state };
}

/** A stand-in for the browser's localStorage. */
class FakeLocalStorage {
  constructor() { this.m = new Map(); }
  get length() { return this.m.size; }
  key(i) { return [...this.m.keys()][i] ?? null; }
  getItem(k) { return this.m.has(k) ? this.m.get(k) : null; }
  setItem(k, v) { this.m.set(k, String(v)); }
  removeItem(k) { this.m.delete(k); }
}

function walkToSafeRoom(ex) {
  for (;;) {
    const r = ex.advance();
    if (r.battle) {
      // Fights are won outright here: this test is about saving.
      for (const e of r.battle.enemies) { e.down = true; e.hp = 0; }
      r.battle.outcome = "victory";
      ex.finishBattle(r.battle);
    }
    if (ex.in_safe_room) return;
  }
}

test("ten manual slots", () => {
  const { saves, state } = fresh();
  assert.equal(saves.listSlots().length, 10);
  assert.throws(() => saves.save(11, state), /slot must be 1-10/);
  saves.save(3, state, "test");
  assert.deepEqual(plain(saves.load(3).toDict()), plain(state.toDict()));
  const meta = new Map(saves.listSlots()).get(3);
  assert.equal(meta.label, "test");
  assert.equal(meta.version, SAVE_VERSION);
  assert.equal(new Map(saves.listSlots()).get(4), null);
});

test("the arc checkpoint is saved when a portal opens, and kept apart from the slots", () => {
  const { saves, state } = fresh();
  assert.deepEqual(saves.listCheckpoints().map(([arc]) => arc), [portals()[PORTAL_ID].arc]);
  for (let n = 1; n <= 10; n++) saves.save(n, state);
  assert.deepEqual(saves.loadCheckpoint(portals()[PORTAL_ID].arc).opened, [PORTAL_ID]);
  openPortal(state, PORTAL_ID, saves);  // already open: no second checkpoint
  assert.equal(saves.listCheckpoints().length, 1);
  assert.ok(saves.anythingToLoad());
  assert.ok(!new SaveManager().anythingToLoad());
});

test("old saves migrate, step by step", () => {
  const { state } = fresh();
  // v0: money was "gold", no bestiary
  const v0 = plain(state.toDict());
  delete v0.money;
  delete v0.bestiary;
  v0.gold = 77;
  const back0 = stateFromSave({ version: 0, state: v0 });
  assert.equal(back0.money, 77);
  assert.equal(back0.bestiary.size, 0);
  // v1: no calendar
  const v1 = plain(state.toDict());
  for (const k of ["date", "slot", "portal_today", "rank", "rent"]) delete v1[k];
  const back1 = GameState.fromDict(migrate(1, v1));
  assert.equal(back1.date, defaultConfig().calendar.start_date);
  assert.equal(back1.rank, "E");
  assert.ok(back1.rent.housed && back1.rent.owed === 0);
  // v2: no companions; party members match companions.json by name
  const v2 = plain(state.toDict());
  delete v2.bench;
  delete v2.bonds;
  for (const c of v2.party) { delete c.companion_id; delete c.tactic; }
  const back2 = GameState.fromDict(migrate(2, v2));
  const inParty = state.party.filter((c) => c.companion_id).map((c) => c.companion_id);
  assert.deepEqual(Object.keys(back2.bonds).sort(), [...inParty].sort());
  for (const cid of inParty) assert.equal(back2.companion(cid).tactic, "manual");
  // v3: no base
  const v3 = plain(state.toDict());
  delete v3.base;
  assert.deepEqual(GameState.fromDict(migrate(3, v3)).base, {});
  // v4: Scan was called Libra
  const v4 = plain(state.toDict());
  const me = v4.party[0];
  me.skills.libra = me.skills.scan;
  delete me.skills.scan;
  me.tag_counts.push(["libra", null, 4]);
  delete v4.scan_depth;
  const back4 = GameState.fromDict(migrate(4, v4));
  assert.ok(back4.protagonist.has("scan") && !back4.protagonist.has("libra"));
  assert.equal(back4.protagonist.tag_counts.get(JSON.stringify(["scan", null])), 4);
  assert.equal(back4.scan_depth.size, 0);
  assert.throws(() => migrate(SAVE_VERSION + 1, {}), /newer/);
});

test("where you can save", () => {
  const { saves, state } = fresh();
  assert.ok(canSave(state));
  state.in_cutscene = true;
  assert.ok(!canSave(state));
  state.in_cutscene = false;
  Expedition.goToGate(state, PORTAL_ID);
  assert.equal(state.location.where, GATE);
  assert.ok(canSave(state));
  const ex = Expedition.enter(state, 0, new Random(1));
  assert.ok(!canSave(state, ex.in_safe_room));
  assert.throws(() => saves.save(1, state, "", ex.in_safe_room), /can't save here/);
  walkToSafeRoom(ex);
  assert.ok(ex.in_safe_room && canSave(state, true));
  const where = { ...state.location };
  saves.save(1, state, "", true);
  const loaded = saves.load(1);
  assert.deepEqual(loaded.location, where);
  assert.ok(new Expedition(loaded, new Random(2)).in_safe_room);
});

test("saves live in localStorage under their own prefix", () => {
  const ls = new FakeLocalStorage();
  ls.setItem("someone-else", "keep me");
  const { state } = fresh();
  const saves = new SaveManager(new LocalStorage("rankersim:", ls));
  openPortal(GameState.new(), PORTAL_ID, saves);  // checkpoint
  saves.save(2, state, "here");
  assert.ok(ls.getItem("rankersim:slot_02"));
  assert.equal(ls.getItem("someone-else"), "keep me");
  // A new manager on the same storage (a page reload) sees everything.
  const again = new SaveManager(new LocalStorage("rankersim:", ls));
  assert.equal(new Map(again.listSlots()).get(2).label, "here");
  assert.equal(again.listCheckpoints().length, 1);
  assert.deepEqual(plain(again.load(2).toDict()), plain(state.toDict()));
  again.deleteSlot(2);
  assert.equal(new Map(again.listSlots()).get(2), null);
});

test("export and import a save file", () => {
  const { saves, state } = fresh();
  state.money = 1234;
  saves.save(1, state, "to export");
  const text = saves.exportSlot(1);
  const other = new SaveManager(new MemoryStorage());
  const meta = other.importSlot(5, text);
  assert.equal(meta.label, "to export");
  assert.equal(other.load(5).money, 1234);
  assert.throws(() => saves.exportSlot(9), /empty/);
  // Broken files are refused and never land in a slot.
  for (const bad of ["not json", "{}", JSON.stringify({ version: 99, state: {} }), JSON.stringify({ version: 5, state: { party: 3 } })]) {
    assert.throws(() => other.importSlot(6, bad));
    assert.equal(new Map(other.listSlots()).get(6), null);
  }
});

test("a save written by the Python version imports here", (t) => {
  let text;
  try {
    text = execFileSync("python3", ["-c", `
import json, sys, tempfile
sys.path.insert(0, ${JSON.stringify(new URL("../../", import.meta.url).pathname)})
from rankersim.game.saves import SaveManager
from rankersim.game.state import GameState
d = tempfile.mkdtemp()
s = GameState.new(); s.money = 4321; s.slot = 2
m = SaveManager(d); m.save(1, s, label="from python")
print(open(d + "/slot_01.json").read())
`], { encoding: "utf8" });
  } catch {
    t.skip("python3 not available");
    return;
  }
  const saves = new SaveManager();
  assert.equal(saves.importSlot(1, text).label, "from python");
  const s = saves.load(1);
  assert.equal(s.money, 4321);
  assert.equal(s.slot, 2);
  assert.equal(s.party.length, GameState.new().party.length);
});
