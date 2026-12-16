"""Phase 2: skill definitions (from data/skills.json) and progression math."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from .config import DATA_DIR, default_config

ATTRIBUTES = ("STR", "DEX", "END", "INT", "WIS", "CHA")
KINDS = ("core", "child", "subskill", "style", "system", "evolution")
FEEDS_ATTRIBUTES = ("core", "child")


@dataclass(frozen=True)
class SkillDef:
    id: str
    name: str
    kind: str
    tier: str = "mundane"
    activity: str = "frequent"
    attributes: Mapping[str, float] = field(default_factory=dict)  # split, sums to 1
    listens_for: tuple[str, ...] = ()
    unlock: tuple[Mapping[str, Any], ...] = ()
    parent: str | None = None  # sub-skills
    parents: Mapping[str, float] = field(default_factory=dict)  # child skills
    self_weight: float = 1.0
    parent_xp_share: float | None = None
    evolves_at: tuple[int, ...] = ()
    evolutions: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    evolves_from: str | None = None
    given: tuple[str, ...] = ()  # keys present in the data entry

    @property
    def feeds_attributes(self) -> bool:
        return self.kind in FEEDS_ATTRIBUTES

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "SkillDef":
        d = dict(d)
        given = tuple("attributes" if k == "attribute" else k for k in d)
        attrs = d.pop("attributes", None) or d.pop("attribute", None) or {}
        if isinstance(attrs, str):
            attrs = [attrs]
        if isinstance(attrs, list):  # even split by default
            attrs = {a: 1 / len(attrs) for a in attrs}
        unlock = d.pop("unlock", ())
        if isinstance(unlock, Mapping):
            unlock = [unlock]
        d.pop("starts_at", None)  # only one rule exists so far
        return cls(
            attributes=dict(attrs),
            unlock=tuple(unlock),
            listens_for=tuple(d.pop("listens_for", ())),
            evolves_at=tuple(d.pop("evolves_at", ())),
            evolutions={k: tuple(v) for k, v in d.pop("evolutions", {}).items()},
            given=given,
            **d,
        )


class SkillBook:
    """All skill definitions, validated."""

    def __init__(self, defs: list[SkillDef]):
        self.defs = {d.id: d for d in defs}
        if len(self.defs) != len(defs):
            raise ValueError("duplicate skill id")
        for d in defs:
            self._validate(d)

    def _validate(self, d: SkillDef) -> None:
        if d.kind not in KINDS:
            raise ValueError(f"{d.id}: unknown kind {d.kind!r}")
        if d.attributes:
            if set(d.attributes) - set(ATTRIBUTES):
                raise ValueError(f"{d.id}: unknown attribute in {dict(d.attributes)}")
            if abs(sum(d.attributes.values()) - 1) > 1e-3:
                raise ValueError(f"{d.id}: attribute split must total 100%")
        if d.feeds_attributes and not d.attributes:
            raise ValueError(f"{d.id}: {d.kind} skills need attributes")
        for ref in [d.parent, d.evolves_from, *d.parents,
                    *(s for opts in d.evolutions.values() for s in opts)]:
            if ref is not None and ref not in self.defs:
                raise ValueError(f"{d.id}: unknown skill reference {ref!r}")

    def __getitem__(self, skill_id: str) -> SkillDef:
        return self.defs[skill_id]

    def __contains__(self, skill_id: str) -> bool:
        return skill_id in self.defs

    def __iter__(self):
        return iter(self.defs.values())

    def form(self, base_id: str, form_id: str | None) -> SkillDef:
        """An evolved form inherits everything it does not override."""
        base = self.defs[base_id]
        if not form_id or form_id == base_id:
            return base
        evo = self.defs[form_id]
        keep = ("kind", "evolves_from", "given", "unlock")
        overrides = {k: getattr(evo, k) for k in evo.given if k not in keep}
        return SkillDef(**{**base.__dict__, **overrides})

    @classmethod
    def load(cls, path: Path | str | None = None) -> "SkillBook":
        with open(path or DATA_DIR / "skills.json", encoding="utf-8") as fh:
            return cls([SkillDef.from_dict(d) for d in json.load(fh)])


@lru_cache(maxsize=1)
def default_skillbook() -> SkillBook:
    return SkillBook.load()


@dataclass(frozen=True)
class Progression:
    """XP curve and XP-per-use rules, read from [skills] and [attributes]."""

    cfg: Mapping[str, Any]
    attr_cfg: Mapping[str, Any]

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None = None) -> "Progression":
        config = config or default_config()
        return cls(config["skills"], config["attributes"])

    @property
    def max_level(self) -> int:
        return self.cfg["max_level"]

    def xp_to_next(self, level: int, tier: str = "mundane", subskill: bool = False) -> float:
        """10 x level^2, slowed by rarity; sub-skills on a tenth of the curve."""
        need = self.cfg["curve_coefficient"] * level * level * self.cfg["rarity"][tier]["xp"]
        return need * self.cfg["subskill_curve_factor"] if subskill else need

    def total_xp(self, level: int, tier: str = "mundane", subskill: bool = False) -> float:
        """Total XP to reach `level` from level 1."""
        return sum(self.xp_to_next(n, tier, subskill) for n in range(1, level))

    def challenge(self, raw: float) -> float:
        c = self.cfg["challenge"]
        raw = max(0.0, min(100.0, raw))
        if raw <= 50:
            return c["at_raw_0"] + (c["at_raw_50"] - c["at_raw_0"]) * raw / 50
        return c["at_raw_50"] + (c["at_raw_100"] - c["at_raw_50"]) * (raw - 50) / 50

    def xp_per_use(self, difficulty: float, raw: float, activity: str = "frequent",
                   success: bool = True, automatic: bool = False) -> float:
        challenge = self.challenge(100.0 if automatic else raw)
        xp = self.cfg["xp_coefficient"] * max(0.0, difficulty) * challenge
        xp *= self.cfg["activity"][activity]
        return xp if success else xp * self.cfg["failure_xp_factor"]

    def effect_multiplier(self, tier: str) -> float:
        return self.cfg["rarity"][tier]["effect"]

    def falloff(self, contributions: list[float]) -> float:
        """Sort high to low; each counts for a declining share."""
        shares = self.attr_cfg["falloff"]
        tail = self.attr_cfg["tail"]
        ordered = sorted(contributions, reverse=True)
        return sum(v * (shares[i] if i < len(shares) else tail) for i, v in enumerate(ordered))
