// The calendar: four slots a day, sleeping, one portal a day, and rent.
//
// A job shift, a crafting session, time together, or a portal trip (or rank
// trial) uses a slot; shopping and Association business take no time.
// Sleeping starts the next day, restores everyone, and is when the calendar moves.
//
// Rent (config economy): charged on the 1st and paid automatically if the money
// is there, in full only. Otherwise there is a notice and time until the 5th;
// after that a late fee is added. Two unpaid months bring an eviction notice,
// and 30 days later the party is forced to move out.

import { defaultConfig } from "../data.js";
import { round, sum } from "../py.js";
import { BASE, PORTAL } from "./state.js";
import * as base from "./base.js";

export const LATE = "Late";  // every slot used; only sleep is left

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const cfgOf = (config) => config || defaultConfig();

// Dates are ISO strings ("2026-04-06"), handled in UTC so time zones never shift them.
export function parseDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}
export const isoDate = (dt) => dt.toISOString().slice(0, 10);
export function addDays(iso, n) {
  const dt = parseDate(iso);
  dt.setUTCDate(dt.getUTCDate() + n);
  return isoDate(dt);
}

export const today = (state) => parseDate(state.date);

export function slotName(state, config = null) {
  const slots = cfgOf(config).calendar.slots;
  return state.slot < slots.length ? slots[state.slot] : LATE;
}

/** e.g. "Mon 6 Apr 2026, Morning". */
export function describe(state, config = null) {
  const d = today(state);
  return `${DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${slotName(state, config)}`;
}

export function slotsLeft(state, config = null) {
  return Math.max(0, cfgOf(config).calendar.slots.length - state.slot);
}

/** Is a place keeping `hoursKey` hours (e.g. "shop_slots") open right now? */
export function openNow(state, hoursKey, config = null) {
  return cfgOf(config).calendar[hoursKey].includes(slotName(state, config));
}

/** Use up the current slot. Throws if the day has none left. */
export function spendSlot(state, what = "that", config = null) {
  if (slotsLeft(state, config) <= 0) throw new Error(`it's too late for ${what}; sleep first`);
  state.slot += 1;
}

/** One portal entry (or rank trial) per day, while the Association is open. */
export function authorizePortal(state, config = null) {
  if (state.portal_today) throw new Error("you've already used today's portal entry");
  if (!openNow(state, "association_slots", config)) {
    throw new Error(`the Association doesn't authorize entries in the ${slotName(state, config)}`);
  }
  spendSlot(state, "a portal", config);
  state.portal_today = true;
}

// --- sleeping and the next day
/** End the day: everyone is restored, base biomes regrow, then the calendar
 * moves to the next Morning and rent and rank notices come due. */
export function sleep(state, config = null) {
  if ([PORTAL, BASE].includes(state.location.where)) throw new Error("you can't sleep inside a portal or the base");
  for (const ch of state.roster) {
    ch.hp = ch.mana = null;  // null = full
    ch.down = false;
    for (const k of Object.keys(ch.conditions)) delete ch.conditions[k];
  }
  state.date = addDays(state.date, 1);
  state.slot = 0;
  state.portal_today = false;
  base.regrow(state, 1, config);  // biomes grow back overnight
  return ["You sleep. HP and Mana restored. [placeholder]", ...rentEvents(state, config), ...rankNotice(state, config)];
}

/** Sleep `days` times (handy for tests and skipping ahead). */
export function passDays(state, days, config = null) {
  const log = [];
  for (let i = 0; i < days; i++) log.push(...sleep(state, config));
  return log;
}

// --- rent
export function rentEvents(state, config = null) {
  const e = cfgOf(config).economy;
  const r = state.rent;
  const d = today(state);
  const log = [];
  if (!r.housed) return log;
  if (d.getUTCDate() === e.rent_day) {
    r.owed += e.rent;
    r.unpaid_months += 1;
    if (state.money >= r.owed) {
      log.push(`Rent paid automatically: ${r.owed}.`);
      pay(state);
    } else {
      log.push(`Rent of ${e.rent} is due (owed: ${r.owed}). Pay by the ${ordinal(e.grace_until_day)} to avoid a late fee.`);
      if (r.unpaid_months >= e.eviction_after_months && r.eviction_on === null) {
        r.eviction_on = addDays(state.date, e.eviction_notice_days);
        log.push(`EVICTION NOTICE: pay everything you owe by ${r.eviction_on} or you must move out. [placeholder]`);
      }
    }
  }
  const month = state.date.slice(0, 7);
  if (d.getUTCDate() === e.grace_until_day + 1 && r.owed > 0 && r.late_fee_month !== month && r.unpaid_months > 0) {
    const fee = round(e.late_fee * e.rent);
    r.owed += fee;
    r.late_fee_month = month;
    log.push(`Rent is late: a fee of ${fee} was added (owed: ${r.owed}).`);
  }
  if (r.eviction_on !== null && state.date >= r.eviction_on) {
    r.housed = false;
    r.owed = 0; r.unpaid_months = 0; r.eviction_on = null;
    log.push("You are forced to move out. [placeholder]");
  }
  return log;
}

/** Pay everything owed, or nothing: rent can't be partly paid. */
export function pay(state) {
  const r = state.rent;
  if (r.owed <= 0) throw new Error("you don't owe any rent");
  if (state.money < r.owed) throw new Error(`you need ${r.owed} to pay the rent in full`);
  const paid = r.owed;
  state.money -= paid;
  r.owed = 0; r.unpaid_months = 0; r.eviction_on = null;
  return paid;
}

/** After an eviction: rent a new place, paying the first month up front. */
export function rentHome(state, config = null) {
  const e = cfgOf(config).economy;
  if (state.rent.housed) throw new Error("you already have a home");
  if (state.money < e.rent) throw new Error(`you need ${e.rent} for the first month`);
  state.money -= e.rent;
  state.rent.housed = true;
  return e.rent;
}

export function ordinal(n) {
  const suffix = (n % 100 >= 10 && n % 100 <= 20) ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return `${n}${suffix}`;
}

// --- rank
export function nextRank(state, config = null) {
  const order = cfgOf(config).ranks.order;
  const i = order.indexOf(state.rank);
  return i + 1 < order.length ? order[i + 1] : null;
}

export function attributeTotal(state) {
  return sum(Object.values(state.protagonist.attributes()));
}

/** Eligibility for the next rank's trial: total attributes (all six). */
export function eligible(state, config = null) {
  const nxt = nextRank(state, config);
  return nxt !== null && attributeTotal(state) >= cfgOf(config).ranks.eligible[nxt];
}

/** The game says once when the protagonist becomes eligible for a trial. */
export function rankNotice(state, config = null) {
  const nxt = nextRank(state, config);
  const flag = `eligible:${nxt}`;
  if (nxt && eligible(state, config) && !state.flags.has(flag)) {
    state.flags.add(flag);
    return [`The Association: you are eligible for the ${nxt}-rank trial.`];
  }
  return [];
}
