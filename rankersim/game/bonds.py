"""Companions and bonds: a data-driven engine. The characters and their
writing live in data/companions.json; this module only runs the rules.

Bonds rank up from points earned by spending time together (one slot), like
Persona's Social Links. The rank is the highest rank whose point total is
reached (config [bonds].rank_points), never above the bond's ceiling.
Offenses lower the ceiling for good; repair can only reach the ceiling.

companions.json, one entry per companion:

    id, name, role            ids are used by saves and story code
    build                     skills, weapon, armor, offhand (as party.json)
    starts_recruited          met at the start (otherwise call recruit())
    starts_in_party           in the party at the start
    ceiling                   starting ceiling (usually the max rank)
    traits                    free-form, for later relationship rules
    rank_text                 {"rank": "scene text"} shown on reaching a rank
    rank_rewards              {"rank": [reward, ...]}; a reward is one of
                                {"flag": f, "to": "protagonist"|"companion"}
                                  (a catalyst: unlock conditions see it)
                                {"skill": id, "to": ...}  (taught at level 1)
                                {"item": id}              (to the inventory)
                              each may add "text".
    hangouts                  choices for time together:
                                id, text, points (may be negative),
                                trains: [[skill, difficulty], ...] (the
                                  companion practises these: time together
                                  trains the companion),
                                slots: ["Night"] (only then; default any),
                                offense: true (lowers the ceiling),
                                ceiling_drop: n (default config),
                                min_rank / max_rank (when it is offered).

Story code can call add_points, offend, set_ceiling, recruit, and
set_terms directly; none of them write any text.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Mapping

from ..character import Character
from ..combat.data import build_companion, companion_defs, items
from ..config import default_config
from . import clock
from .state import WORLD, BondState, GameState

TACTICS = ("manual", "assault", "support", "conserve")


def _cfg(config: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    return config or default_config()


def definition(companion_id: str) -> Mapping[str, Any]:
    for d in companion_defs():
        if d["id"] == companion_id:
            return d
    raise KeyError(f"no companion {companion_id!r} in companions.json")


# --- ranks -------------------------------------------------------------------------------------------
def rank_from_points(points: int, config: Mapping[str, Any] | None = None) -> int:
    thresholds = _cfg(config)["bonds"]["rank_points"]
    return max(i + 1 for i, need in enumerate(thresholds) if points >= need) \
        if points >= thresholds[0] else 0


def rank(bond: BondState, config: Mapping[str, Any] | None = None) -> int:
    return min(rank_from_points(bond.points, config), bond.ceiling)


def points_cap(bond: BondState, config: Mapping[str, Any] | None = None) -> int:
    """Points can't bank past the ceiling: the next rank's threshold - 1."""
    thresholds = _cfg(config)["bonds"]["rank_points"]
    if bond.ceiling >= len(thresholds):
        return 10**9
    return thresholds[bond.ceiling] - 1


def describe(state: GameState, companion_id: str,
             config: Mapping[str, Any] | None = None) -> str:
    b = state.bonds[companion_id]
    r = rank(b, config)
    thresholds = _cfg(config)["bonds"]["rank_points"]
    nxt = (f", next rank at {thresholds[r]} pts" if r < min(b.ceiling, len(thresholds))
           else " (at its ceiling)" if b.ceiling < len(thresholds) else " (max)")
    return f"{definition(companion_id)['name']}: bond rank {r}/{b.ceiling}, {b.points} pts{nxt}"


@dataclass
class BondResult:
    old_rank: int
    new_rank: int
    log: list[str] = field(default_factory=list)


def add_points(state: GameState, companion_id: str, points: int,
               config: Mapping[str, Any] | None = None) -> BondResult:
    """Change bond points (never below 0 or past the ceiling) and pay out the
    rewards of every rank newly reached. Rewards are given only once."""
    b = state.bonds[companion_id]
    old = rank(b, config)
    b.points = max(0, min(points_cap(b, config), b.points + points))
    new = rank(b, config)
    result = BondResult(old, new)
    d = definition(companion_id)
    for r in range(old + 1, new + 1):
        result.log.append(f"Bond with {d['name']} reached rank {r}.")
        if str(r) in d.get("rank_text", {}):
            result.log.append(d["rank_text"][str(r)])
        if r not in b.rewards_done:
            b.rewards_done.append(r)
            for reward in d.get("rank_rewards", {}).get(str(r), []):
                result.log += _give(state, companion_id, reward)
    if new < old:
        result.log.append(f"Bond with {d['name']} fell to rank {new}.")
    return result


def _give(state: GameState, companion_id: str, reward: Mapping[str, Any]) -> list[str]:
    who = state.companion(companion_id) if reward.get("to") == "companion" \
        else state.protagonist
    log = [reward["text"]] if reward.get("text") else []
    new: list[str] = []
    if "flag" in reward:
        new = who.grant_flag(reward["flag"])
    elif "skill" in reward:
        if not who.has(reward["skill"]):
            from ..character import SkillState
            who.skills[reward["skill"]] = SkillState(reward["skill"], level=1)
            new = [reward["skill"]] + who.check_unlocks()
    elif "item" in reward:
        state.inventory[reward["item"]] += 1
        log.append(f"Received {items()[reward['item']].name}.")
    log += [f"{who.name} learns {who.definition(s).name}!" for s in new]
    return log


def offend(state: GameState, companion_id: str, offense: str, drop: int | None = None,
           config: Mapping[str, Any] | None = None) -> BondResult:
    """An offense lowers the ceiling for good (repair only reaches it)."""
    c = _cfg(config)["bonds"]
    b = state.bonds[companion_id]
    old = rank(b, config)
    b.offenses.append(offense)
    b.ceiling = max(c["min_ceiling"], b.ceiling - (c["offense_ceiling_drop"] if drop is None
                                                    else drop))
    b.points = min(b.points, points_cap(b, config))
    return BondResult(old, rank(b, config),
                      [f"Something has changed between you and "
                       f"{definition(companion_id)['name']}. [placeholder]"])


def set_ceiling(state: GameState, companion_id: str, ceiling: int,
                config: Mapping[str, Any] | None = None) -> None:
    """For story events that fix a ceiling directly (raising one included)."""
    b = state.bonds[companion_id]
    b.ceiling = max(_cfg(config)["bonds"]["min_ceiling"],
                    min(ceiling, _cfg(config)["bonds"]["max_rank"]))
    b.points = min(b.points, points_cap(b, config))


def set_terms(state: GameState, companion_id: str, terms: str | None) -> None:
    """Store a relationship's agreed terms (e.g. "exclusive" or "open")."""
    state.bonds[companion_id].terms = terms


# --- recruiting and the party ---------------------------------------------------------------------------
def recruit(state: GameState, companion_id: str, join: bool = False,
            config: Mapping[str, Any] | None = None) -> Character:
    """Meet a companion: they go on the bench (or into the party if there's room
    and join is True) with a fresh bond."""
    if companion_id in state.bonds:
        raise ValueError(f"{companion_id} is already recruited")
    d = definition(companion_id)
    ch = build_companion(d)
    state.bonds[companion_id] = BondState(ceiling=d.get("ceiling", _cfg(config)["bonds"]["max_rank"]))
    if join and len(state.party) < _cfg(config)["party"]["max_size"]:
        state.party.append(ch)
    else:
        state.bench.append(ch)
    return ch


def _in_town(state: GameState) -> None:
    if state.location["where"] != WORLD:
        raise ValueError("change the party in town")


def join(state: GameState, companion_id: str, config: Mapping[str, Any] | None = None) -> None:
    """Party changes take no time, but only in town. Max four, with you."""
    _in_town(state)
    ch = state.companion(companion_id)
    if ch in state.party:
        raise ValueError(f"{ch.name} is already in the party")
    if len(state.party) >= _cfg(config)["party"]["max_size"]:
        raise ValueError("the party is full")
    state.bench.remove(ch)
    state.party.append(ch)


def leave(state: GameState, companion_id: str) -> None:
    _in_town(state)
    ch = state.companion(companion_id)
    if ch not in state.party:
        raise ValueError(f"{ch.name} isn't in the party")
    state.party.remove(ch)
    state.bench.append(ch)


def set_tactic(state: GameState, companion_id: str, tactic: str) -> None:
    if tactic not in TACTICS:
        raise ValueError(f"tactic must be one of {', '.join(TACTICS)}")
    state.companion(companion_id).tactic = tactic


# --- time together ----------------------------------------------------------------------------------------
def hangouts(state: GameState, companion_id: str,
             config: Mapping[str, Any] | None = None) -> list[Mapping[str, Any]]:
    """The choices on offer now (by slot and bond rank)."""
    r = rank(state.bonds[companion_id], config)
    now = clock.slot_name(state, config)
    return [h for h in definition(companion_id).get("hangouts", [])
            if now in h.get("slots", [now])
            and h.get("min_rank", 0) <= r <= h.get("max_rank", 99)]


def spend_time(state: GameState, companion_id: str, hangout_id: str,
               rng: random.Random | None = None,
               config: Mapping[str, Any] | None = None) -> BondResult:
    """Time with a companion: one slot. Earns (or loses) bond points, may
    lower the ceiling, and trains whatever the choice practises."""
    if companion_id not in state.bonds:
        raise ValueError(f"{companion_id} has not been recruited")
    if state.location["where"] != WORLD:
        raise ValueError("you can only spend time together in town")
    offered = {h["id"]: h for h in hangouts(state, companion_id, config)}
    if hangout_id not in offered:
        raise ValueError("that isn't something you can do together now")
    h = offered[hangout_id]
    clock.spend_slot(state, "time together", config)
    ch = state.companion(companion_id)
    log = [h["text"]]
    for skill, difficulty in h.get("trains", []):
        _, use = ch.attempt(skill, difficulty, rng=rng)
        log += [f"{ch.name} learns {ch.definition(s).name}!" for s in use.unlocked]
        log += [f"{ch.name}'s {ch.definition(s).name} {a} -> {b}" for s, a, b in use.level_ups]
    before = state.bonds[companion_id].points
    result = add_points(state, companion_id, h.get("points", 0), config)
    gained = state.bonds[companion_id].points - before
    log.append(f"Bond with {definition(companion_id)['name']}: {gained:+d} "
               f"({state.bonds[companion_id].points} pts).")
    if h.get("offense"):
        hurt = offend(state, companion_id, h["id"], h.get("ceiling_drop"), config)
        result.log += hurt.log
        result.new_rank = hurt.new_rank
    result.log = log + result.log
    return result
