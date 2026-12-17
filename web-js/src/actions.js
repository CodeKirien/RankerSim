// Layer 1: action data. Every menu action carries tags for the skill system.

import { data } from "./data.js";
import { Forecast, revealDiscount, revealLevel } from "./forecast.js";

export class ActionDef {
  constructor(d) {
    Object.assign(this, { on_fail: [], requires_item: null, graded: false, reveal: {} }, d);
    this.tags = [...d.tags];
    this.on_fail = [...(d.on_fail || [])];
    Object.freeze(this);
  }
}

export function loadActions(list = null) {
  return Object.fromEntries((list || data("actions")).map((d) => [d.id, new ActionDef(d)]));
}

let cache = null;
export function defaultActions() {
  return cache || (cache = loadActions());
}

/** Item-gated actions need the tool; child skills must exist first. */
export function canAttempt(ch, action) {
  if (action.requires_item && ch.items.get(action.requires_item) <= 0) return false;
  const kind = ch.book.get(action.skill).kind;
  return kind !== "child" || ch.has(action.skill);
}

/** ??% until the reveal skill is high enough. */
export function isHidden(ch, action, targetTier = null) {
  if (!Object.keys(action.reveal).length) return false;
  let level = action.reveal.level ?? null;
  if (level === null) level = revealLevel(targetTier || "common");
  const attrs = ch.attributes();
  const bonus = (x) => ch.resolver.attributeBonus(x);
  level = revealDiscount(level, bonus(attrs.INT), bonus(attrs.WIS));
  return ch.level(action.reveal.skill) < level;
}

export function forecast(ch, action, difficulty, { target = "", modifiers = null, targetTier = null } = {}) {
  const a = ch.resolver.assess(ch.check(action.skill, difficulty, modifiers));
  return new Forecast(action.name, a, {
    target, on_fail: [...action.on_fail], graded: action.graded, show_crit: action.graded,
    hidden: isHidden(ch, action, targetTier),
  });
}

export function perform(ch, action, difficulty, { modifiers = null, states = [], rng = null } = {}) {
  if (!canAttempt(ch, action)) throw new Error(`cannot attempt ${action.id}`);
  return ch.attempt(action.skill, difficulty, { tags: action.tags, modifiers, states, rng });
}
