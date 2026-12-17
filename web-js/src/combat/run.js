// Drives one battle to its end through menus. Menus may be async (the browser
// waits for a click), so this is async too; a plain function works as well.

import * as tactics from "./tactics.js";
import { maxBy, minBy } from "./battle.js";
import { queueLine, renderForecast, statusLine } from "./view.js";
import { capitalize } from "../py.js";

/** A simple party policy: revive, heal the wounded, else hit the weakest foe. */
export function autoChoice(b, opts) {
  const actor = b.current;
  const revive = opts.filter((o) => o.kind === "move" && o.move === "raise");
  if (revive.length) return revive[0];
  const hurt = opts.filter((o) => o.kind === "move" && o.move === "mend" && o.target.hp_fraction < 0.4);
  if (hurt.length) return minBy(hurt, (o) => o.target.hp_fraction);
  const atk = opts.filter((o) => (o.kind === "attack" || o.kind === "move") && o.target.side === "enemy");
  return maxBy(atk, (o) => (b.profile(actor, o).damage * b.profile(actor, o).hit_chance) / Math.max(1.0, o.target.hp));
}

/**
 * @param menu      async (title, options) => 0-based choice; null = auto policy for everyone
 * @param write     (line) => void
 * @param forecast  (battle, actor, action) => void, to show the forecast instead of text
 */
export async function runBattle(b, { auto = false, write = () => {}, menu = null, forecast = null } = {}) {
  let shown = 0;
  for (;;) {
    const actor = b.advance();
    for (const line of b.log.slice(shown)) write(line);
    shown = b.log.length;
    if (actor === null) break;
    if (menu === null) {  // no interface to draw them: print the status lines
      write("");
      for (const c of [...b.party, ...b.enemies]) write("  " + statusLine(b, c));
      write(queueLine(b));
    }
    const opts = b.options(actor);
    if (auto || menu === null) {
      const choice = autoChoice(b, opts);
      write(`${actor.name}: ${choice.label()}`);
      b.act(choice);
      continue;
    }
    if (actor.ch.tactic !== "manual") {  // the companion acts on its own
      const choice = tactics.choose(b, actor, actor.ch.tactic);
      write(`${actor.name} (${capitalize(actor.ch.tactic)}): ${choice.label()}`);
      b.act(choice);
      continue;
    }
    // Two steps: the action, then (if there's a choice) its target.
    const groups = new Map();
    for (const o of opts) {
      const k = o.label().split(" → ")[0];
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(o);
    }
    const verbs = [...groups.keys()];
    for (;;) {
      const group = groups.get(verbs[await menu(`${actor.name}'s turn.`, verbs)]);
      let o = group[0];
      if (group.length > 1) {
        const t = await menu("On whom?", [...group.map((x) => x.target.name), "Back"]);
        if (t === group.length) continue;
        o = group[t];
      }
      if (forecast) forecast(b, actor, o);
      else write(renderForecast(b, actor, o));
      if ((await menu("Commit?", ["Commit", "Back"])) === 0) {
        write(`${actor.name}: ${o.label()}`);
        b.act(o);
        break;
      }
    }
  }
  return b.outcome;
}
