"""Combat data: items, moves, enemies, and the sample party (all JSON)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Mapping

from ..character import Character, SkillState
from ..config import DATA_DIR
from ..skills import SkillBook, default_skillbook


def _load(name: str) -> Any:
    with open(DATA_DIR / f"{name}.json", encoding="utf-8") as fh:
        return json.load(fh)


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    slot: str  # weapon | armor | shield | thrown | consumable | material | tool | core
    tier: str = "common"
    value: int = 0  # shop price; shops buy at a fraction (0 = can't be sold)
    skill: str | None = None  # weapon or armor skill
    style: str | None = None  # one_handed, two_handed, marksmanship, wands...
    implement: bool = False
    might: float = 0.0
    accuracy: float = 0.0
    weight: float = 0.0
    crit: float = 0.0
    weight_class: str = "normal"  # light | normal | heavy
    rating: float = 0.0  # armor
    block: float = 0.0  # shields: base block chance
    element: str | None = None  # thrown items (firebombs)
    recoverable: bool = False  # thrown items picked up after a won fight
    heal: float = 0.0  # display HP
    mana: float = 0.0
    revive: float = 0.0  # share of max HP
    cure: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Item":
        d = dict(d)
        d["weight_class"] = d.pop("class", "normal")
        d["cure"] = tuple(d.get("cure", ()))
        return cls(**d)

    @property
    def ranged(self) -> bool:
        return self.style == "marksmanship"


@dataclass(frozen=True)
class Move:
    """A technique, spell, heal, or revive. Power and Stagger are 1-5 notches."""

    id: str
    name: str
    kind: str  # technique | spell | heal | revive | cure
    power: int
    stagger: int
    skill: str | None = None  # weapon/core skill behind a technique
    style: str | None = None  # style techniques use whatever weapon of that style
    school: str | None = None  # magic school behind a spell
    subskill: str | None = None
    base: float = 0.0  # spell base
    accuracy: float = 0.0
    element: str | None = None
    status: str | None = None
    weight: str = "normal"
    finisher: Mapping[str, Any] = field(default_factory=dict)
    revive: float = 0.0
    hit_bonus: float = 0.0
    crit_bonus: float = 0.0
    cures: tuple[str, ...] = ()

    @property
    def offensive(self) -> bool:
        return self.kind in ("technique", "spell")

    @property
    def uses_mana(self) -> bool:
        return self.kind in ("spell", "heal", "revive", "cure")


@dataclass(frozen=True)
class EnemyDef:
    id: str
    name: str
    rank: str  # regular | elite | boss
    profile: str  # brute | predator | hunter | wild
    skills: Mapping[str, int]
    weapon: str | None
    armor: str | None
    concealment: float
    cunning: float
    weak: tuple[str, ...] = ()
    resist: tuple[str, ...] = ()
    immune: tuple[str, ...] = ()
    moves: Mapping[str, float] = field(default_factory=dict)
    phases: tuple[Mapping[str, Any], ...] = ()
    attributes: Mapping[str, float] | None = None  # fixed stats instead of computed
    offhand: str | None = None  # a shield or second weapon
    stagger_bar: float | None = None  # None: the rank's default bar
    hp_mult: float = 1.0  # on top of the HP its Endurance gives

    @property
    def boss(self) -> bool:
        return self.rank == "boss"


@lru_cache(maxsize=1)
def items() -> dict[str, Item]:
    return {d["id"]: Item.from_dict(d) for d in _load("items")}


@lru_cache(maxsize=1)
def moves() -> dict[str, Move]:
    return {d["id"]: Move(**{**d, "cures": tuple(d.get("cures", ()))}) for d in _load("moves")}


@lru_cache(maxsize=1)
def enemies() -> dict[str, EnemyDef]:
    out = {}
    for d in _load("enemies"):
        d = {**d, **{k: tuple(d.get(k, ())) for k in ("weak", "resist", "immune", "phases")}}
        out[d["id"]] = EnemyDef(**d)
    return out


def resolve_item(item: "str | Item | None") -> "Item | None":
    """Equipment is an item id from items.json, or an Item built on the fly."""
    if item is None or isinstance(item, Item):
        return item
    return items()[item]


def offhand_problem(weapon: "str | Item | None", offhand: "str | Item | None",
                    dual_types=("daggers", "swords")) -> str | None:
    """Why this off-hand can't go with this weapon, or None if it can.

    The off-hand holds a shield or a second weapon. Both need a one-handed
    main weapon (or none, for a shield); a second weapon must be a one-handed
    weapon of a type that can be dual wielded."""
    main, off = resolve_item(weapon), resolve_item(offhand)
    if off is None:
        return None
    if main is not None and main.style != "one_handed" and not main.implement:
        return f"{main.name} needs both hands"
    if off.slot == "shield":
        return None
    if off.slot != "weapon":
        return f"{off.name} can't be held in the off hand"
    if main is None or main.implement:
        return "dual wielding needs a weapon in each hand"
    for w in (main, off):
        if w.style != "one_handed" or w.skill not in dual_types:
            return f"{w.name} can't be dual wielded"
    return None


def build_character(name: str, skills: Mapping[str, int], weapon: "str | Item | None" = None,
                    armor: "str | Item | None" = None, book: SkillBook | None = None,
                    attributes: Mapping[str, float] | None = None,
                    offhand: "str | Item | None" = None) -> Character:
    """A character with the given skill levels already learned."""
    problem = offhand_problem(weapon, offhand)
    if problem:
        raise ValueError(problem)
    ch = Character(name, book=book or default_skillbook())
    for skill_id, level in skills.items():
        ch.skills[skill_id] = SkillState(skill_id, level=level)
    for slot, item in (("weapon", weapon), ("armor", armor), ("offhand", offhand)):
        if item:
            ch.equipment[slot] = item
            ch.items[item.id if isinstance(item, Item) else item] += 1
    if attributes is not None:
        ch.attribute_override = dict(attributes)
    return ch


def enemy_character(enemy: EnemyDef) -> Character:
    """Enemies are built from the same skill system as the party."""
    return build_character(enemy.name, enemy.skills, enemy.weapon, enemy.armor,
                           attributes=enemy.attributes, offhand=enemy.offhand)


def companion_defs() -> list[dict[str, Any]]:
    """Companion data (companions.json): builds, bond rewards, and hangouts."""
    return _load("companions")["companions"]


def build_companion(d: Mapping[str, Any]) -> Character:
    b = d["build"]
    ch = build_character(d["name"], b["skills"], b.get("weapon"), b.get("armor"),
                         offhand=b.get("offhand"))
    ch.companion_id = d["id"]
    return ch


def build_protagonist() -> Character:
    m = _load("party")["members"][0]
    ch = build_character(m["name"], m["skills"], m.get("weapon"), m.get("armor"),
                         offhand=m.get("offhand"))
    ch.protagonist = True
    return ch


def starting_inventory() -> dict[str, int]:
    return dict(_load("party")["inventory"])


def sample_party() -> tuple[list[Character], dict[str, int]]:
    """The protagonist plus every companion that starts in the party."""
    party = [build_protagonist()]
    party += [build_companion(d) for d in companion_defs() if d.get("starts_in_party")]
    return party, starting_inventory()
