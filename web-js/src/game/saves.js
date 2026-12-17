// Ten manual save slots, one arc checkpoint per arc, and versioned saves.
//
// Every save records SAVE_VERSION. Loading an older save runs it through
// MIGRATIONS one version at a time, so old saves keep working after updates.
// Saves are the same JSON the Python version wrote, so a save file can move
// between the two.
//
// Where saves live is up to the storage given to SaveManager: the browser's
// localStorage, or plain memory (tests).

import { companionDefs } from "../combat/data.js";
import { defaultConfig } from "../data.js";
import { BASE, GATE, GameState, PORTAL, WORLD } from "./state.js";

export const SAVE_VERSION = 5;

function v0to1(state) {  // v0 called money "gold" and had no bestiary
  state = { ...state };
  state.money = state.gold ?? 0;
  delete state.gold;
  state.bestiary ??= [];
  return state;
}

function v1to2(state) {  // v1 had no calendar, rank, or rent
  state = { ...state };
  state.date ??= defaultConfig().calendar.start_date;
  state.slot ??= 0;
  state.portal_today ??= false;
  state.rank ??= "E";
  state.rent ??= { owed: 0, unpaid_months: 0, late_fee_month: null, eviction_on: null, housed: true };
  return state;
}

function v2to3(state) {  // v2 had no companions: match party members to companions.json by name
  state = { ...state };
  const byName = Object.fromEntries(companionDefs().map((d) => [d.name, d]));
  const bonds = {};
  state.party = state.party.map((c0) => {
    const c = { ...c0, tactic: c0.tactic ?? "manual" };
    if (!c.protagonist && c.name in byName) {
      const d = byName[c.name];
      c.companion_id = d.id;
      bonds[d.id] = { points: 0, ceiling: d.ceiling ?? 10, offenses: [], rewards_done: [], terms: null, flags: [] };
    }
    return c;
  });
  state.bench ??= [];
  state.bonds ??= bonds;
  return state;
}

function v3to4(state) {  // v3 had no base
  return { ...state, base: state.base ?? {} };
}

function v4to5(state) {  // v4 called Scan "Libra" and kept no scan depth
  const rename = (c) => ({
    ...c,
    skills: Object.fromEntries(Object.entries(c.skills).map(([k, v]) => [k === "libra" ? "scan" : k, v])),
    tag_counts: c.tag_counts.map(([t, s, n]) => [t === "libra" ? "scan" : t, s, n]),
  });
  return { ...state, party: state.party.map(rename), bench: (state.bench || []).map(rename), scan_depth: state.scan_depth ?? [] };
}

export const MIGRATIONS = { 0: v0to1, 1: v1to2, 2: v2to3, 3: v3to4, 4: v4to5 };

export function migrate(version, state) {
  if (version > SAVE_VERSION) throw new Error(`save is from a newer version (${version}) of the game`);
  while (version < SAVE_VERSION) {
    state = MIGRATIONS[version](state);
    version += 1;
  }
  return state;
}

/** Anywhere in the world except story scenes; in portals only in safe rooms or
 * at the gate; in the base only at a biome's hub. */
export function canSave(state, safeRoom = false) {
  const where = state.location.where;
  if (state.in_cutscene) return false;
  if (where === WORLD || where === GATE) return true;
  return (where === PORTAL || where === BASE) && safeRoom;
}

// --- storage backends: get(key) -> string|null, set(key, text), remove(key), keys() -> [key]
export class MemoryStorage {
  constructor() { this.store = new Map(); }
  get(key) { return this.store.has(key) ? this.store.get(key) : null; }
  set(key, text) { this.store.set(key, text); }
  remove(key) { this.store.delete(key); }
  keys() { return [...this.store.keys()]; }
}

/** The browser's localStorage, under a prefix so other pages' data is left alone. */
export class LocalStorage {
  constructor(prefix = "rankersim:", ls = globalThis.localStorage) { this.prefix = prefix; this.ls = ls; }
  get(key) { return this.ls.getItem(this.prefix + key); }
  set(key, text) { this.ls.setItem(this.prefix + key, text); }
  remove(key) { this.ls.removeItem(this.prefix + key); }
  keys() {
    const out = [];
    for (let i = 0; i < this.ls.length; i++) {
      const k = this.ls.key(i);
      if (k.startsWith(this.prefix)) out.push(k.slice(this.prefix.length));
    }
    return out;
  }
}

export const utcNow = () => new Date().toISOString().slice(0, 19) + "+00:00";

export class SaveManager {
  constructor(storage = null, { slots = null, now = utcNow } = {}) {
    this.storage = storage || new MemoryStorage();
    this.slots = slots || defaultConfig().saves.manual_slots;
    this.now = now;
  }

  slotKey(n) {
    if (!(Number.isInteger(n) && n >= 1 && n <= this.slots)) throw new Error(`slot must be 1-${this.slots}`);
    return `slot_${String(n).padStart(2, "0")}`;
  }

  checkpointKey(arc) { return `checkpoints/${arc}`; }

  /** The full save file (what export writes and import reads). */
  saveData(state, label) {
    return { version: SAVE_VERSION, label, saved_at: this.now(), state: state.toDict() };
  }

  write(key, state, label) {
    this.storage.set(key, JSON.stringify(this.saveData(state, label)));
  }

  read(key) {
    const text = this.storage.get(key);
    if (text === null) throw new Error("that save is empty");
    return stateFromSave(JSON.parse(text));
  }

  meta(key) {
    const text = this.storage.get(key);
    if (text === null) return null;
    const d = JSON.parse(text);
    return { label: d.label ?? "", saved_at: d.saved_at ?? "", version: d.version ?? 0 };
  }

  // --- manual slots
  save(n, state, label = "", safeRoom = false) {
    if (!canSave(state, safeRoom)) throw new Error("you can't save here");
    this.write(this.slotKey(n), state, label);
  }

  load(n) { return this.read(this.slotKey(n)); }

  listSlots() {
    const out = [];
    for (let n = 1; n <= this.slots; n++) out.push([n, this.meta(this.slotKey(n))]);
    return out;
  }

  deleteSlot(n) { this.storage.remove(this.slotKey(n)); }

  // --- arc checkpoints
  /** Automatic, on the day a new story portal goes live. One per arc. */
  saveCheckpoint(arc, state) { this.write(this.checkpointKey(arc), state, `Arc checkpoint: ${arc}`); }

  loadCheckpoint(arc) { return this.read(this.checkpointKey(arc)); }

  listCheckpoints() {
    return this.storage.keys().filter((k) => k.startsWith("checkpoints/")).map((k) => k.slice(12)).sort()
      .map((arc) => [arc, this.meta(this.checkpointKey(arc))]);
  }

  anythingToLoad() {
    return this.listSlots().some(([, m]) => m) || this.listCheckpoints().length > 0;
  }

  // --- moving saves in and out of the browser
  /** One slot's save file as text, for downloading. */
  exportSlot(n) {
    const text = this.storage.get(this.slotKey(n));
    if (text === null) throw new Error("that slot is empty");
    return text;
  }

  /** Put a save file (from export, or from the Python version) into a slot.
   * It is checked by loading it first, so a broken file never lands in a slot. */
  importSlot(n, text) {
    let d;
    try { d = JSON.parse(text); } catch { throw new Error("that file isn't a save"); }
    if (!d || typeof d !== "object" || !d.state) throw new Error("that file isn't a save");
    stateFromSave(d);  // throws if it can't be loaded
    this.storage.set(this.slotKey(n), JSON.stringify(d));
    return { label: d.label ?? "", saved_at: d.saved_at ?? "", version: d.version ?? 0 };
  }
}

export function stateFromSave(d) {
  return GameState.fromDict(migrate(d.version ?? 0, d.state));
}
