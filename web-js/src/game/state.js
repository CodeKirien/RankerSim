// The whole game in one object, so it can be saved and loaded.

import { characterFromDict, characterToDict } from "../character.js";
import { buildCompanion, companionDefs, sampleParty } from "../combat/data.js";
import { cmpTuple } from "../combat/battle.js";
import { defaultConfig } from "../data.js";
import { Counter } from "../py.js";

export const WORLD = "world", GATE = "gate", PORTAL = "portal", BASE = "base";

export class PortalProgress {
  constructor({ checkpoint = 0, completed = false } = {}) {
    this.checkpoint = checkpoint;  // deepest floor index you may start from
    this.completed = completed;  // boss beaten and core taken; the portal closes
  }
}

/** Rent is charged on the 1st and paid in full or not at all. */
export class RentState {
  constructor({ owed = 0, unpaid_months = 0, late_fee_month = null, eviction_on = null, housed = true } = {}) {
    Object.assign(this, { owed, unpaid_months, late_fee_month, eviction_on, housed });
  }
}

/** One companion's bond (see game/bonds.js). Offenses lower the ceiling for good. */
export class BondState {
  constructor({ points = 0, ceiling = 10, offenses = [], rewards_done = [], terms = null, flags = [] } = {}) {
    this.points = points;
    this.ceiling = ceiling;
    this.offenses = [...offenses];
    this.rewards_done = [...rewards_done];  // ranks already rewarded
    this.terms = terms;  // reserved for relationships, e.g. "exclusive" or "open"
    this.flags = [...flags];
  }
}

/** An anchored area in the base. Stocks are fractional so slow regrowth adds up. */
export class BiomeState {
  constructor({ growth = 0, encounters = 0.0, nodes = {} } = {}) {
    this.growth = growth;
    this.encounters = encounters;
    this.nodes = { ...nodes };
  }
}

const plain = (o) => JSON.parse(JSON.stringify(o));

export class GameState {
  constructor(party, f = {}) {
    this.party = party;  // who is in the party now, protagonist first
    this.inventory = f.inventory ?? new Counter();
    this.money = f.money ?? 0;
    this.bestiary = f.bestiary ?? new Set();  // scanKey strings
    this.scan_depth = f.scan_depth ?? new Map();  // scanKey -> Scan level
    this.portals = f.portals ?? {};
    this.opened = f.opened ?? [];  // portals that have gone live
    this.flags = f.flags ?? new Set();
    this.location = f.location ?? { where: WORLD };
    this.in_cutscene = f.in_cutscene ?? false;  // story scenes and missions block saving
    // Calendar: a real date and the current slot (0 Morning .. 3 Night; 4 = only sleep left).
    this.date = f.date ?? "2026-04-06";
    this.slot = f.slot ?? 0;
    this.portal_today = f.portal_today ?? false;  // one portal entry (or rank trial) per day
    this.rank = f.rank ?? "E";
    this.rent = f.rent ?? new RentState();
    this.bench = f.bench ?? [];  // recruited, not in the party
    this.bonds = f.bonds ?? {};  // by companion id
    this.base = f.base ?? {};  // anchored biomes by id
  }

  static new() {
    const [party, inventory] = sampleParty();
    const cfg = defaultConfig();
    const state = new GameState(party, {
      inventory: new Counter(inventory), money: cfg.economy.starting_money, date: cfg.calendar.start_date,
    });
    for (const d of companionDefs()) {
      if (d.starts_recruited) {
        if (!d.starts_in_party) state.bench.push(buildCompanion(d));
        state.bonds[d.id] = new BondState({ ceiling: d.ceiling ?? 10 });
      }
    }
    return state;
  }

  /** Everyone recruited: the party, then the bench. */
  get roster() { return [...this.party, ...this.bench]; }

  companion(companionId) {
    for (const ch of this.roster) if (ch.companion_id === companionId) return ch;
    throw new Error(`${companionId} has not been recruited`);
  }

  get protagonist() { return this.party.find((c) => c.protagonist); }

  progress(portalId) {
    if (!(portalId in this.portals)) this.portals[portalId] = new PortalProgress();
    return this.portals[portalId];
  }

  toDict() {
    return {
      party: this.party.map(characterToDict),
      inventory: Object.fromEntries(this.inventory),
      money: this.money,
      bestiary: [...this.bestiary].map((k) => JSON.parse(k)).sort(cmpTuple),
      scan_depth: [...this.scan_depth].map(([k, v]) => [...JSON.parse(k), v]).sort(cmpTuple),
      portals: Object.fromEntries(Object.entries(this.portals).map(([k, v]) =>
        [k, { checkpoint: v.checkpoint, completed: v.completed }])),
      opened: [...this.opened],
      flags: [...this.flags].sort(),
      location: { ...this.location },
      in_cutscene: this.in_cutscene,
      date: this.date,
      slot: this.slot,
      portal_today: this.portal_today,
      rank: this.rank,
      rent: plain(this.rent),
      bench: this.bench.map(characterToDict),
      bonds: plain(this.bonds),
      base: plain(this.base),
    };
  }

  static fromDict(d) {
    const map = (o, fn) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, fn(v)]));
    return new GameState(d.party.map((c) => characterFromDict(c)), {
      inventory: new Counter(d.inventory),
      money: d.money,
      bestiary: new Set(d.bestiary.map((k) => JSON.stringify([k[0], k[1]]))),
      scan_depth: new Map((d.scan_depth || []).map((e) => [JSON.stringify([e[0], e[1]]), e[2]])),
      portals: map(d.portals, (v) => new PortalProgress(v)),
      opened: [...d.opened],
      flags: new Set(d.flags),
      location: { ...d.location },
      in_cutscene: d.in_cutscene,
      date: d.date,
      slot: d.slot,
      portal_today: d.portal_today,
      rank: d.rank,
      rent: new RentState(d.rent),
      bench: d.bench.map((c) => characterFromDict(c)),
      bonds: map(d.bonds, (v) => new BondState(v)),
      base: map(d.base, (v) => new BiomeState(v)),
    });
  }
}
