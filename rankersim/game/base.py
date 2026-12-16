"""The base: a pocket dimension that holds areas from completed portals.

    anchor(state, biome_id)          spend a completed portal's core to add
                                     its area as a biome (no time)
    offer(state, biome_id, item, n)  feed materials from that world: growth
    regrow(state)                    each night: enemies and nodes come back
    BaseExpedition.enter(...)        the day's one entry, under dungeon rules

A base expedition follows every dungeon rule: it uses the day's portal entry
and a slot, HP and Mana don't recover inside, Stamina refills after fights,
items are the only healing, statuses tick with each activity, and a wipe is
a game over. The party stands at the biome's hub between activities; the hub
counts as a safe room (save and leave from there). Time stands still inside,
so fights and gathering cost no slots.

Biome data (data/biomes.json), one entry per area:

    id, portal, core, name, text
    encounters        enemy groups that can be fought
    encounter_cap, encounter_regrow     stock size and regrowth per day
    nodes             gathering spots: id, name, item, skill, difficulty,
                      yield [lo, hi], cap, regrow
    offerings         {item: growth points} the biome accepts
    level_rewards     {level: [{"item", "chance"}]}: extra drops after a won
                      fight once the biome reaches that level
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Mapping

from ..combat.battle import Battle
from ..combat.data import items
from ..config import DATA_DIR, default_config
from . import clock
from .expedition import Loot, roll_loot, tick_conditions
from .state import BASE, WORLD, BiomeState, GameState


def _cfg(config: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    return config or default_config()


@lru_cache(maxsize=1)
def biome_defs() -> dict[str, dict[str, Any]]:
    with open(DATA_DIR / "biomes.json", encoding="utf-8") as fh:
        return {d["id"]: d for d in json.load(fh)["biomes"]}


# --- levels, caps, regrowth ------------------------------------------------------------------------
def level(b: BiomeState, config: Mapping[str, Any] | None = None) -> int:
    pts = _cfg(config)["base"]["level_points"]
    return max(i + 1 for i, need in enumerate(pts) if b.growth >= need)


def encounter_cap(biome_id: str, b: BiomeState, config=None) -> int:
    return biome_defs()[biome_id]["encounter_cap"] + _bonus_cap(b, config)


def node_cap(node: Mapping[str, Any], b: BiomeState, config=None) -> int:
    return node["cap"] + _bonus_cap(b, config)


def _bonus_cap(b: BiomeState, config) -> int:
    return _cfg(config)["base"]["cap_per_level"] * (level(b, config) - 1)


def _regrow_rate(base_rate: float, b: BiomeState, config) -> float:
    return base_rate * (1 + _cfg(config)["base"]["regrow_per_level"] * (level(b, config) - 1))


def regrow(state: GameState, days: int = 1, config: Mapping[str, Any] | None = None) -> None:
    """Called each night: every biome's enemies and nodes grow back, to their caps."""
    for biome_id, b in state.base.items():
        d = biome_defs()[biome_id]
        b.encounters = min(encounter_cap(biome_id, b, config),
                           b.encounters + days * _regrow_rate(d["encounter_regrow"], b, config))
        for node in d["nodes"]:
            b.nodes[node["id"]] = min(node_cap(node, b, config), b.nodes.get(node["id"], 0.0)
                                      + days * _regrow_rate(node["regrow"], b, config))


def add_growth(state: GameState, biome_id: str, points: int,
               config: Mapping[str, Any] | None = None) -> list[str]:
    b = state.base[biome_id]
    old = level(b, config)
    b.growth += points
    new = level(b, config)
    return [f"{biome_defs()[biome_id]['name']} grows to level {lvl}. [placeholder]"
            for lvl in range(old + 1, new + 1)]


def describe(state: GameState, biome_id: str, config=None) -> str:
    d, b = biome_defs()[biome_id], state.base[biome_id]
    nodes = ", ".join(f"{n['name']} {math.floor(b.nodes.get(n['id'], 0))}/{node_cap(n, b, config)}"
                      for n in d["nodes"])
    return (f"{d['name']}: level {level(b, config)} ({b.growth} growth). Enemy groups "
            f"{math.floor(b.encounters)}/{encounter_cap(biome_id, b, config)}; {nodes}")


# --- anchoring and offerings (no time) -----------------------------------------------------------------
def anchorable(state: GameState) -> list[str]:
    """Biomes whose portal is complete and whose core is in the inventory."""
    return [bid for bid, d in biome_defs().items()
            if bid not in state.base and state.progress(d["portal"]).completed
            and state.inventory[d["core"]] > 0]


def anchor(state: GameState, biome_id: str, config: Mapping[str, Any] | None = None) -> str:
    """Spend the core to anchor a completed portal's area. It arrives full."""
    if biome_id not in biome_defs():
        raise ValueError(f"no biome {biome_id!r}")
    d = biome_defs()[biome_id]
    if biome_id in state.base:
        raise ValueError("that area is already anchored")
    if not state.progress(d["portal"]).completed:
        raise ValueError("only areas from completed portals can be anchored")
    if state.inventory[d["core"]] <= 0:
        raise ValueError(f"you need the {items()[d['core']].name}")
    state.inventory[d["core"]] -= 1
    b = state.base[biome_id] = BiomeState()
    b.encounters = encounter_cap(biome_id, b, config)
    b.nodes = {n["id"]: float(node_cap(n, b, config)) for n in d["nodes"]}
    return f"{d['name']} is anchored in the base. [placeholder]"


def offer(state: GameState, biome_id: str, item_id: str, count: int = 1,
          config: Mapping[str, Any] | None = None) -> list[str]:
    """Feed a biome materials from its own world (it only takes those)."""
    if biome_id not in state.base:
        raise ValueError("that area isn't anchored")
    value = biome_defs()[biome_id].get("offerings", {}).get(item_id)
    if value is None:
        raise ValueError(f"the biome doesn't take {items()[item_id].name}")
    if state.inventory[item_id] < count:
        raise ValueError("you don't have that many")
    state.inventory[item_id] -= count
    return [f"Offered {items()[item_id].name} x{count}: +{value * count} growth."] \
        + add_growth(state, biome_id, value * count, config)


# --- the base expedition ---------------------------------------------------------------------------------
@dataclass
class GatherResult:
    found: int
    log: list[str] = field(default_factory=list)


class BaseExpedition:
    def __init__(self, state: GameState, rng: random.Random | None = None):
        if state.location["where"] != BASE:
            raise ValueError("the party is not in the base")
        self.state = state
        self.biome_id = state.location["biome"]
        self.rng = rng or random.Random()
        self.battle: Battle | None = None

    @classmethod
    def enter(cls, state: GameState, biome_id: str, rng: random.Random | None = None,
              config: Mapping[str, Any] | None = None) -> "BaseExpedition":
        """The day's one entry (shared with portals), and a slot."""
        if state.location["where"] != WORLD:
            raise ValueError("go to the base from town")
        if biome_id not in state.base:
            raise ValueError("that area isn't anchored")
        clock.authorize_portal(state, config)
        state.location = {"where": BASE, "biome": biome_id}
        return cls(state, rng)

    @property
    def biome(self) -> BiomeState:
        return self.state.base[self.biome_id]

    @property
    def definition(self) -> Mapping[str, Any]:
        return biome_defs()[self.biome_id]

    @property
    def at_hub(self) -> bool:
        """Between activities: counts as a safe room (save, leave)."""
        return self.battle is None

    def leave(self) -> None:
        if not self.at_hub:
            raise ValueError("finish the fight first")
        self.state.location = {"where": WORLD}

    # --- fighting
    def fight(self) -> tuple[Battle, list[str]]:
        """Start a fight with one of the biome's enemy groups (if any remain)."""
        if not self.at_hub:
            raise ValueError("finish the fight first")
        if self.biome.encounters < 1:
            raise ValueError("no enemies left here today")
        log = tick_conditions(self.state)
        group = self.rng.choice(self.definition["encounters"])
        self.battle = Battle(self.state.party, group, self.state.inventory, rng=self.rng,
                             bestiary=self.state.bestiary, scan_depth=self.state.scan_depth)
        return self.battle, log

    def finish_fight(self, config: Mapping[str, Any] | None = None) -> tuple[str, Loot, list[str]]:
        """Victory: loot, growth, one group fewer. Fled: nothing changes.
        Defeat: a game over, as in any dungeon."""
        b = self.battle
        if b is None or b.outcome is None:
            raise ValueError("no finished fight")
        self.battle = None
        loot, log = Loot(), []
        if b.outcome == "victory":
            self.biome.encounters -= 1
            for e in b.enemies:
                if e.down:
                    loot.add(roll_loot(e.enemy.id, self.rng))
            lvl = level(self.biome, config)
            for at, rewards in self.definition.get("level_rewards", {}).items():
                if lvl >= int(at):
                    for r in rewards:
                        if self.rng.random() < r["chance"]:
                            loot.items[r["item"]] += 1
            self.state.money += loot.money
            self.state.inventory.update(loot.items)
            log += add_growth(self.state, self.biome_id,
                              _cfg(config)["base"]["growth_per_fight"], config)
        elif b.outcome == "defeat":
            self.state.flags.add("game_over")
        return b.outcome, loot, log

    # --- gathering
    def gatherable(self) -> list[Mapping[str, Any]]:
        return [n for n in self.definition["nodes"] if self.biome.nodes.get(n["id"], 0) >= 1]

    def gather(self, node_id: str, member: int = 0,
               config: Mapping[str, Any] | None = None) -> GatherResult:
        """Work a node with one party member's skill. The node is used up
        either way; success yields items, more with a better quality."""
        if not self.at_hub:
            raise ValueError("finish the fight first")
        node = next((n for n in self.gatherable() if n["id"] == node_id), None)
        if node is None:
            raise ValueError("nothing left to gather there today")
        ch = self.state.party[member]
        if ch.down:
            raise ValueError(f"{ch.name} is down")
        log = tick_conditions(self.state)
        self.biome.nodes[node_id] -= 1
        out, use = ch.attempt(node["skill"], node["difficulty"], rng=self.rng)
        log += [f"{ch.name} learns {ch.definition(s).name}!" for s in use.unlocked]
        found = 0
        if out.success:
            lo, hi = node["yield"]
            found = self.rng.randint(lo, hi) + (1 if out.critical else 0)
            self.state.inventory[node["item"]] += found
            log.append(f"{ch.name} gathers {items()[node['item']].name} x{found}.")
        else:
            log.append(f"{ch.name} finds nothing usable.")
        log += add_growth(self.state, self.biome_id,
                          _cfg(config)["base"]["growth_per_gather"], config)
        return GatherResult(found, log)
