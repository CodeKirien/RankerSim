// Equipment: moving gear between the shared bag and a character's slots.
// Each character has three slots: weapon, off-hand and armor. Equipping takes
// no time. Gear a character holds counts as theirs for skill unlocks.

import { items, offhandProblem, resolveItem } from "../combat/data.js";
import { g, round, title } from "../py.js";

export const SLOTS = ["weapon", "offhand", "armor"];
export const SLOT_NAMES = { weapon: "Main hand", offhand: "Off hand", armor: "Armor" };

// Bag categories (the inventory screen's tabs), by item slot.
export const CATEGORIES = {
  weapon: "weapons", shield: "armor", armor: "armor", thrown: "consumables",
  consumable: "consumables", material: "materials", tool: "key", core: "key",
};

export const category = (item) => CATEGORIES[item.slot] ?? "materials";

/** Which equipment slots an item can go in. */
export function slotsFor(item) {
  if (item.slot === "weapon") return item.style === "one_handed" ? ["weapon", "offhand"] : ["weapon"];
  if (item.slot === "shield") return ["offhand"];
  if (item.slot === "armor") return ["armor"];
  return [];
}

export function twoHanded(item) {
  return item !== null && item !== undefined && item.slot === "weapon" && item.style !== "one_handed" && !item.implement;
}

function member(state, i) {
  if (!(Number.isInteger(i) && i >= 0 && i < state.party.length)) throw new Error("no such party member");
  return state.party[i];
}

/** Put whatever is in `slot` back in the bag. Returns its id. */
function takeOff(state, ch, slot) {
  const current = ch.equipment[slot] ?? null;
  if (current === null) return null;
  const itemId = typeof current === "object" ? current.id : current;
  ch.equipment[slot] = null;
  state.inventory.add(itemId, 1);
  if (ch.items.get(itemId) > 0) ch.items.add(itemId, -1);
  return itemId;
}

/** Equip an item from the bag. What it replaces goes back in the bag; a
 * two-handed weapon also clears the off hand. Returns what happened. */
export function equip(state, memberIndex, itemId, slot = null) {
  const ch = member(state, memberIndex);
  if (state.inventory.get(itemId) <= 0) throw new Error("that isn't in the bag");
  const it = items()[itemId];
  const allowed = slotsFor(it);
  if (!allowed.length) throw new Error(`${it.name} can't be equipped`);
  slot = slot || allowed[0];
  if (!allowed.includes(slot)) throw new Error(`${it.name} can't go in the ${(SLOT_NAMES[slot] ?? slot).toLowerCase()} slot`);
  const log = [];
  if (slot === "offhand") {
    const problem = offhandProblem(ch.equipment.weapon ?? null, it);
    if (problem) throw new Error(problem);
  }
  const old = takeOff(state, ch, slot);
  if (old) log.push(`${ch.name} puts away ${items()[old].name}.`);
  if (slot === "weapon" && offhandProblem(it, ch.equipment.offhand ?? null)) {
    const off = takeOff(state, ch, "offhand");
    log.push(`${ch.name} puts away ${items()[off].name} (needs both hands).`);
  }
  state.inventory.add(itemId, -1);
  ch.equipment[slot] = itemId;
  log.push(`${ch.name} equips ${it.name}.`);
  for (const skillId of ch.giveItem(itemId)) log.push(`${ch.name} learns ${ch.definition(skillId).name}!`);
  return log;
}

export function unequip(state, memberIndex, slot) {
  const ch = member(state, memberIndex);
  if (!SLOTS.includes(slot)) throw new Error("no such slot");
  const old = takeOff(state, ch, slot);
  if (old === null) throw new Error("that slot is empty");
  return [`${ch.name} puts away ${items()[old].name}.`];
}

export const equipped = (ch, slot) => resolveItem(ch.equipment[slot] ?? null);

/** Short stat lines for an item, for tooltips and the detail panel. */
export function describe(it) {
  const out = [];
  if (it.slot === "weapon") {
    const kind = twoHanded(it) ? "Two-handed" : it.style === "one_handed" ? "One-handed"
      : title((it.style || "").replaceAll("_", " "));
    out.push(`${kind} ${(it.skill || "weapon").replaceAll("_", " ")}` + (it.implement ? " · implement" : ""));
    out.push(`Might ${g(it.might)} · Accuracy ${g(it.accuracy)} · Crit ${g(it.crit)}%`);
    out.push(`Weight ${it.weight_class}`);
  } else if (it.slot === "armor" || it.slot === "shield") {
    if (it.rating) out.push(`Armor rating ${g(it.rating)}`);
    if (it.block) out.push(`Block ${g(it.block)}%`);
    if (it.skill) out.push(`Trains ${it.skill.replaceAll("_", " ")}`);
    if (it.weight) out.push(`Weight ${g(it.weight)}`);
  } else if (it.slot === "thrown") {
    out.push(`Thrown · Might ${g(it.might)}` + (it.element ? ` · ${it.element}` : ""));
    out.push(it.recoverable ? "Picked up again after a won fight" : "Used up");
  } else if (it.slot === "consumable") {
    if (it.heal) out.push(`Restores ${g(it.heal)} HP`);
    if (it.mana) out.push(`Restores ${g(it.mana)} Mana`);
    if (it.revive) out.push(`Revives with ${round(it.revive * 100)}% HP`);
    if (it.cure && it.cure.length) out.push("Cures " + it.cure.map(title).join(", "));
  } else if (it.slot === "tool") {
    out.push("Tool: lets whoever holds it learn a craft");
  } else if (it.slot === "core") {
    out.push("A portal core");
  } else {
    out.push("Crafting material");
  }
  return out;
}
