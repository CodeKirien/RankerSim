// One portal expedition.
//
// A portal is floors of rooms (fights, treasure, safe rooms, a boss). Time
// stands still inside; HP and Mana never regenerate, only items restore them.
// Reaching a floor unlocks it as a checkpoint. Beating the boss takes the
// portal's core and completes (closes) the portal. Safe rooms allow saving.

import { Battle, partyPools } from "../combat/battle.js";
import { items } from "../combat/data.js";
import { CombatRules } from "../combat/rules.js";
import { data } from "../data.js";
import { Counter, round } from "../py.js";
import { Random } from "../rng.js";
import * as clock from "./clock.js";
import { GATE, PORTAL, WORLD } from "./state.js";

export class Room {
  constructor(type, text = "", enemies = [], loot = null) {
    Object.assign(this, { type, text, enemies, loot });  // type: fight | treasure | safe | boss
  }
}

let portalCache = null;
export function portals() {
  if (portalCache) return portalCache;
  portalCache = {};
  for (const p of data("portals")) {
    const floors = p.floors.map((f) => f.rooms.map((r) => new Room(r.type, r.text ?? "", [...(r.enemies || [])], r.loot ?? null)));
    portalCache[p.id] = { id: p.id, name: p.name, rank: p.rank, core: p.core, floors, arc: p.arc ?? null, description: p.description ?? "" };
  }
  return portalCache;
}

export const lootTables = () => data("loot");

export class Loot {
  constructor(money = 0, its = null) {
    this.money = money;
    this.items = its || new Counter();
  }

  add(other) {
    this.money += other.money;
    for (const [k, n] of other.items) this.items.add(k, n);
  }

  describe() {
    const parts = this.money ? [`${this.money} money`] : [];
    for (const [i, n] of this.items) parts.push(`${items()[i].name} x${n}`);
    return parts.join(", ") || "nothing";
  }
}

export function rollLoot(tableId, rng) {
  const table = lootTables()[tableId];
  if (table === undefined) return new Loot();
  const [lo, hi] = table.money ?? [0, 0];
  const loot = new Loot(rng.randint(lo, hi));
  for (const drop of table.drops || []) {
    if (rng.random() < drop.chance) {
      const [a, b] = drop.count ?? [1, 1];
      loot.items.add(drop.item, rng.randint(a, b));
    }
  }
  return loot;
}

/** A story portal goes live: its arc checkpoint is saved automatically that day. */
export function openPortal(state, portalId, saves = null) {
  if (state.opened.includes(portalId)) return;
  state.opened.push(portalId);
  const arc = portals()[portalId].arc;
  if (arc && saves !== null) saves.saveCheckpoint(arc, state);
}

export class RoomResult {
  constructor(room, conditions = []) {
    this.room = room;
    this.loot = null;
    this.battle = null;  // fight and boss rooms: drive it, then call finishBattle
    this.floor_reached = null;  // a new floor (and checkpoint) reached
    this.conditions = conditions;  // poison ticking, wearing off
  }
}

/** Moves the party through a portal. The location lives in the GameState, so a
 * save in a safe room resumes exactly there. */
export class Expedition {
  constructor(state, rng = null) {
    if (state.location.where !== PORTAL) throw new Error("the party is not inside a portal");
    this.state = state;
    this.portal_id = state.location.portal;
    this.rng = rng || new Random();
    this.pending = null;  // a fight room being fought
    this.pendingAt = null;
  }

  /** Stand right before the portal (saving is allowed here). */
  static goToGate(state, portalId) {
    if (!state.opened.includes(portalId)) throw new Error("that portal is not open");
    if (state.progress(portalId).completed) throw new Error("that portal is closed: its core was taken");
    state.location = { where: GATE, portal: portalId };
  }

  static enter(state, startFloor = 0, rng = null) {
    if (state.location.where !== GATE) throw new Error("go to the portal's gate first");
    const portalId = state.location.portal;
    if (!(startFloor >= 0 && startFloor <= state.progress(portalId).checkpoint)) {
      throw new Error("that floor's checkpoint is not unlocked");
    }
    clock.authorizePortal(state);  // one entry a day; uses the current slot
    state.location = { where: PORTAL, portal: portalId, floor: startFloor, room: -1 };
    return new Expedition(state, rng);
  }

  /** Where the party arrived on this floor, before its first room. */
  get at_floor_start() { return this.room_index < 0 && this.pending === null; }
  get can_leave() { return this.in_safe_room || this.at_floor_start; }

  /** Leave only from a safe room or where the party arrived on the floor. */
  leave() {
    if (this.pending !== null) throw new Error("finish the fight first");
    if (!this.can_leave) throw new Error("you can only leave from a safe room or the floor's start");
    this.state.location = { where: WORLD };
  }

  get portal() { return portals()[this.portal_id]; }
  get floor() { return this.state.location.floor; }
  get room_index() { return this.state.location.room; }
  get current_room() {
    const i = this.room_index;
    return i >= 0 ? this.portal.floors[this.floor][i] : null;
  }
  get in_safe_room() {
    const room = this.current_room;
    return room !== null && room.type === "safe" && this.pending === null;
  }

  nextRoom() {
    let f = this.floor, i = this.room_index + 1;
    if (i >= this.portal.floors[f].length) { f += 1; i = 0; }
    if (f >= this.portal.floors.length) return null;
    return [f, i, this.portal.floors[f][i]];
  }

  /** Enter the next room. Fights return a Battle to drive to its end. */
  advance() {
    if (this.pending !== null) throw new Error("finish the fight first");
    const nxt = this.nextRoom();
    if (nxt === null) throw new Error("there are no more rooms");
    const [f, i, room] = nxt;
    const result = new RoomResult(room, tickConditions(this.state));
    if (f !== this.floor) {
      const prog = this.state.progress(this.portal.id);
      prog.checkpoint = Math.max(prog.checkpoint, f);
      result.floor_reached = f;
    }
    if (room.type === "fight" || room.type === "boss") {
      this.pending = room;
      this.pendingAt = [f, i];
      result.battle = new Battle(this.state.party, room.enemies, {
        inventory: this.state.inventory, rng: this.rng, bestiary: this.state.bestiary, scan_depth: this.state.scan_depth,
      });
      return result;
    }
    this.move(f, i);
    if (room.type === "treasure" && room.loot) {
      result.loot = rollLoot(room.loot, this.rng);
      this.collect(result.loot);
    }
    return result;
  }

  /** Victory clears the room (the boss completes the portal); fleeing leaves the
   * party where it was; defeat is a game over. Returns [outcome, loot]. */
  finishBattle(battle) {
    const room = this.pending;
    if (room === null || battle.outcome === null) throw new Error("no finished battle to resolve");
    this.pending = null;
    const loot = new Loot();
    if (battle.outcome === "victory") {
      for (const e of battle.enemies) if (e.down) loot.add(rollLoot(e.enemy.id, this.rng));  // fled enemies drop nothing
      this.move(...this.pendingAt);
      if (room.type === "boss") {
        loot.items.add(this.portal.core, 1);
        this.state.progress(this.portal.id).completed = true;
        this.state.location = { where: WORLD };
      }
      this.collect(loot);
      return [room.type === "boss" ? "completed" : "victory", loot];
    }
    if (battle.outcome === "defeat") {
      this.state.flags.add("game_over");
      return ["defeat", loot];
    }
    return ["fled", loot];
  }

  move(f, i) { Object.assign(this.state.location, { floor: f, room: i }); }

  collect(loot) {
    this.state.money += loot.money;
    for (const [k, n] of loot.items) this.state.inventory.add(k, n);
  }

  useItem(itemId, memberIndex) { return useItem(this.state, itemId, memberIndex); }
}

/** Recovery items work outside combat too; they're the only healing inside a portal. */
export function useItem(state, itemId, memberIndex) {
  if (state.inventory.get(itemId) <= 0) throw new Error("you have none of that");
  const it = items()[itemId];
  const ch = state.party[memberIndex];
  if (!ch) throw new Error("no such party member");
  const [maxHp, maxMana] = partyPools(ch, state.party.length);
  const hp = ch.hp === null ? maxHp : ch.hp;
  const mana = ch.mana === null ? maxMana : ch.mana;
  if (it.revive) {
    if (!ch.down) throw new Error(`${ch.name} is not down`);
    ch.down = false;
    ch.hp = it.revive * maxHp;
  } else if (ch.down) {
    throw new Error(`${ch.name} is down; revive them first`);
  } else if (it.heal || it.mana) {
    ch.hp = Math.min(maxHp, hp + it.heal);
    ch.mana = Math.min(maxMana, mana + it.mana);
  } else if (it.cure && it.cure.length) {
    for (const s of it.cure) delete ch.conditions[s];
  } else {
    throw new Error(`${it.name} can't be used here`);
  }
  state.inventory.add(itemId, -1);
  return `${ch.name} uses ${it.name}.`;
}

/** Statuses that persist between fights keep running outside them: each room
 * entered counts as `room_steps` of the status's turns. Walking never takes
 * anyone below 1 HP. */
export function tickConditions(state, rooms = 1, rules = null) {
  const r = rules || CombatRules.fromConfig();
  const log = [];
  for (const ch of state.party) {
    if (ch.down) continue;
    for (const s of Object.keys(ch.conditions)) {
      const st = r.status(s);
      let steps = (st.room_steps ?? 1) * rooms;
      const dur = ch.conditions[s];
      if (dur > 0) steps = Math.min(steps, dur);
      if (st.dot) {
        const [maxHp] = partyPools(ch, state.party.length, r);
        const hp = ch.hp === null ? maxHp : ch.hp;
        ch.hp = Math.max(Math.min(hp, 1.0), hp - st.dot * maxHp * steps);
        log.push(`${ch.name} suffers ${s} (${round(hp - ch.hp)}).`);
      }
      if (dur > 0) {
        ch.conditions[s] = dur - steps;
        if (ch.conditions[s] <= 0) {
          delete ch.conditions[s];
          ch.record([`survived_${s}`], 0, 50, true);
          log.push(`${ch.name}'s ${s} wears off.`);
        }
      }
    }
  }
  return log;
}
