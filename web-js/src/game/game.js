// The playable game: a town on a calendar, portals, a base, and saves.
//
// Every menu is awaited, so the same loop runs with numbered text menus (tests)
// or buttons in the browser (ui/runner.js overrides menu, hubMenu, titleMenu,
// fight and the full screens). All story text is placeholder.

import { partyPools } from "../combat/battle.js";
import { runBattle } from "../combat/run.js";
import { items, resolveItem } from "../combat/data.js";
import { Random } from "../rng.js";
import { round, title as titleCase } from "../py.js";
import * as base from "./base.js";
import * as bonds from "./bonds.js";
import * as clock from "./clock.js";
import * as town from "./town.js";
import { Expedition, openPortal, portals, useItem } from "./expedition.js";
import { SaveManager, canSave } from "./saves.js";
import { BASE, GATE, GameState, PORTAL, WORLD } from "./state.js";

export const STARTING_PORTAL = "e_rank_portal";
export const ROOM_NAMES = { fight: "Fight", treasure: "Treasure", safe: "Safe room", boss: "Boss" };

/** Leave the game. */
export class Quit extends Error {}

/** True for the game's own refusals ("you need 40"), not for programming errors. */
export const isRefusal = (e) => e instanceof Error && e.constructor === Error;

export class Game {
  constructor({ saves = null, auto = false, seed = null, write = () => {}, read = null } = {}) {
    this.saves = saves || new SaveManager();
    this.auto = auto;
    this.rng = new Random(seed);
    this.write = write;
    this.read = read;  // async () => line, for the text version's menus
    this.state = null;
    this.expedition = null;
    this.base_ex = null;
  }

  // --- helpers
  /** Drive a battle to its end. */
  async fight(battle) {
    return runBattle(battle, { auto: this.auto, write: this.write, menu: this.auto ? null : (t, o) => this.menu(t, o) });
  }

  /** Numbered menu; returns the 0-based choice. */
  async menu(title, options) {
    this.write(`\n${title}`);
    options.forEach((o, i) => this.write(`  ${i + 1}. ${o}`));
    for (;;) {
      const raw = String(await this.read("> ")).trim();
      if (/^\d+$/.test(raw) && Number(raw) >= 1 && Number(raw) <= options.length) return Number(raw) - 1;
      this.write("Pick a number from the list.");
    }
  }

  /** A place's main menu (town, gate, room, base): the browser's main buttons. */
  async hubMenu(title, options) { return this.menu(title, options); }
  async titleMenu(title, options) { return this.menu(title, options); }

  async sleep() {
    for (const line of clock.sleep(this.state)) this.write(line);
  }

  async partyStatus() {
    for (const ch of this.state.party) {
      const [maxHp, maxMana] = partyPools(ch, this.state.party.length);
      const hp = ch.hp === null ? maxHp : ch.hp;
      const mana = ch.mana === null ? maxMana : ch.mana;
      const down = ch.down ? "  DOWN" : "";
      const cond = Object.entries(ch.conditions).map(([c, n]) => `  ${c.toUpperCase()}` + (n > 0 ? ` (${n})` : "")).join("");
      this.write(`  ${ch.name}: HP ${round(hp)}/${round(maxHp)}  MP ${round(mana)}/${round(maxMana)}${down}${cond}`);
      const gear = ["weapon", "offhand", "armor"].map((slot) => resolveItem(ch.equipment[slot] ?? null)?.name ?? null);
      this.write("      Gear: " + (gear.filter((x) => x).join(", ") || "none"));
      // sorted() is stable: equal levels keep their order.
      const top = [...ch.mainList()].sort((a, b) => b.level - a.level).slice(0, 5);
      this.write("      " + top.map((s) => `${ch.definition(s.id).name} ${s.level}`).join(", "));
    }
    this.write(`  Money: ${this.state.money}`);
  }

  async itemMenu() {
    const inv = this.state.inventory;
    const usable = [...inv].filter(([i, n]) => n > 0 && items()[i].slot === "consumable").map(([i]) => i);
    const others = [...inv].filter(([i, n]) => n > 0 && items()[i].slot !== "consumable");
    if (others.length) this.write("  Carrying: " + others.map(([i, n]) => `${items()[i].name} x${n}`).join(", "));
    if (!usable.length) {
      this.write("  No usable items.");
      return;
    }
    const choice = await this.menu("Use which item?", [...usable.map((i) => `${items()[i].name} x${inv.get(i)}`), "Back"]);
    if (choice === usable.length) return;
    const who = await this.menu("On whom?", [...this.state.party.map((c) => c.name), "Back"]);
    if (who === this.state.party.length) return;
    try {
      this.write(useItem(this.state, usable[choice], who));
    } catch (e) {
      if (!isRefusal(e)) throw e;
      this.write(e.message);
    }
  }

  async saveMenu(safeRoom = false) {
    if (!canSave(this.state, safeRoom)) {
      this.write("You can't save here.");
      return;
    }
    const slots = this.saves.listSlots();
    const labels = slots.map(([n, m]) => `Slot ${n}: ` + (m ? `${m.label} (${m.saved_at})` : "empty"));
    const choice = await this.menu("Save to which slot?", [...labels, "Back"]);
    if (choice === slots.length) return;
    this.saves.save(choice + 1, this.state, this.where(), safeRoom);
    this.write("Saved.");
  }

  /** Offer manual slots and arc checkpoints. Returns true if a save loaded. */
  async loadMenu() {
    const options = this.saves.listSlots().filter(([, m]) => m).map(([n, m]) => [`Slot ${n}: ${m.label} (${m.saved_at})`, ["slot", n]]);
    for (const [arc, m] of this.saves.listCheckpoints()) options.push([`${m.label} (${m.saved_at})`, ["checkpoint", arc]]);
    if (!options.length) {
      this.write("No saves yet.");
      return false;
    }
    const choice = await this.menu("Load which save?", [...options.map((o) => o[0]), "Back"]);
    if (choice === options.length) return false;
    const [kind, key] = options[choice][1];
    this.state = kind === "slot" ? this.saves.load(key) : this.saves.loadCheckpoint(key);
    this.expedition = this.state.location.where === PORTAL ? new Expedition(this.state, this.rng) : null;
    this.base_ex = null;
    this.write("Loaded.");
    return true;
  }

  where() {
    const loc = this.state.location;
    if (loc.where === PORTAL) return `${portals()[loc.portal].name}, floor ${loc.floor + 1}`;
    if (loc.where === GATE) return `Gate of ${portals()[loc.portal].name}`;
    if (loc.where === BASE) return `Base: ${base.biomeDefs()[loc.biome].name}`;
    return "[Placeholder city]";
  }

  header() {
    const s = this.state;
    const owed = s.rent.owed ? `  |  Rent owed ${s.rent.owed}` : "";
    const home = s.rent.housed ? "" : "  |  No home";
    return `${this.where()}  —  ${clock.describe(s)}  |  Money ${s.money}  |  Rank ${s.rank}${owed}${home}`;
  }

  /** Run a town action; show its refusal instead of crashing. */
  attempt(fn) {
    try {
      return fn();
    } catch (e) {
      if (!isRefusal(e)) throw e;
      this.write(`Can't: ${e.message}.`);
      return null;
    }
  }

  // --- screens
  async run() {
    try {
      for (;;) await this.title();
    } catch (e) {
      if (!(e instanceof Quit)) throw e;
      this.write("Goodbye.");
    }
  }

  async title() {
    const choice = await this.titleMenu("[Placeholder title]", ["New game", "Load", "Quit"]);
    if (choice === 2) throw new Quit();
    if (choice === 0) {
      this.state = GameState.new();
      this.expedition = null;
      this.base_ex = null;
      this.write("[placeholder opening]");
      openPortal(this.state, STARTING_PORTAL, this.saves);  // arc checkpoint saved
      this.write(`A portal has opened: ${portals()[STARTING_PORTAL].name}.`);
    } else if (!(await this.loadMenu())) {
      return;
    }
    await this.play();
  }

  /** Loop over wherever the party is until it quits to the title. */
  async play() {
    for (;;) {
      const where = this.state.location.where;
      if (this.state.flags.has("game_over")) {
        if (!(await this.gameOver())) return;
        continue;
      }
      if (where === WORLD) {
        if (!(await this.world())) return;
      } else if (where === GATE) {
        await this.gate();
      } else if (where === BASE) {
        await this.inBase();
      } else {
        await this.inside();
      }
    }
  }

  async world() {
    const s = this.state;
    const openOnes = s.opened.filter((p) => !s.progress(p).completed);
    const options = openOnes.map((p) => `Go to ${portals()[p].name}`);
    options.push("Association", "Shop", "Work a shift (1 slot)", "Craft: Alchemy (1 slot)",
      "Spend time with someone (1 slot)", "Companions", "Party", "Items", "Pocket dimension");
    if (s.rent.owed) options.push(`Pay rent (${s.rent.owed})`);
    if (!s.rent.housed) options.push("Rent a new home");
    options.push("Sleep", "Save", "Load", "Quit to title");
    const choice = await this.hubMenu(this.header(), options);
    if (choice < openOnes.length) {
      Expedition.goToGate(s, openOnes[choice]);
      return true;
    }
    const action = options[choice];
    if (action === "Association") await this.association();
    else if (action === "Shop") await this.shop();
    else if (action.startsWith("Work")) {
      const result = this.attempt(() => town.workShift(s, "errands", this.rng));
      for (const line of result ? result.log : []) this.write(line);
    } else if (action.startsWith("Craft")) await this.craft();
    else if (action.startsWith("Spend time")) await this.timeTogether();
    else if (action === "Companions") await this.companions();
    else if (action === "Pocket dimension") await this.pocketDimension();
    else if (action === "Party") await this.partyStatus();
    else if (action === "Items") await this.itemMenu();
    else if (action.startsWith("Pay rent")) {
      if (this.attempt(() => clock.pay(s))) this.write("Rent paid.");
    } else if (action === "Rent a new home") {
      if (this.attempt(() => clock.rentHome(s))) this.write("You move into a new place. [placeholder]");
    } else if (action === "Sleep") await this.sleep();
    else if (action === "Save") await this.saveMenu();
    else if (action === "Load") await this.loadMenu();
    else return false;
    return true;
  }

  /** Anchor areas, tend biomes (no time), or go in (the day's entry). */
  async pocketDimension() {
    const s = this.state;
    const name = (b) => base.biomeDefs()[b].name;
    for (;;) {
      for (const bid of Object.keys(s.base)) this.write("  " + base.describe(s, bid));
      if (!Object.keys(s.base).length) this.write("  The pocket dimension is empty. [placeholder]");
      const ready = base.anchorable(s);
      const ids = Object.keys(s.base);
      const options = [...ready.map((b) => `Anchor ${name(b)}`),
        ...ids.map((b) => `Enter ${name(b)} (uses today's entry and a slot)`),
        ...ids.map((b) => `Offer materials to ${name(b)}`), "Back"];
      let pick = await this.menu("[Placeholder] Pocket dimension", options);
      if (pick === options.length - 1) return;
      if (pick < ready.length) {
        this.write(base.anchor(s, ready[pick]));
        continue;
      }
      pick -= ready.length;
      if (pick < ids.length) {
        const ex = this.attempt(() => base.BaseExpedition.enter(s, ids[pick], this.rng));
        if (ex !== null) {
          this.base_ex = ex;
          this.write(base.biomeDefs()[ids[pick]].text);
          return;
        }
        continue;
      }
      const bid = ids[pick - ids.length];
      const takes = Object.keys(base.biomeDefs()[bid].offerings).filter((i) => s.inventory.get(i) > 0);
      if (!takes.length) {
        this.write("You have nothing this biome takes.");
        continue;
      }
      const i = await this.menu("Offer what?", [...takes.map((x) => `${items()[x].name} x${s.inventory.get(x)}`), "Back"]);
      if (i < takes.length) {
        const n = [1, s.inventory.get(takes[i])][await this.menu("How many?", ["1", "All"])];
        for (const line of this.attempt(() => base.offer(s, bid, takes[i], n)) || []) this.write(line);
      }
    }
  }

  /** The biome's hub: fight, gather, or leave. Under dungeon rules. */
  async inBase() {
    const ex = this.base_ex || new base.BaseExpedition(this.state, this.rng);
    this.base_ex = ex;
    const s = this.state;
    const nodes = ex.gatherable();
    const options = ["Fight" + (ex.biome.encounters >= 1 ? "" : " (none left today)"),
      ...nodes.map((n) => `Gather: ${n.name} (${Math.trunc(ex.biome.nodes[n.id])} left)`),
      "Party", "Items", "Save", "Leave the base"];
    let pick = await this.hubMenu(`${base.describe(s, ex.biome_id)}\n${clock.describe(s)}`, options);
    if (pick === 0) {
      const started = this.attempt(() => ex.fight());
      if (started === null) return;
      const [battle, log] = started;
      for (const line of log) this.write(line);
      await this.fight(battle);
      const [outcome, loot, log2] = ex.finishFight();
      if (outcome === "victory") this.write(`Loot: ${loot.describe()}.`);
      for (const line of log2) this.write(line);
      if (outcome === "defeat") this.base_ex = null;
      return;
    }
    pick -= 1;
    if (pick < nodes.length) {
      const who = await this.menu("Who gathers?", s.party.map((c) => c.name));
      const result = this.attempt(() => ex.gather(nodes[pick].id, who));
      for (const line of result ? result.log : []) this.write(line);
      return;
    }
    const action = options[pick + 1];
    if (action === "Party") await this.partyStatus();
    else if (action === "Items") await this.itemMenu();
    else if (action === "Save") await this.saveMenu(ex.at_hub);
    else {
      ex.leave();
      this.base_ex = null;
      this.write("You leave the pocket dimension. [placeholder]");
    }
  }

  /** Bonds, party changes, and tactics. None of this takes time. */
  async companions() {
    const s = this.state;
    for (;;) {
      for (const cid of Object.keys(s.bonds)) {
        const where = s.party.includes(s.companion(cid)) ? "party" : "bench";
        this.write(`  ${bonds.describe(s, cid)}  [${where}, tactic: ${s.companion(cid).tactic}]`);
      }
      const ids = Object.keys(s.bonds);
      if (!ids.length) {
        this.write("  No companions yet.");
        return;
      }
      const pick = await this.menu("Which companion?", [...ids.map((c) => s.companion(c).name), "Back"]);
      if (pick === ids.length) return;
      const cid = ids[pick];
      const ch = s.companion(cid);
      const inParty = s.party.includes(ch);
      const what = await this.menu(ch.name, [inParty ? "Leave the party" : "Join the party", "Set tactic", "Back"]);
      if (what === 0) {
        const change = inParty ? bonds.leave : bonds.join;
        if (this.attempt(() => { change(s, cid); return true; })) this.write(`${ch.name} ${inParty ? "leaves" : "joins"} the party.`);
      } else if (what === 1) {
        const t = await this.menu(`Tactic for ${ch.name}?`, bonds.TACTICS.map(titleCase));
        bonds.setTactic(s, cid, bonds.TACTICS[t]);
      }
    }
  }

  async timeTogether() {
    const s = this.state;
    const ids = Object.keys(s.bonds);
    if (!ids.length) {
      this.write("No one to spend time with yet.");
      return;
    }
    const pick = await this.menu("Spend time with whom?", [...ids.map((c) => bonds.describe(s, c)), "Back"]);
    if (pick === ids.length) return;
    const cid = ids[pick];
    const offered = bonds.hangouts(s, cid);
    if (!offered.length) {
      this.write("Nothing to do together right now.");
      return;
    }
    const h = await this.menu("What do you do?", [...offered.map((o) => o.text), "Back"]);
    if (h === offered.length) return;
    const result = this.attempt(() => bonds.spendTime(s, cid, offered[h].id, this.rng));
    for (const line of result ? result.log : []) this.write(line);
  }

  /** Association business takes no time. */
  async association() {
    const s = this.state;
    this.write(town.rankStatus(s));
    if (!clock.eligible(s)) return;
    const nxt = clock.nextRank(s);
    if ((await this.menu(`Take the ${nxt}-rank trial? It uses today's portal entry and a slot. You go alone.`,
      ["Take the trial", "Back"])) === 1) return;
    const b = this.attempt(() => town.startTrial(s, this.rng));
    if (b === null) return;
    this.write(town.trials()[nxt].text);
    await this.fight(b);
    if (town.finishTrial(s, b)) this.write(`You pass. You are now ${s.rank}-rank. [placeholder]`);
    else this.write("You fail the trial. You can try again tomorrow. [placeholder]");
  }

  async shop() {
    const s = this.state;
    for (;;) {
      const choice = await this.menu(`[Placeholder shop]  Money ${s.money}`, ["Buy", "Sell", "Back"]);
      if (choice === 2) return;
      if (choice === 0) {
        const stock = [...town.shopStock()];
        const pick = await this.menu("Buy what?", [...stock.map((i) => `${items()[i].name}  ${town.buyPrice(i)}`), "Back"]);
        if (pick === stock.length) continue;
        const n = [1, 5, 10][await this.menu("How many?", ["1", "5", "10"])];
        if (this.attempt(() => town.buy(s, stock[pick], n))) this.write(`Bought ${items()[stock[pick]].name} x${n}.`);
      } else {
        const held = [...s.inventory].filter(([i, n]) => n > 0 && town.sellPrice(i) > 0).map(([i]) => i);
        if (!held.length) {
          this.write("Nothing the shop will buy.");
          continue;
        }
        const pick = await this.menu("Sell what?", [...held.map((i) => `${items()[i].name} x${s.inventory.get(i)}  ${town.sellPrice(i)} each`), "Back"]);
        if (pick < held.length && this.attempt(() => town.sell(s, held[pick]))) this.write(`Sold ${items()[held[pick]].name}.`);
      }
    }
  }

  async craft() {
    const s = this.state;
    if (s.inventory.get("alchemy_kit") <= 0) {
      this.write("You need an Alchemy Kit (the shop sells them).");
      return;
    }
    const who = await this.menu("Who crafts? (uses one slot)", [...s.party.map((c) => c.name), "Back"]);
    if (who === s.party.length) return;
    const session = this.attempt(() => new town.CraftingSession(s, s.party[who], "alchemy_kit", this.rng));
    while (session !== null) {
      const ready = session.available();
      if (!ready.length) {
        this.write("No more materials for any recipe.");
        return;
      }
      const pick = await this.menu("Brew what? (as many as you like this session)",
        [...ready.map((r) => `${r.name}  (${Object.entries(r.inputs).map(([i, n]) => `${items()[i].name} x${n}`).join(", ")})`), "Done"]);
      if (pick === ready.length) return;
      this.write(session.forecast(ready[pick]).render());
      if ((await this.menu("Brew it?", ["Brew", "Back"])) === 1) continue;
      for (const line of session.craft(ready[pick]).log) this.write(line);
    }
  }

  async gate() {
    const portalId = this.state.location.portal;
    const p = portals()[portalId];
    const cp = this.state.progress(portalId).checkpoint;
    const choice = await this.hubMenu(`${this.where()}  [${p.rank}-rank]  ${p.description}\n${clock.describe(this.state)}`,
      ["Enter (uses today's entry and a slot)", "Party", "Items", "Save", "Back to the city"]);
    if (choice === 0) {
      let start = 0;
      if (cp > 0) start = await this.menu("Start from which checkpoint?", Array.from({ length: cp + 1 }, (_, f) => `Floor ${f + 1}`));
      const ex = this.attempt(() => Expedition.enter(this.state, start, this.rng));
      if (ex !== null) {
        this.expedition = ex;
        this.write(`You step through. [placeholder] Floor ${start + 1}.`);
      }
    } else if (choice === 1) await this.partyStatus();
    else if (choice === 2) await this.itemMenu();
    else if (choice === 3) await this.saveMenu();
    else this.state.location = { where: WORLD };
  }

  async inside() {
    const ex = this.expedition || new Expedition(this.state, this.rng);
    this.expedition = ex;
    const room = ex.current_room;
    const nxt = ex.nextRoom();
    const here = room ? ROOM_NAMES[room.type] : "Floor entrance";
    const title = `${this.where()}, ${here}` + (room ? `  —  ${room.text}` : "");
    const go = nxt ? `Go on (floor ${nxt[0] + 1})` : "Go on";
    const options = [go, "Party", "Items", "Save" + (ex.in_safe_room ? "" : " (safe rooms only)"),
      "Leave the portal" + (ex.can_leave ? "" : " (safe rooms only)")];
    const choice = await this.hubMenu(title, options);
    if (choice === 0) await this.nextRoom(ex);
    else if (choice === 1) await this.partyStatus();
    else if (choice === 2) await this.itemMenu();
    else if (choice === 3) await this.saveMenu(ex.in_safe_room);
    else if (!ex.can_leave) this.write("You can only leave from a safe room or where you arrived on the floor.");
    else {
      ex.leave();
      this.expedition = null;
      this.write("You leave the portal. [placeholder]");
    }
  }

  async nextRoom(ex) {
    const result = ex.advance();
    if (result.floor_reached !== null) this.write(`Floor ${result.floor_reached + 1}. Checkpoint unlocked.`);
    const room = result.room;
    for (const line of result.conditions) this.write(line);
    this.write(`${ROOM_NAMES[room.type]}: ${room.text}`);
    if (result.loot !== null) this.write(`Found: ${result.loot.describe()}.`);
    if (result.battle === null) return;
    await this.fight(result.battle);
    const [outcome, loot] = ex.finishBattle(result.battle);
    if (outcome === "victory" || outcome === "completed") this.write(`Loot: ${loot.describe()}.`);
    if (outcome === "completed") {
      this.write(`You take the core. ${ex.portal.name} is complete and closes. [placeholder]`);
      this.expedition = null;
    } else if (outcome === "fled") {
      this.write("You fall back to the previous room.");
    }
  }

  /** After a wipe: load a manual save or an arc checkpoint. */
  async gameOver() {
    this.write("\nGAME OVER. [placeholder]");
    for (;;) {
      const choice = await this.menu("Load a save?", ["Load", "Quit to title"]);
      if (choice === 1) return false;
      if (await this.loadMenu()) return true;
    }
  }
}
