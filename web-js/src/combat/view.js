// Text rendering for combat: forecasts (as text and as data), status lines and the queue.

import { formatChance, formatPercent, formatValue, renderBox, uncertainty } from "../forecast.js";
import { g, round, title } from "../py.js";
import { ENEMY } from "./battle.js";

// Notch words, 1-5: how hard a hit lands, and how hard it shakes the target.
export const POWER_WORDS = ["None", "Light", "Moderate", "Heavy", "Severe", "Massive"];
export const STAGGER_WORDS = ["None", "Nudge", "Light", "Solid", "Heavy", "Crushing"];

export const notches = (n) => "●".repeat(n) + "○".repeat(5 - n);
export const notchText = (label, n, words) => `${label} ${notches(n)} ${words[Math.max(0, Math.min(5, n))]}`;

export function band(fraction, words = ["Low", "Mid", "High"]) {
  return fraction < 1 / 3 ? words[0] : fraction < 2 / 3 ? words[1] : words[2];
}

function setup(b, actor, action) {
  const p = b.profile(actor, action);
  const t = action.target;
  const exact = t === null || t.side !== ENEMY || b.scanned(t);
  const u = exact ? 0.0 : uncertainty(actor.level("analysis"));
  const off = t && t.offsets ? (stat) => t.offsets.get(stat) : () => 0.5;
  return { p, t, exact, u, off };
}

function costs(p) {
  const cost = [];
  if (p.cost_stamina) cost.push(`${round(p.cost_stamina)} SP`);
  if (p.cost_mana) cost.push(`${round(p.cost_mana)} MP`);
  return cost;
}

/** The forecast shows only what this action can do, never the enemy's move. */
export function forecastLines(b, actor, action) {
  const { p, t, exact, u, off } = setup(b, actor, action);
  const head = `FORECAST: ${p.name}` + (t ? ` → ${t.name}` : "");
  const lines = [];
  if (p.kind === "physical" || p.kind === "spell") {
    lines.push(`DMG ${formatValue(p.damage, u, off("damage"))}   HIT ${formatChance(p.hit_chance, u, false, off("hit"))}`);
    const stagger = exact && t.side === ENEMY ? `+${round(p.stagger_amount)}` : t.side === ENEMY ? "+?" : "—";
    lines.push(`CRIT ${formatPercent(p.crit)}   STAGGER ${stagger}`);
    lines.push(notchText("POWER", p.power, POWER_WORDS) + "   " + notchText("STAGGER", p.stagger, STAGGER_WORDS));
    if (exact && p.element_mult !== 1.0) {
      const word = p.element_mult > 1 ? "WEAKNESS" : p.element_mult ? "RESISTED" : "IMMUNE";
      lines.push(`${word} ×${g(p.element_mult)} (${p.element})`);
    }
    if (p.status) lines.push(`STATUS ${title(p.status)} ${formatChance(p.status_chance, u, false, off("status"))}`);
    if (p.block_chance) lines.push(`BLOCK ${formatPercent(p.block_chance)} (shield)`);
    if (p.follow !== null) {
      const f = p.follow;
      lines.push(`+ OFF-HAND DMG ${formatValue(f.damage, u, off("damage"))}   HIT ${formatChance(f.hit_chance, u, false, off("hit"))}`);
    }
  } else if (p.kind === "cure") {
    lines.push("CURES " + p.cures.filter((s) => s in t.statuses).map(title).join(", "));
  } else if (p.kind === "heal") {
    lines.push(`HEAL ${round(p.heal)}`);
  } else if (p.kind === "revive") {
    lines.push(`REVIVE with ${round(p.heal)} HP`);
  } else if (p.kind === "scan" || p.kind === "item") {
    lines.push("Always works");
  } else if (p.kind === "check") {
    lines.push(`SUCCESS ${formatPercent(p.hit_chance)}`);
    lines.push("ON FAIL turn spent");
  }
  const cost = costs(p);
  if (cost.length) lines.push("COST " + cost.join(" "));
  return [head, lines];
}

/** The forecast as data, for interfaces that draw it themselves. */
export function forecastInfo(b, actor, action) {
  const { p, t, exact, u, off } = setup(b, actor, action);
  const out = { name: p.name, kind: p.kind, actor: actor.name, target: t ? t.name : null, exact, rows: [] };
  const rows = out.rows;
  if (p.kind === "physical" || p.kind === "spell") {
    rows.push(["Damage", formatValue(p.damage, u, off("damage"))]);
    rows.push(["Hit", formatChance(p.hit_chance, u, false, off("hit"))]);
    rows.push(["Crit", formatPercent(p.crit)]);
    out.power = { n: p.power, word: POWER_WORDS[p.power] };
    const stg = { n: p.stagger, word: STAGGER_WORDS[p.stagger] };
    if (t !== null && t.side === ENEMY && t.stagger_max) {
      if (exact) {
        stg.now = (100 * t.stagger) / t.stagger_max;
        stg.adds = (100 * p.stagger_amount) / t.stagger_max;
        stg.amount = round(p.stagger_amount);
      }
      stg.breaks = exact && t.stagger + p.stagger_amount >= t.stagger_max;
    }
    out.stagger = stg;
    if (exact && p.element_mult !== 1.0) {
      const word = p.element_mult > 1 ? "Weakness" : p.element_mult ? "Resisted" : "Immune";
      rows.push([word, `×${g(p.element_mult)} ${p.element || ""}`.trim()]);
    }
    if (p.status) rows.push(["Status", `${title(p.status)} ${formatChance(p.status_chance, u, false, off("status"))}`]);
    if (p.block_chance) rows.push(["Block", `${formatPercent(p.block_chance)} (shield)`]);
    if (p.follow !== null) {
      const f = p.follow;
      rows.push(["Off-hand", `${formatValue(f.damage, u, off("damage"))} dmg · hit ${formatChance(f.hit_chance, u, false, off("hit"))}`]);
    }
  } else if (p.kind === "cure") {
    rows.push(["Cures", p.cures.filter((s) => s in t.statuses).map(title).join(", ")]);
  } else if (p.kind === "heal") {
    rows.push(["Heals", `${round(p.heal)} HP`]);
  } else if (p.kind === "revive") {
    rows.push(["Revives", `with ${round(p.heal)} HP`]);
  } else if (p.kind === "scan") {
    rows.push(["Success", "Always works"]);
    rows.push(["Reveals", "more the higher your Scan level"]);
  } else if (p.kind === "check") {
    rows.push(["Success", formatPercent(p.hit_chance)]);
    rows.push(["On fail", "turn spent"]);
  } else if (p.kind === "item") {
    rows.push(["Success", "Always works"]);
  }
  const cost = costs(p);
  if (cost.length) rows.push(["Cost", cost.join(" ")]);
  return out;
}

export function renderForecast(b, actor, action) {
  const [head, lines] = forecastLines(b, actor, action);
  return renderBox(head, lines).join("\n");
}

export function statusLine(b, c) {
  const flags = Object.keys(c.statuses).map((s) => s.toUpperCase());
  if (c.side === ENEMY) {
    if (c.fled) return `${c.name}: fled`;
    if (c.down) return `${c.name}: defeated`;
    let hp, bar;
    if (b.scanned(c)) {
      hp = `HP ${round(c.hp)}/${round(c.max_hp)}`;
      bar = `STAGGER ${round(c.stagger)}/${round(c.stagger_max)}`;
    } else {
      hp = band(c.hp_fraction, ["Critical", "Wounded", "Healthy"]);
      bar = `STAGGER ${band(c.stagger / c.stagger_max)}`;
    }
    if (c.staggered) flags.push("STAGGERED");
    if (c.pressured) flags.push("PRESSURED");
    return `${c.name}: ${hp}  ${bar}  ${flags.join(" ")}`.trimEnd();
  }
  if (c.down) return `${c.name}: DOWN`;
  return `${c.name}: HP ${round(c.hp)}/${round(c.max_hp)}  SP ${round(c.stamina)}/${round(c.max_stamina)}  MP ${round(c.mana)}/${round(c.max_mana)}  ${flags.join(" ")}`.trimEnd();
}

export const queueLine = (b, n = 6) => "NEXT: " + b.queuePreview(n).map((c) => c.name).join(" → ");
