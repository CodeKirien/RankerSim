// The game running inside the page. This replaces the Python web server: the
// same game loop runs here, and the page asks it for "snapshots" (what to draw)
// and sends it one choice at a time, with the same messages as before.
//
// Each menu becomes a set of buttons; each click is one choice. Everything the
// game writes between two clicks is one "page" of text.

import { runBattle } from "../combat/run.js";
import { forecastInfo } from "../combat/view.js";
import { items } from "../combat/data.js";
import { capitalize } from "../py.js";
import * as bonds from "../game/bonds.js";
import * as clock from "../game/clock.js";
import * as gear from "../game/gear.js";
import * as town from "../game/town.js";
import { Game, Quit, isRefusal } from "../game/game.js";
import { useItem } from "../game/expedition.js";
import * as views from "../game/views.js";

const MAX_PAGES = 300;
const RECENT = 4;  // earlier pages sent along with the current one
const MAX_EVENTS = 20;

const notice = (text, bad = false) => ({ text, bad });
const names = (cart) => Object.entries(cart).map(([i, n]) => `${items()[i].name} x${n}`).join(", ");

/** The game with its menus routed to the page. Menus come in styles the page
 * draws differently: "title", "hub" (a place's main buttons), "battle", and
 * "popup" (everything else). Items, Party and the shop are full screens that
 * answer with actions instead of menu choices. */
export class WebGame extends Game {
  constructor(runner, saves, seed) {
    super({ saves, auto: false, seed, write: (line) => runner.write(line) });
    this.runner = runner;
    this.battle = null;
    this.forecast = null;
  }

  menu(title, options) { return this.runner.ask(title, options, "popup"); }
  hubMenu(title, options) { return this.runner.ask(title, options, "hub"); }
  titleMenu(title, options) { return this.runner.ask(title, options, "title"); }

  async battleMenu(title, options) {
    if (title !== "Commit?") this.forecast = null;
    try {
      return await this.runner.ask(title, options, "battle");
    } finally {
      this.forecast = null;
    }
  }

  // Where, when, money and rank are always on screen in the browser.
  header() { return "What will you do?"; }

  async fight(battle) {
    this.battle = battle;
    try {
      return await runBattle(battle, {
        auto: false, write: this.write, menu: (t, o) => this.battleMenu(t, o),
        forecast: (b, actor, action) => { this.forecast = forecastInfo(b, actor, action); },
      });
    } finally {
      this.battle = null;
      this.forecast = null;
    }
  }

  async sleep() {
    const before = clock.describe(this.state);
    await super.sleep();
    this.runner.event("sleep", { before, after: clock.describe(this.state) });
  }

  /** Show a screen until it's closed; each action goes to `handle`, which
   * returns the lines to report (or throws to refuse). */
  async screen(kind, build, handle) {
    let note = null;
    for (;;) {
      const act = await this.runner.askScreen(kind, build(this, note));
      if (act.do === "close") return;
      let log;
      try {
        log = handle(act);
      } catch (e) {
        if (!isRefusal(e) && !(e instanceof TypeError)) throw e;
        note = notice(capitalize(String(e.message).replace(/^['"]|['"]$/g, "")) || "That didn't work.", true);
        continue;
      }
      for (const line of log) this.write(line);
      note = log.length ? notice(log.join(" ")) : null;
    }
  }

  async itemMenu() {
    const s = this.state;
    await this.screen("inventory", views.inventoryData, (act) => {
      if (act.do === "use") return [useItem(s, String(act.item), Number(act.member))];
      if (act.do === "equip") return gear.equip(s, Number(act.member), String(act.item), act.slot || null);
      if (act.do === "unequip") return gear.unequip(s, Number(act.member), String(act.slot));
      throw new Error("unknown action");
    });
  }

  async shop() {
    const s = this.state;
    await this.screen("shop", views.shopData, (act) => {
      const cart = {};
      for (const [k, v] of Object.entries(act.cart || {})) if (Math.trunc(Number(v)) > 0) cart[String(k)] = Math.trunc(Number(v));
      if (!Object.keys(cart).length) throw new Error("the cart is empty");
      if (!clock.openNow(s, "shop_slots")) throw new Error(`the shop is closed in the ${clock.slotName(s)}`);
      if (act.do === "buy") {
        if (Object.keys(cart).some((i) => !town.shopStock().includes(i))) throw new Error("the shop doesn't sell that");
        const cost = Object.entries(cart).reduce((t, [i, n]) => t + town.buyPrice(i) * n, 0);
        if (cost > s.money) throw new Error(`that costs ${cost} and you have ${s.money}`);
        for (const [i, n] of Object.entries(cart)) town.buy(s, i, n);
        return [`Bought ${names(cart)} for ${cost}.`];
      }
      if (act.do === "sell") {
        for (const [i, n] of Object.entries(cart)) {
          if (!(i in items())) throw new Error(`'${i}'`);
          if (s.inventory.get(i) < n) throw new Error(`you don't have ${n} ${items()[i].name}`);
        }
        let total = 0;
        for (const [i, n] of Object.entries(cart)) total += town.sell(s, i, n);
        return [`Sold ${names(cart)} for ${total}.`];
      }
      throw new Error("unknown action");
    });
  }

  async partyStatus() {
    const s = this.state;
    await this.screen("party", views.partyData, (act) => {
      const cid = String(act.companion);
      const ch = s.companion(cid);
      if (act.do === "tactic") {
        bonds.setTactic(s, cid, String(act.tactic));
        return [`${ch.name} will fight: ${capitalize(ch.tactic)}.`];
      }
      if (act.do === "join") {
        bonds.join(s, cid);
        return [`${ch.name} joins the party.`];
      }
      if (act.do === "leave") {
        bonds.leave(s, cid);
        return [`${ch.name} leaves the party.`];
      }
      throw new Error("unknown action");
    });
  }
}

/** One game, paused at each menu or screen until the page answers. */
export class Runner {
  constructor(saves = null, seed = null) {
    this.pages = [[]];
    this.prompt = null;  // the menu or screen waiting
    this.reply = null;  // resolves the waiting prompt
    this.asked = 0;
    this.finished = false;
    this.error = null;
    this.events = [];
    this.eventCount = 0;
    this.settled = null;  // resolves when the game shows its next prompt or ends
    this.game = new WebGame(this, saves, seed);
    this.ready = this.untilSettled();
    this.done = this.run();
  }

  async run() {
    try {
      await this.game.run();
    } catch (e) {
      if (!(e instanceof Quit)) {  // show it rather than hang the page
        this.write(`[error] ${e.constructor.name}: ${e.message}`);
        this.error = e.message;
        console.error(e);
      }
    }
    this.finished = true;
    this.prompt = null;
    this.settle();
  }

  untilSettled() {
    return new Promise((resolve) => { this.settled = resolve; });
  }

  settle() {
    const s = this.settled;
    this.settled = null;
    if (s) s();
  }

  // --- called by the game
  write(text) {
    this.pages[this.pages.length - 1].push(...String(text).split("\n"));
  }

  event(kind, data) {
    this.eventCount += 1;
    this.events.push({ id: this.eventCount, kind, ...data });
    this.events.splice(0, Math.max(0, this.events.length - MAX_EVENTS));
  }

  wait(prompt) {
    return new Promise((resolve) => {
      this.prompt = prompt;
      this.asked += 1;
      this.reply = resolve;
      this.settle();
    });
  }

  ask(title, options, style = "popup") {
    return this.wait({ type: "menu", title, options: [...options], style });
  }

  askScreen(kind, data) {
    return this.wait({ type: "screen", kind, data });
  }

  // --- called by the page
  async answer(kind, value) {
    if (this.prompt === null || this.prompt.type !== kind) throw new Error(`the game isn't waiting for a ${kind}`);
    if (kind === "menu" && !(Number.isInteger(value) && value >= 0 && value < this.prompt.options.length)) {
      throw new Error("no such choice");
    }
    const last = this.pages[this.pages.length - 1];
    if (last.some((l) => l.trim())) {
      this.pages.push([]);
      this.pages.splice(0, Math.max(0, this.pages.length - MAX_PAGES));
    }
    const reply = this.reply;
    this.prompt = null;
    this.reply = null;
    const next = this.untilSettled();
    reply(value);
    await next;
  }

  choose(index) { return this.answer("menu", index); }

  act(action) {
    if (!action || typeof action !== "object" || !action.do) throw new Error("an action needs a 'do'");
    return this.answer("screen", { ...action });
  }

  page(i) {
    const p = this.pages.at(i);
    if (p === undefined) throw new Error("no such page");
    return [...p];
  }

  snapshot() {
    const p = this.prompt || {};
    const menu = p.type === "menu" ? p : null;
    const screen = p.type === "screen" ? p : null;
    const trimmed = (lines) => {
      const out = [...lines];
      while (out.length && !out[0].trim()) out.shift();
      return out;
    };
    // A deep copy, so the page never holds live game objects.
    return JSON.parse(JSON.stringify({
      page: trimmed(this.pages[this.pages.length - 1]),
      page_count: this.pages.length,
      recent: this.pages.slice(-1 - RECENT, -1).map(trimmed),
      prompt: menu ? { title: menu.title, options: menu.options, style: menu.style } : { title: "", options: [], style: "screen" },
      screen: screen ? { kind: screen.kind, data: screen.data } : null,
      forecast: this.game.forecast,
      events: this.events,
      finished: this.finished,
      error: this.error,
      sidebar: this.game.state ? views.sidebar(this.game) : null,
    }));
  }
}

/** Answers the page's requests the way the Python server did:
 * GET /api/state, /api/page?i=N; POST /api/choose, /api/act, /api/restart. */
export class App {
  constructor(saves = null, seed = null) {
    this.saves = saves;
    this.seed = seed;
    this.runner = new Runner(saves, seed);
  }

  async request(path, body) {
    const url = new URL(path, "http://game/");
    await this.runner.ready;
    try {
      if (url.pathname === "/api/state") return this.runner.snapshot();
      if (url.pathname === "/api/page") return { page: this.runner.page(Number(url.searchParams.get("i") ?? -1)) };
      if (url.pathname === "/api/choose") {
        await this.runner.choose(Number(body.index));
        return this.runner.snapshot();
      }
      if (url.pathname === "/api/act") {
        await this.runner.act(body.action);
        return this.runner.snapshot();
      }
      if (url.pathname === "/api/restart") {
        this.runner = new Runner(this.saves, this.seed);
        await this.runner.ready;
        return this.runner.snapshot();
      }
    } catch (e) {
      if (!isRefusal(e)) throw e;
      return { error: e.message };
    }
    return { error: "not found" };
  }
}
