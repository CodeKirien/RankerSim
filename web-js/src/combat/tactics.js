// Companion tactics: optional settings that let a companion pick its own actions
// (the player still controls anyone set to manual).
//   assault   best expected damage against whoever is closest to falling
//   support   revive, heal the most hurt ally (below half HP), cure; else free attacks
//   conserve  free actions only; spends Mana and items only to revive someone

import { ENEMY, maxBy, minBy } from "./battle.js";
import { items, moves } from "./data.js";

const HEAL_BELOW = 0.5;

/** Expected damage as a share of the target's remaining HP. */
function value(b, actor, o) {
  const p = b.profile(actor, o);
  return (p.damage * p.hit_chance) / 100 / Math.max(1.0, o.target.hp);
}

function free(b, actor, o) {
  const p = b.profile(actor, o);
  return !(p.cost_stamina || p.cost_mana) && o.kind !== "throw";
}

function attacks(b, actor, opts, freeOnly) {
  let out = opts.filter((o) => ["attack", "move", "bash", "throw"].includes(o.kind)
    && o.target !== null && o.target.side === ENEMY && (o.kind !== "move" || moves()[o.move].offensive));
  if (freeOnly) out = out.filter((o) => free(b, actor, o));
  return out;
}

function revives(opts, spellsOnly = false) {
  const out = opts.filter((o) => o.kind === "move" && moves()[o.move].kind === "revive");
  if (!spellsOnly) out.push(...opts.filter((o) => o.kind === "item" && items()[o.item].revive));
  return out;
}

export function choose(b, actor, tactic) {
  const opts = b.options(actor);
  if (tactic === "support" || tactic === "conserve") {
    const r = revives(opts, false);
    if (r.length) return r[0];
  }
  if (tactic === "support") {
    const heals = opts.filter((o) => o.kind === "move" && moves()[o.move].kind === "heal" && o.target.hp_fraction < HEAL_BELOW);
    if (heals.length) return minBy(heals, (o) => [o.target.hp_fraction, -b.profile(actor, o).heal]);
    const cures = opts.filter((o) => o.kind === "move" && moves()[o.move].kind === "cure");
    cures.push(...opts.filter((o) => o.kind === "item" && items()[o.item].cure.length));
    if (cures.length) return cures[0];
  }
  let list = attacks(b, actor, opts, tactic !== "assault");
  if (!list.length) {
    list = attacks(b, actor, opts, false);
    if (!list.length) list = opts;
  }
  return maxBy(list, (o) => (o.target !== null && o.target.side === ENEMY ? value(b, actor, o) : -1.0));
}
