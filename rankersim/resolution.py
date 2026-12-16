"""Phase 1: the resolution core.

Every uncertain action in the game, in or out of combat, resolves through
`Resolver.resolve()`: power against difficulty, converted to a true chance with
two-roll averaging, graded by margin, then checked for critical success or
failure. Forecasts are built from the same `assess()` call, so the odds shown
to the player are always the odds actually rolled.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from .config import default_config


class Quality(Enum):
    CRUDE = "Crude"
    STANDARD = "Standard"
    FINE = "Fine"
    MASTERWORK = "Masterwork"


@dataclass(frozen=True)
class Check:
    """One uncertain action, described by numbers only.

    power:          skill level + attribute bonus + modifiers (or a child
                    skill's weighted power; the skill layer computes it).
    difficulty:     the task's base difficulty.
    skill_level:    level of the (parent) skill; drives critical success.
    proficiency:    sub-skill proficiency, or None when there is no sub-skill.
                    Lowers difficulty and drives critical failure.
    """

    power: float
    difficulty: float
    skill_level: float = 0.0
    proficiency: float | None = None


@dataclass(frozen=True)
class Assessment:
    """Everything knowable about a check before rolling."""

    power: float
    effective_difficulty: float
    raw_chance: float
    true_chance: float
    margin: float
    quality: Quality  # quality on success
    crit_success_rate: float  # % chance a success is critical
    crit_failure_rate: float  # % chance a failure is a botch

    @property
    def automatic(self) -> bool:
        """100% actions skip the forecast and simply succeed."""
        return self.true_chance >= 100.0

    @property
    def botch_chance(self) -> float:
        """Overall % chance of a botch = chance to fail x critical failure rate."""
        return (100.0 - self.true_chance) * self.crit_failure_rate / 100.0


@dataclass(frozen=True)
class Outcome:
    assessment: Assessment
    success: bool
    critical: bool  # critical success
    botch: bool  # critical failure
    rolls: tuple[float, float] | None  # None for automatic successes

    @property
    def automatic(self) -> bool:
        return self.assessment.automatic

    @property
    def quality(self) -> Quality | None:
        return self.assessment.quality if self.success else None

    @property
    def margin(self) -> float:
        return self.assessment.margin


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def true_chance(raw: float) -> float:
    """% chance that the average of two d100 rolls lands under `raw` (0-100)."""
    r = _clamp(raw, 0.0, 100.0)
    if r <= 50.0:
        return 2.0 * r * r / 100.0
    return 100.0 - 2.0 * (100.0 - r) ** 2 / 100.0


@dataclass(frozen=True)
class Resolver:
    """The resolution rules, read from the [resolution] config section."""

    cfg: Mapping[str, Any]

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None = None) -> "Resolver":
        return cls((config or default_config())["resolution"])

    # --- building blocks -------------------------------------------------
    def attribute_bonus(self, attribute: float) -> float:
        """b(X) = 2 * sqrt(X)."""
        return self.cfg["attribute_bonus_coefficient"] * math.sqrt(max(0.0, attribute))

    def power(self, skill_level: float, attribute: float,
              modifiers: Mapping[str, float] | None = None) -> float:
        """Power for a core skill: level + b(attribute) + modifiers."""
        return skill_level + self.attribute_bonus(attribute) + sum((modifiers or {}).values())

    def effective_difficulty(self, difficulty: float, proficiency: float | None) -> float:
        """Sub-skill proficiency lowers difficulty: halved at proficiency 100."""
        if proficiency is None:
            return difficulty
        p = _clamp(proficiency, 0.0, 100.0)
        return difficulty * (1.0 - p / self.cfg["subskill_proficiency_divisor"])

    def raw_chance(self, power: float, difficulty: float) -> float:
        c = self.cfg
        return _clamp(c["raw_base"] + power - difficulty, c["raw_min"], c["raw_max"])

    def quality(self, margin: float) -> Quality:
        q = self.cfg["quality"]
        if margin >= q["masterwork"]:
            return Quality.MASTERWORK
        if margin >= q["fine"]:
            return Quality.FINE
        if margin >= q["standard"]:
            return Quality.STANDARD
        return Quality.CRUDE

    def crit_success_rate(self, skill_level: float) -> float:
        c = self.cfg["crit_success"]
        rate = c["base"] + c["per_step"] * max(0.0, skill_level) / c["per_levels"]
        return min(c["max"], rate)

    def crit_failure_rate(self, level: float) -> float:
        c = self.cfg["crit_failure"]
        return max(c["min"], c["base"] - c["per_level"] * max(0.0, level))

    # --- the one function -------------------------------------------------
    def assess(self, check: Check) -> Assessment:
        eff = self.effective_difficulty(check.difficulty, check.proficiency)
        raw = self.raw_chance(check.power, eff)
        margin = check.power - eff
        # No sub-skill: both critical rates use the skill itself.
        botch_level = check.skill_level if check.proficiency is None else check.proficiency
        return Assessment(
            power=check.power,
            effective_difficulty=eff,
            raw_chance=raw,
            true_chance=true_chance(raw),
            margin=margin,
            quality=self.quality(margin),
            crit_success_rate=self.crit_success_rate(check.skill_level),
            crit_failure_rate=self.crit_failure_rate(botch_level),
        )

    def resolve(self, check: Check, rng: random.Random | None = None) -> Outcome:
        rng = rng or random.Random()
        a = self.assess(check)
        if a.automatic:
            crit = self.cfg["auto_success_can_crit"] and rng.random() * 100 < a.crit_success_rate
            return Outcome(a, success=True, critical=crit, botch=False, rolls=None)
        rolls = (rng.random() * 100.0, rng.random() * 100.0)
        success = (rolls[0] + rolls[1]) / 2.0 < a.raw_chance
        if success:
            crit = rng.random() * 100 < a.crit_success_rate
            return Outcome(a, success=True, critical=crit, botch=False, rolls=rolls)
        botch = rng.random() * 100 < a.crit_failure_rate
        return Outcome(a, success=False, critical=False, botch=botch, rolls=rolls)
