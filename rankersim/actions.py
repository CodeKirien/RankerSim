"""Phase 2: action data. Every menu action carries tags for the skill system."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from .character import Character, UseResult
from .config import DATA_DIR
from .forecast import Forecast, reveal_discount, reveal_level
from .resolution import Outcome


@dataclass(frozen=True)
class ActionDef:
    id: str
    name: str
    skill: str
    tags: tuple[str, ...]
    on_fail: tuple[str, ...] = ()
    requires_item: str | None = None
    graded: bool = False
    # Unfamiliar tasks show SUCCESS ??% until this skill reaches this level.
    reveal: Mapping[str, Any] = field(default_factory=dict)


def load_actions(path: Path | str | None = None) -> dict[str, ActionDef]:
    with open(path or DATA_DIR / "actions.json", encoding="utf-8") as fh:
        raw = json.load(fh)
    return {d["id"]: ActionDef(**{**d, "tags": tuple(d["tags"]),
                                  "on_fail": tuple(d.get("on_fail", ()))}) for d in raw}


@lru_cache(maxsize=1)
def default_actions() -> dict[str, ActionDef]:
    return load_actions()


def can_attempt(ch: Character, action: ActionDef) -> bool:
    """Item-gated actions need the tool; child skills must exist first."""
    if action.requires_item and ch.items[action.requires_item] <= 0:
        return False
    kind = ch.book[action.skill].kind
    return kind not in ("child",) or ch.has(action.skill)


def is_hidden(ch: Character, action: ActionDef, target_tier: str | None = None) -> bool:
    """??% until the reveal skill is high enough.

    The level comes from the action's own "reveal" entry if it sets one,
    otherwise from the target's rarity tier (config [forecast.reveal_by_tier]),
    then lowered a little by INT and WIS (see forecast.reveal_discount).
    """
    if not action.reveal:
        return False
    level = action.reveal.get("level")
    if level is None:
        level = reveal_level(target_tier or "common")
    attrs = ch.attributes()
    bonus = ch.resolver.attribute_bonus
    level = reveal_discount(level, bonus(attrs["INT"]), bonus(attrs["WIS"]))
    return ch.level(action.reveal["skill"]) < level


def forecast(ch: Character, action: ActionDef, difficulty: float, target: str = "",
             modifiers: Mapping[str, float] | None = None,
             target_tier: str | None = None) -> Forecast:
    a = ch.resolver.assess(ch.check(action.skill, difficulty, modifiers))
    return Forecast(action.name, a, target=target, on_fail=list(action.on_fail),
                    graded=action.graded, show_crit=action.graded,
                    hidden=is_hidden(ch, action, target_tier))


def perform(ch: Character, action: ActionDef, difficulty: float,
            modifiers: Mapping[str, float] | None = None, states: tuple[str, ...] = (),
            rng: random.Random | None = None) -> tuple[Outcome, UseResult]:
    if not can_attempt(ch, action):
        raise ValueError(f"cannot attempt {action.id}")
    return ch.attempt(action.skill, difficulty, action.tags, modifiers, states, rng)
