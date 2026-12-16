"""Town activities: the shop, a job, a crafting session, and the Association.

Shopping and Association business take no time. A job shift and a crafting
session each use a slot. A rank trial uses the slot and the day's portal entry.
All text is placeholder.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Mapping

from ..actions import ActionDef, forecast, perform
from ..character import Character
from ..combat.battle import Battle
from ..combat.data import items
from ..config import DATA_DIR, default_config
from ..forecast import Forecast
from ..resolution import Quality
from . import clock
from .state import GameState


def _load(name: str) -> Any:
    with open(DATA_DIR / f"{name}.json", encoding="utf-8") as fh:
        return json.load(fh)


def _cfg(config: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    return config or default_config()


# --- shop ----------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def shop_stock() -> tuple[str, ...]:
    return tuple(_load("shop")["stock"])


def buy_price(item_id: str) -> int:
    return items()[item_id].value


def sell_price(item_id: str, config: Mapping[str, Any] | None = None) -> int:
    return int(items()[item_id].value * _cfg(config)["economy"]["sell_fraction"])


def _shop_open(state: GameState, config) -> None:
    if not clock.open_now(state, "shop_slots", config):
        raise ValueError(f"the shop is closed in the {clock.slot_name(state, config)}")


def buy(state: GameState, item_id: str, count: int = 1,
        config: Mapping[str, Any] | None = None) -> int:
    """Buy from the shop (no time). Tools also go to every party member, since
    tools unlock skills for whoever holds them."""
    _shop_open(state, config)
    if item_id not in shop_stock():
        raise ValueError("the shop doesn't sell that")
    cost = buy_price(item_id) * count
    if state.money < cost:
        raise ValueError(f"you need {cost}")
    state.money -= cost
    state.inventory[item_id] += count
    if items()[item_id].slot == "tool":
        for ch in state.party:
            if ch.items[item_id] == 0:
                ch.give_item(item_id)
    return cost


def sell(state: GameState, item_id: str, count: int = 1,
         config: Mapping[str, Any] | None = None) -> int:
    _shop_open(state, config)
    if state.inventory[item_id] < count:
        raise ValueError("you don't have that many")
    price = sell_price(item_id, config)
    if price <= 0:
        raise ValueError(f"the shop won't buy {items()[item_id].name}")
    state.inventory[item_id] -= count
    state.money += price * count
    return price * count


# --- job --------------------------------------------------------------------------------------------
@dataclass
class ShiftResult:
    pay: int
    successes: int
    log: list[str] = field(default_factory=list)


def work_shift(state: GameState, job: str = "errands", rng: random.Random | None = None,
               config: Mapping[str, Any] | None = None) -> ShiftResult:
    """One job shift (one slot): a check per job skill; pay rises with each
    success, and every check trains its skill (unlocking it if new)."""
    j = _cfg(config)["job"][job]
    if not clock.open_now(state, "job_slots", config):
        raise ValueError(f"no {j['name']} in the {clock.slot_name(state, config)}")
    clock.spend_slot(state, "a shift", config)
    me = state.protagonist
    successes, log = 0, [f"You work a shift: {j['name']}. [placeholder]"]
    for skill, difficulty in j["checks"]:
        out, use = me.attempt(skill, difficulty, rng=rng)
        successes += out.success
        log.append(f"  {me.definition(skill).name}: {'success' if out.success else 'failure'}")
        log += [f"  New skill: {me.definition(s).name}!" for s in use.unlocked]
        log += [f"  {me.definition(s).name} {a} -> {b}" for s, a, b in use.level_ups]
    pay = j["base_pay"] + j["pay_per_success"] * successes
    state.money += pay
    log.append(f"Earned {pay}.")
    return ShiftResult(pay, successes, log)


# --- crafting ---------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Recipe:
    id: str
    name: str
    skill: str
    tags: tuple[str, ...]
    inputs: Mapping[str, int]
    output: str
    difficulty: float
    tool: str = "alchemy_kit"

    def action(self) -> ActionDef:
        return ActionDef(self.id, f"Brew {self.name}", self.skill, self.tags,
                         on_fail=("ingredients lost",), requires_item=self.tool, graded=True,
                         reveal={"skill": "alchemy"})


@lru_cache(maxsize=1)
def recipes() -> dict[str, Recipe]:
    return {d["id"]: Recipe(**{**d, "tags": tuple(d["tags"])}) for d in _load("recipes")}


def has_inputs(state: GameState, recipe: Recipe) -> bool:
    return all(state.inventory[i] >= n for i, n in recipe.inputs.items())


@dataclass
class CraftResult:
    made: int
    quality: Quality | None
    log: list[str] = field(default_factory=list)


class CraftingSession:
    """One slot of crafting: craft as much as you like, limited only by the
    materials you have. Each attempt is a check with a quality band:
    Masterwork (or a critical success) makes two, a failure loses the inputs."""

    def __init__(self, state: GameState, crafter: Character, tool: str = "alchemy_kit",
                 rng: random.Random | None = None, config: Mapping[str, Any] | None = None):
        if state.inventory[tool] <= 0:
            raise ValueError(f"you need an {items()[tool].name}")
        if not any(has_inputs(state, r) for r in recipes().values()):
            raise ValueError("you don't have the materials for any recipe")
        clock.spend_slot(state, "crafting", config)
        if crafter.items[tool] == 0:
            crafter.give_item(tool)
        self.state, self.crafter, self.rng = state, crafter, rng or random.Random()

    def available(self) -> list[Recipe]:
        return [r for r in recipes().values() if has_inputs(self.state, r)]

    def forecast(self, recipe: Recipe) -> Forecast:
        return forecast(self.crafter, recipe.action(), recipe.difficulty,
                        target=items()[recipe.output].name)

    def craft(self, recipe: Recipe) -> CraftResult:
        if not has_inputs(self.state, recipe):
            raise ValueError("not enough materials")
        for i, n in recipe.inputs.items():
            self.state.inventory[i] -= n
        out, use = perform(self.crafter, recipe.action(), recipe.difficulty, rng=self.rng)
        name = items()[recipe.output].name
        log = [f"New skill: {self.crafter.definition(s).name}!" for s in use.unlocked]
        log += [f"{self.crafter.definition(s).name} {a} -> {b}" for s, a, b in use.level_ups]
        if not out.success:
            return CraftResult(0, None, [f"The brew fails; ingredients lost."] + log)
        made = 2 if (out.quality == Quality.MASTERWORK or out.critical) else 1
        self.state.inventory[recipe.output] += made
        return CraftResult(made, out.quality,
                           [f"Made {name} x{made} ({out.quality.value})."] + log)


# --- the Association and rank trials ----------------------------------------------------------------
@lru_cache(maxsize=1)
def trials() -> dict[str, Any]:
    return _load("trials")


def rank_status(state: GameState, config: Mapping[str, Any] | None = None) -> str:
    nxt = clock.next_rank(state, config)
    total = clock.attribute_total(state)
    if nxt is None:
        return f"Rank {state.rank}. There is no higher rank."
    need = _cfg(config)["ranks"]["eligible"][nxt]
    word = "eligible for the trial" if total >= need else "not yet eligible"
    return f"Rank {state.rank}. Total attributes {total:.0f} / {need} for {nxt}: {word}."


def start_trial(state: GameState, rng: random.Random | None = None,
                config: Mapping[str, Any] | None = None) -> Battle:
    """The rank trial: a solo fight (no human companions; espers and tamed
    beasts would be allowed, but none exist yet). Uses the slot and the day's
    portal entry. Drive the battle, then call finish_trial."""
    nxt = clock.next_rank(state, config)
    if nxt is None or not clock.eligible(state, config):
        raise ValueError("you are not eligible for a trial")
    if nxt not in trials():
        raise ValueError(f"the {nxt}-rank trial isn't written yet [placeholder]")
    me = state.protagonist
    if me.down:
        raise ValueError("you can't take the trial while down")
    clock.authorize_portal(state, config)
    return Battle([me], trials()[nxt]["enemies"], state.inventory, rng=rng,
                  bestiary=state.bestiary, scan_depth=state.scan_depth)


def finish_trial(state: GameState, battle: Battle,
                 config: Mapping[str, Any] | None = None) -> bool:
    """Win: rank up. Lose or flee: no game over; try again another day."""
    if battle.outcome is None:
        raise ValueError("the trial isn't over")
    if battle.outcome == "victory":
        state.rank = clock.next_rank(state, config)
        return True
    return False
