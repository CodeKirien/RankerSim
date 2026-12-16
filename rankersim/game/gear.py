"""Equipment: moving gear between the shared bag and a character's slots.

Each character has three slots: weapon, off-hand (a shield or a second
one-handed weapon) and armor. The bag (GameState.inventory) is shared by the
whole party. Equipping takes no time. Gear a character holds counts as theirs
for skill unlocks (Character.items), so equipping can teach a new skill.
"""

from __future__ import annotations

from ..combat.data import Item, items, offhand_problem, resolve_item
from .state import GameState

SLOTS = ("weapon", "offhand", "armor")
SLOT_NAMES = {"weapon": "Main hand", "offhand": "Off hand", "armor": "Armor"}

# Bag categories (the inventory screen's tabs), by item slot.
CATEGORIES = {
    "weapon": "weapons", "shield": "armor", "armor": "armor", "thrown": "consumables",
    "consumable": "consumables", "material": "materials", "tool": "key", "core": "key",
}


def category(item: Item) -> str:
    return CATEGORIES.get(item.slot, "materials")


def slots_for(item: Item) -> tuple[str, ...]:
    """Which equipment slots an item can go in."""
    if item.slot == "weapon":
        return ("weapon", "offhand") if item.style == "one_handed" else ("weapon",)
    if item.slot == "shield":
        return ("offhand",)
    if item.slot == "armor":
        return ("armor",)
    return ()


def two_handed(item: Item | None) -> bool:
    return item is not None and item.slot == "weapon" and item.style != "one_handed" \
        and not item.implement


def _member(state: GameState, member: int):
    if not 0 <= member < len(state.party):
        raise ValueError("no such party member")
    return state.party[member]


def _take_off(state: GameState, ch, slot: str) -> str | None:
    """Put whatever is in `slot` back in the bag. Returns its id."""
    current = ch.equipment.get(slot)
    if current is None:
        return None
    item_id = getattr(current, "id", current)
    ch.equipment[slot] = None
    state.inventory[item_id] += 1
    if ch.items[item_id] > 0:
        ch.items[item_id] -= 1
    return item_id


def equip(state: GameState, member: int, item_id: str, slot: str | None = None) -> list[str]:
    """Equip an item from the bag. Whatever it replaces goes back in the bag; a
    two-handed weapon also clears the off hand. Returns what happened."""
    ch = _member(state, member)
    if state.inventory[item_id] <= 0:
        raise ValueError("that isn't in the bag")
    it = items()[item_id]
    allowed = slots_for(it)
    if not allowed:
        raise ValueError(f"{it.name} can't be equipped")
    slot = slot or allowed[0]
    if slot not in allowed:
        raise ValueError(f"{it.name} can't go in the {SLOT_NAMES.get(slot, slot).lower()} slot")
    log: list[str] = []
    if slot == "offhand":
        problem = offhand_problem(ch.equipment.get("weapon"), it)
        if problem:
            raise ValueError(problem)
    old = _take_off(state, ch, slot)
    if old:
        log.append(f"{ch.name} puts away {items()[old].name}.")
    if slot == "weapon" and offhand_problem(it, ch.equipment.get("offhand")):
        off = _take_off(state, ch, "offhand")
        log.append(f"{ch.name} puts away {items()[off].name} (needs both hands).")
    state.inventory[item_id] -= 1
    ch.equipment[slot] = item_id
    log.append(f"{ch.name} equips {it.name}.")
    for skill_id in ch.give_item(item_id):
        log.append(f"{ch.name} learns {ch.definition(skill_id).name}!")
    return log


def unequip(state: GameState, member: int, slot: str) -> list[str]:
    ch = _member(state, member)
    if slot not in SLOTS:
        raise ValueError("no such slot")
    old = _take_off(state, ch, slot)
    if old is None:
        raise ValueError("that slot is empty")
    return [f"{ch.name} puts away {items()[old].name}."]


def equipped(ch, slot: str) -> Item | None:
    return resolve_item(ch.equipment.get(slot))


def describe(it: Item) -> list[str]:
    """Short stat lines for an item, for tooltips and the detail panel."""
    out: list[str] = []
    if it.slot == "weapon":
        kind = "Two-handed" if two_handed(it) else "One-handed" if it.style == "one_handed" \
            else (it.style or "").replace("_", " ").title()
        out.append(f"{kind} {(it.skill or 'weapon').replace('_', ' ')}"
                   + (" · implement" if it.implement else ""))
        out.append(f"Might {it.might:g} · Accuracy {it.accuracy:g} · Crit {it.crit:g}%")
        out.append(f"Weight {it.weight_class}")
    elif it.slot in ("armor", "shield"):
        if it.rating:
            out.append(f"Armor rating {it.rating:g}")
        if it.block:
            out.append(f"Block {it.block:g}%")
        if it.skill:
            out.append(f"Trains {it.skill.replace('_', ' ')}")
        if it.weight:
            out.append(f"Weight {it.weight:g}")
    elif it.slot == "thrown":
        out.append(f"Thrown · Might {it.might:g}" + (f" · {it.element}" if it.element else ""))
        out.append("Picked up again after a won fight" if it.recoverable else "Used up")
    elif it.slot == "consumable":
        if it.heal:
            out.append(f"Restores {it.heal:g} HP")
        if it.mana:
            out.append(f"Restores {it.mana:g} Mana")
        if it.revive:
            out.append(f"Revives with {round(it.revive * 100)}% HP")
        if it.cure:
            out.append("Cures " + ", ".join(c.title() for c in it.cure))
    elif it.slot == "tool":
        out.append("Tool: lets whoever holds it learn a craft")
    elif it.slot == "core":
        out.append("A portal core")
    else:
        out.append("Crafting material")
    return out
