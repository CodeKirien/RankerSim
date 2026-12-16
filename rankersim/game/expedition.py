"""Phase 5: one portal expedition.

A portal is floors of rooms (fights, treasure, safe rooms, a boss). Time
stands still inside; HP and Mana never regenerate, only items and rare
skills restore them. Reaching a floor unlocks it as a checkpoint, so cleared
floors are never replayed. Beating the boss takes the portal's core and
completes (closes) the portal. Safe rooms allow saving but not resting.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from ..combat.battle import Battle, party_pools
from ..combat.data import items
from ..combat.rules import CombatRules
from ..config import DATA_DIR
from .saves import SaveManager
from .state import GATE, PORTAL, WORLD, GameState


@dataclass(frozen=True)
class Room:
    type: str  # fight | treasure | safe | boss
    text: str = ""
    enemies: tuple[str, ...] = ()
    loot: str | None = None


@dataclass(frozen=True)
class Portal:
    id: str
    name: str
    rank: str
    core: str
    floors: tuple[tuple[Room, ...], ...]
    arc: str | None = None
    description: str = ""


@lru_cache(maxsize=1)
def portals() -> dict[str, Portal]:
    with open(DATA_DIR / "portals.json", encoding="utf-8") as fh:
        raw = json.load(fh)
    out = {}
    for p in raw:
        floors = tuple(tuple(Room(r["type"], r.get("text", ""), tuple(r.get("enemies", ())),
                                  r.get("loot")) for r in f["rooms"]) for f in p["floors"])
        out[p["id"]] = Portal(p["id"], p["name"], p["rank"], p["core"], floors,
                              p.get("arc"), p.get("description", ""))
    return out


@lru_cache(maxsize=1)
def loot_tables() -> dict[str, Any]:
    with open(DATA_DIR / "loot.json", encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class Loot:
    money: int = 0
    items: Counter = field(default_factory=Counter)

    def add(self, other: "Loot") -> None:
        self.money += other.money
        self.items.update(other.items)

    def describe(self) -> str:
        parts = [f"{self.money} money"] if self.money else []
        parts += [f"{items()[i].name} x{n}" for i, n in self.items.items()]
        return ", ".join(parts) or "nothing"


def roll_loot(table_id: str, rng: random.Random) -> Loot:
    table = loot_tables().get(table_id)
    if table is None:
        return Loot()
    lo, hi = table.get("money", [0, 0])
    loot = Loot(money=rng.randint(lo, hi))
    for drop in table.get("drops", ()):
        if rng.random() < drop["chance"]:
            a, b = drop.get("count", [1, 1])
            loot.items[drop["item"]] += rng.randint(a, b)
    return loot


def open_portal(state: GameState, portal_id: str, saves: SaveManager | None = None) -> None:
    """A story portal goes live: arc checkpoint saved automatically that day."""
    if portal_id in state.opened:
        return
    state.opened.append(portal_id)
    arc = portals()[portal_id].arc
    if arc and saves is not None:
        saves.save_checkpoint(arc, state)


@dataclass
class RoomResult:
    room: Room
    loot: Loot | None = None
    battle: Battle | None = None  # fight and boss rooms: drive it, then call finish_battle
    floor_reached: int | None = None  # a new floor (and checkpoint) reached
    conditions: list[str] = field(default_factory=list)  # poison ticking, wearing off


class Expedition:
    """Moves the party through a portal. The location lives in the GameState,
    so a save in a safe room resumes exactly there."""

    def __init__(self, state: GameState, rng: random.Random | None = None):
        if state.location["where"] != PORTAL:
            raise ValueError("the party is not inside a portal")
        self.state = state
        self.portal_id = state.location["portal"]
        self.rng = rng or random.Random()
        self.pending: Room | None = None  # a fight room being fought

    # --- entering and leaving -------------------------------------------------------
    @staticmethod
    def go_to_gate(state: GameState, portal_id: str) -> None:
        """Stand right before the portal (saving is allowed here)."""
        if portal_id not in state.opened:
            raise ValueError("that portal is not open")
        if state.progress(portal_id).completed:
            raise ValueError("that portal is closed: its core was taken")
        state.location = {"where": GATE, "portal": portal_id}

    @classmethod
    def enter(cls, state: GameState, start_floor: int = 0,
              rng: random.Random | None = None) -> "Expedition":
        if state.location["where"] != GATE:
            raise ValueError("go to the portal's gate first")
        portal_id = state.location["portal"]
        if not 0 <= start_floor <= state.progress(portal_id).checkpoint:
            raise ValueError("that floor's checkpoint is not unlocked")
        state.location = {"where": PORTAL, "portal": portal_id, "floor": start_floor,
                          "room": -1}
        return cls(state, rng)

    @property
    def at_floor_start(self) -> bool:
        """Where the party arrived on this floor, before its first room."""
        return self.room_index < 0 and self.pending is None

    @property
    def can_leave(self) -> bool:
        return self.in_safe_room or self.at_floor_start

    def leave(self) -> None:
        """Leave the portal, only from a safe room or where the party arrived
        on the floor. The day's expedition is over (calendar: Layer 6)."""
        if self.pending is not None:
            raise ValueError("finish the fight first")
        if not self.can_leave:
            raise ValueError("you can only leave from a safe room or the floor's start")
        self.state.location = {"where": WORLD}

    # --- where we are -------------------------------------------------------------------
    @property
    def portal(self) -> Portal:
        return portals()[self.portal_id]

    @property
    def floor(self) -> int:
        return self.state.location["floor"]

    @property
    def room_index(self) -> int:
        return self.state.location["room"]

    @property
    def current_room(self) -> Room | None:
        i = self.room_index
        return self.portal.floors[self.floor][i] if i >= 0 else None

    @property
    def in_safe_room(self) -> bool:
        room = self.current_room
        return room is not None and room.type == "safe" and self.pending is None

    def next_room(self) -> tuple[int, int, Room] | None:
        f, i = self.floor, self.room_index + 1
        if i >= len(self.portal.floors[f]):
            f, i = f + 1, 0
        if f >= len(self.portal.floors):
            return None
        return f, i, self.portal.floors[f][i]

    # --- moving -----------------------------------------------------------------------------
    def advance(self) -> RoomResult:
        """Enter the next room. Fights return a Battle to drive to its end."""
        if self.pending is not None:
            raise ValueError("finish the fight first")
        nxt = self.next_room()
        if nxt is None:
            raise ValueError("there are no more rooms")
        f, i, room = nxt
        result = RoomResult(room, conditions=tick_conditions(self.state))
        if f != self.floor:
            prog = self.state.progress(self.portal.id)
            prog.checkpoint = max(prog.checkpoint, f)
            result.floor_reached = f
        if room.type in ("fight", "boss"):
            self.pending = room
            self._pending_at = (f, i)
            result.battle = Battle(self.state.party, room.enemies, self.state.inventory,
                                   rng=self.rng, bestiary=self.state.bestiary)
            return result
        self._move(f, i)
        if room.type == "treasure" and room.loot:
            result.loot = roll_loot(room.loot, self.rng)
            self._collect(result.loot)
        return result

    def finish_battle(self, battle: Battle) -> tuple[str, Loot]:
        """Victory clears the room (and the boss completes the portal);
        fleeing leaves the party where it was; defeat is a game over."""
        room = self.pending
        if room is None or battle.outcome is None:
            raise ValueError("no finished battle to resolve")
        self.pending = None
        loot = Loot()
        if battle.outcome == "victory":
            for e in battle.enemies:
                if e.down:  # enemies that fled drop nothing
                    loot.add(roll_loot(e.enemy.id, self.rng))
            self._move(*self._pending_at)
            if room.type == "boss":
                loot.items[self.portal.core] += 1
                prog = self.state.progress(self.portal.id)
                prog.completed = True
                self.state.location = {"where": WORLD}
            self._collect(loot)
            return ("completed" if room.type == "boss" else "victory"), loot
        if battle.outcome == "defeat":
            self.state.flags.add("game_over")
            return "defeat", loot
        return "fled", loot

    def _move(self, f: int, i: int) -> None:
        self.state.location.update(floor=f, room=i)

    def _collect(self, loot: Loot) -> None:
        self.state.money += loot.money
        self.state.inventory.update(loot.items)

    # --- items outside combat --------------------------------------------------------------
    def use_item(self, item_id: str, member_index: int) -> str:
        return use_item(self.state, item_id, member_index)


def use_item(state: GameState, item_id: str, member_index: int) -> str:
    """Recovery items work outside combat too; they are the only way to heal
    inside a portal."""
    if state.inventory[item_id] <= 0:
        raise ValueError("you have none of that")
    it = items()[item_id]
    ch = state.party[member_index]
    max_hp, max_mana = party_pools(ch, len(state.party))
    hp = max_hp if ch.hp is None else ch.hp
    mana = max_mana if ch.mana is None else ch.mana
    if it.revive:
        if not ch.down:
            raise ValueError(f"{ch.name} is not down")
        ch.down, ch.hp = False, it.revive * max_hp
    elif ch.down:
        raise ValueError(f"{ch.name} is down; revive them first")
    elif it.heal or it.mana:
        ch.hp = min(max_hp, hp + it.heal)
        ch.mana = min(max_mana, mana + it.mana)
    elif it.cure:
        for s in it.cure:
            ch.conditions.pop(s, None)
    else:
        raise ValueError(f"{it.name} can't be used here")
    state.inventory[item_id] -= 1
    return f"{ch.name} uses {it.name}."


def tick_conditions(state: GameState, rooms: int = 1,
                    rules: CombatRules | None = None) -> list[str]:
    """Statuses that persist between fights keep running outside them: each
    room entered counts as `room_steps` of the status's turns. Damage over
    time still lands, but walking never takes anyone below 1 HP."""
    r = rules or CombatRules.from_config()
    log = []
    for ch in state.party:
        if ch.down:
            continue
        for s in list(ch.conditions):
            st = r.status(s)
            steps = st.get("room_steps", 1) * rooms
            dur = ch.conditions[s]
            if dur > 0:
                steps = min(steps, dur)
            if st.get("dot"):
                max_hp, _ = party_pools(ch, len(state.party), r)
                hp = max_hp if ch.hp is None else ch.hp
                ch.hp = max(min(hp, 1.0), hp - st["dot"] * max_hp * steps)
                log.append(f"{ch.name} suffers {s} ({round(hp - ch.hp)}).")
            if dur > 0:
                ch.conditions[s] = dur - steps
                if ch.conditions[s] <= 0:
                    del ch.conditions[s]
                    ch.record([f"survived_{s}"], 0, 50, True)
                    log.append(f"{ch.name}'s {s} wears off.")
    return log


def rest(state: GameState) -> None:
    """Temporary until the calendar (Layer 6): a night's sleep outside portals.
    Restores HP and Mana, gets downed members back up, and cures conditions
    such as poison."""
    if state.location["where"] == PORTAL:
        raise ValueError("you can't rest inside a portal")
    for ch in state.party:
        ch.hp = ch.mana = None  # None = full
        ch.down = False
        ch.conditions.clear()
