// Layer 1: forecasts, Analysis uncertainty ranges, and text boxes. A forecast is
// built from a resolution Assessment, so it always shows the true odds; Analysis
// only changes how precisely the player sees them.

import { defaultConfig } from "./data.js";
import { Random } from "./rng.js";

const cfgOf = (config) => (config || defaultConfig()).forecast;

/** U = max(0, 25 - Analysis / 4). Exact numbers at Analysis 100. */
export function uncertainty(analysis, config = null) {
  const c = cfgOf(config);
  return Math.max(0.0, c.uncertainty_base - analysis / c.uncertainty_analysis_divisor);
}

/** Where the true value sits inside a forecast range, fixed per enemy instance. */
export class RangeOffsets {
  constructor(rng = null) {
    this.rng = rng || new Random();
    this.offsets = new Map();
  }
  get(stat) {
    if (!this.offsets.has(stat)) this.offsets.set(stat, this.rng.random());
    return this.offsets.get(stat);
  }
}

export const CENTERED = 0.5;

export function chanceRange(chance, u, offset = CENTERED) {
  const low = chance - 2 * u * offset;
  return [Math.max(0.0, low), Math.min(100.0, low + 2 * u)];
}

export function valueRange(value, u, offset = CENTERED) {
  const low = value * (1 - (2 * u * offset) / 100.0);
  return [low, low + (value * 2 * u) / 100.0];
}

const rnd = (x) => Math.floor(x + 0.5);

/** Honest rounding: never show 0% or 100% unless it truly is. */
export function formatPercent(p) {
  if (p <= 0) return "0%";
  if (p >= 100) return "100%";
  if (p < 1) return "<1%";
  if (p > 99) return ">99%";
  return `${rnd(p)}%`;
}

export function formatChance(p, u = 0.0, hidden = false, offset = CENTERED) {
  if (hidden) return "??%";
  if (u <= 0) return formatPercent(p);
  const [lo, hi] = chanceRange(p, u, offset);
  return `${rnd(lo)}–${rnd(hi)}%`;
}

export function formatValue(v, u = 0.0, offset = CENTERED) {
  if (u <= 0) return String(rnd(v));
  const [lo, hi] = valueRange(v, u, offset);
  return `${rnd(lo)}–${rnd(hi)}`;
}

export function revealLevel(tier, config = null) {
  return cfgOf(config).reveal_by_tier[tier];
}

/** INT and WIS lower a reveal level a little, capped at a share of the level. */
export function revealDiscount(level, bInt, bWis, config = null) {
  const c = cfgOf(config);
  const cut = (bInt + bWis) / c.reveal_attribute_divisor;
  return level - Math.min(cut, c.reveal_attribute_cap * level);
}

/** A text box `width` characters wide with the title in the top border. */
export function renderBox(title, lines, width = null, config = null) {
  const w = width || cfgOf(config).box_width;
  const inner = w - 4;
  const head = `─ ${title} `.slice(0, w - 2);
  const out = ["┌" + head + "─".repeat(Math.max(0, w - 2 - head.length)) + "┐"];
  for (let line of lines) {
    if (line.length > inner) line = line.slice(0, inner - 1) + "…";
    out.push("│ " + line.padEnd(inner) + " │");
  }
  out.push("└" + "─".repeat(w - 2) + "┘");
  return out;
}

/** A non-combat forecast: SUCCESS, optional QUALITY and CRIT, ON FAIL. */
export class Forecast {
  constructor(title, assessment, { target = "", on_fail = [], graded = false, show_crit = false,
    hidden = false, uncertainty = 0.0, offset = CENTERED } = {}) {
    Object.assign(this, { title, assessment, target, on_fail, graded, show_crit, hidden, uncertainty, offset });
  }

  get skipped() { return this.assessment.automatic; }

  lines() {
    const a = this.assessment;
    const out = this.target ? [this.target] : [];
    out.push(`SUCCESS ${formatChance(a.true_chance, this.uncertainty, this.hidden, this.offset)}`);
    if (this.graded && !this.hidden) out.push(`QUALITY ${a.quality}`);
    if (this.show_crit && !this.hidden) out.push(`CRIT    ${formatPercent(a.crit_success_rate)}`);
    if (this.on_fail.length) out.push("ON FAIL " + this.on_fail.join(" · "));
    return out;
  }

  render(config = null) {
    return renderBox(this.title.toUpperCase(), this.lines(), null, config).join("\n");
  }
}
