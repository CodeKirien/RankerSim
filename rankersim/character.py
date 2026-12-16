"""Phase 2: a character's skills, attributes, XP, unlocks, and evolutions.

Actions emit tags; skills listen for tags. `Character.record()` is the one
entry point that turns a tagged action into unlock progress and XP.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .resolution import Check, Outcome, Resolver
from .skills import ATTRIBUTES, Progression, SkillBook, SkillDef, default_skillbook

CONDITION_KEYS = ({"tag", "count"}, {"tag", "count", "while"}, {"item"}, {"flag"},
                  {"skill", "level"})


@dataclass
class SkillState:
    id: str  # the skill's slot; evolved forms keep their original slot id
    level: int = 1
    xp: float = 0.0  # progress toward the next level
    form: str | None = None  # current evolved form, if any
    milestones_done: set[int] = field(default_factory=set)


@dataclass
class UseResult:
    """What one tagged action did to the character."""

    xp: dict[str, float] = field(default_factory=dict)
    level_ups: list[tuple[str, int, int]] = field(default_factory=list)
    unlocked: list[str] = field(default_factory=list)
    evolutions: list[tuple[str, int, tuple[str, ...]]] = field(default_factory=list)


class Character:
    def __init__(self, name: str = "[placeholder]", book: SkillBook | None = None,
                 progression: Progression | None = None, resolver: Resolver | None = None):
        self.name = name
        self.book = book or default_skillbook()
        self.prog = progression or Progression.from_config()
        self.resolver = resolver or Resolver.from_config()
        self.skills: dict[str, SkillState] = {}
        self.items: Counter[str] = Counter()
        self.flags: set[str] = set()
        self.tag_counts: Counter[tuple[str, str | None]] = Counter()
        # Combat state that outlives a fight (Phase 3).
        self.equipment: dict[str, str | None] = {"weapon": None, "armor": None}
        self.hp: float | None = None  # None = full
        self.mana: float | None = None
        self.down = False  # stays down until revived, even after a fight
        self.conditions: dict[str, int] = {}  # statuses that persist (poison)
        self.deaths = 0
        # Only the protagonist can draw on Lone Wolf.
        self.protagonist = False
        # Companions: their id in companions.json, and how they act in battle
        # (manual | assault | support | conserve; see combat/tactics.py).
        self.companion_id: str | None = None
        self.tactic = "manual"
        # Fixed attributes instead of ones computed from skills (balance builds).
        self.attribute_override: dict[str, float] | None = None

    # --- lookup ----------------------------------------------------------
    def has(self, skill_id: str) -> bool:
        return skill_id in self.skills

    def level(self, skill_id: str) -> int:
        state = self.skills.get(skill_id)
        return state.level if state else 0

    def definition(self, skill_id: str) -> SkillDef:
        """The skill's current definition, after any evolution."""
        state = self.skills.get(skill_id)
        return self.book.form(skill_id, state.form if state else None)

    def subskills_of(self, skill_id: str) -> list[SkillState]:
        """Sub-skills live on their parent's detail page."""
        return [s for s in self.skills.values() if self.book[s.id].parent == skill_id]

    def main_list(self) -> list[SkillState]:
        """The main skill list leaves sub-skills out."""
        return [s for s in self.skills.values() if self.book[s.id].kind != "subskill"]

    # --- attributes and power -------------------------------------------
    def attributes(self) -> dict[str, float]:
        if self.attribute_override is not None:
            return {a: float(self.attribute_override.get(a, 0.0)) for a in ATTRIBUTES}
        contributions: dict[str, list[float]] = {a: [] for a in ATTRIBUTES}
        for state in self.skills.values():
            d = self.definition(state.id)
            if d.feeds_attributes:
                for attr, share in d.attributes.items():
                    contributions[attr].append(state.level * share)
        return {a: self.prog.falloff(v) for a, v in contributions.items()}

    def total_attributes(self) -> float:
        return sum(self.attributes().values())

    def _bonus(self, split: Mapping[str, float], attrs: Mapping[str, float]) -> float:
        """Attribute bonuses are averaged (weighted by the split), never added."""
        return sum(share * self.resolver.attribute_bonus(attrs[a]) for a, share in split.items())

    def power(self, skill_id: str, modifiers: Mapping[str, float] | None = None) -> float:
        d = self.definition(skill_id)
        attrs = self.attributes()
        mods = sum((modifiers or {}).values())
        if d.kind == "subskill":
            return self.power(d.parent, modifiers)
        if d.kind == "child":
            if not self.has(skill_id):
                raise ValueError(f"{skill_id} is not unlocked")
            weights = {skill_id: d.self_weight, **d.parents}
            total = sum(weights.values())
            scale = min(1.0, self.prog.cfg["child_weight_cap"] / total)
            skill_part = sum(w * scale * self.level(s) for s, w in weights.items())
            return skill_part + self._bonus(d.attributes, attrs) + mods
        if d.kind == "core":
            return self.level(skill_id) + self._bonus(d.attributes, attrs) + mods
        raise ValueError(f"{d.kind} skills add no raw power")

    def check(self, skill_id: str, difficulty: float,
              modifiers: Mapping[str, float] | None = None) -> Check:
        d = self.definition(skill_id)
        if d.kind == "subskill":
            return Check(power=self.power(skill_id, modifiers), difficulty=difficulty,
                         skill_level=self.level(d.parent), proficiency=self.level(skill_id))
        return Check(power=self.power(skill_id, modifiers), difficulty=difficulty,
                     skill_level=self.level(skill_id))

    # --- unlocks -----------------------------------------------------------
    def condition_met(self, cond: Mapping[str, Any]) -> bool:
        keys = set(cond)
        if keys not in CONDITION_KEYS:
            raise ValueError(f"unknown unlock condition {dict(cond)}")
        if "tag" in cond:
            return self.tag_counts[(cond["tag"], cond.get("while"))] >= cond["count"]
        if "item" in cond:
            return self.items[cond["item"]] > 0
        if "flag" in cond:
            return cond["flag"] in self.flags
        return self.level(cond["skill"]) >= cond["level"]

    def check_unlocks(self) -> list[str]:
        new = []
        for d in self.book:
            if d.kind == "evolution" or self.has(d.id) or not d.unlock:
                continue
            if all(self.condition_met(c) for c in d.unlock):
                self.skills[d.id] = SkillState(d.id, level=self._starting_level(d))
                new.append(d.id)
        return new

    def _starting_level(self, d: SkillDef) -> int:
        if d.kind != "child":
            return 1
        lowest = min(self.level(p) for p in d.parents)
        return max(1, math.floor(self.prog.cfg["child_start_fraction"] * lowest))

    def give_item(self, item: str, count: int = 1) -> list[str]:
        self.items[item] += count
        return self.check_unlocks()

    def grant_flag(self, flag: str) -> list[str]:
        """Catalysts, teachers, discoveries, bond ranks, near-death moments."""
        self.flags.add(flag)
        return self.check_unlocks()

    # --- XP ----------------------------------------------------------------
    def xp_needed(self, skill_id: str) -> float:
        d = self.definition(skill_id)
        return self.prog.xp_to_next(self.level(skill_id), d.tier, d.kind == "subskill")

    def gain_xp(self, skill_id: str, xp: float, result: UseResult | None = None) -> UseResult:
        result = result or UseResult()
        state = self.skills[skill_id]
        result.xp[skill_id] = result.xp.get(skill_id, 0.0) + xp
        old = state.level
        state.xp += xp
        while state.level < self.prog.max_level and state.xp >= self.xp_needed(skill_id):
            state.xp -= self.xp_needed(skill_id)
            state.level += 1
        if state.level >= self.prog.max_level:
            state.level, state.xp = self.prog.max_level, 0.0
        if state.level != old:
            result.level_ups.append((skill_id, old, state.level))
            d = self.definition(skill_id)
            for m in d.evolves_at:
                options = d.evolutions.get(str(m), ())
                if old < m <= state.level and options and m not in state.milestones_done:
                    result.evolutions.append((skill_id, m, options))
        return result

    def record(self, tags: Iterable[str], difficulty: float, raw: float, success: bool,
               automatic: bool = False, states: Iterable[str] = ()) -> UseResult:
        """One tagged action: counts toward unlocks, then trains listening skills."""
        tags, states = set(tags), set(states)
        for tag in tags:
            self.tag_counts[(tag, None)] += 1
            for s in states:
                self.tag_counts[(tag, s)] += 1
        result = UseResult(unlocked=self.check_unlocks())

        def xp_for(skill_id: str) -> float:
            return self.prog.xp_per_use(difficulty, raw, self.definition(skill_id).activity,
                                        success, automatic)

        trained = [s for s in list(self.skills)
                   if tags & set(self.definition(s).listens_for)]
        for s in trained:
            self.gain_xp(s, xp_for(s), result)
        # Using a sub-skill trains its parent; using a child shares XP with parents.
        for s in trained:
            d = self.definition(s)
            if d.kind == "subskill" and d.parent not in result.xp and self.has(d.parent):
                self.gain_xp(d.parent, xp_for(d.parent), result)
            if d.kind == "child":
                share = d.parent_xp_share if d.parent_xp_share is not None \
                    else self.prog.cfg["parent_xp_share"]
                for p in d.parents:
                    if p not in trained and self.has(p):
                        self.gain_xp(p, share * result.xp[s], result)
        result.unlocked += self.check_unlocks()  # mastery-based unlocks
        return result

    def attempt(self, skill_id: str, difficulty: float, tags: Iterable[str] | None = None,
                modifiers: Mapping[str, float] | None = None, states: Iterable[str] = (),
                rng: random.Random | None = None) -> tuple[Outcome, UseResult]:
        """Resolve a check with this character's skill, then record the tags."""
        d = self.definition(skill_id)
        outcome = self.resolver.resolve(self.check(skill_id, difficulty, modifiers), rng)
        tags = set(tags or d.listens_for or [skill_id])
        use = self.record(tags, difficulty, outcome.assessment.raw_chance, outcome.success,
                          outcome.automatic, states)
        return outcome, use

    # --- evolution -----------------------------------------------------------
    def pending_evolutions(self) -> list[tuple[str, int, tuple[str, ...]]]:
        out = []
        for state in self.skills.values():
            d = self.definition(state.id)
            for m in d.evolves_at:
                options = d.evolutions.get(str(m), ())
                if options and state.level >= m and m not in state.milestones_done:
                    out.append((state.id, m, options))
        return out

    def evolve(self, skill_id: str, milestone: int, choice: str | None) -> None:
        """Pick an evolution path, or pass None to keep the current form."""
        state = self.skills[skill_id]
        options = self.definition(skill_id).evolutions.get(str(milestone), ())
        if (skill_id, milestone, options) not in self.pending_evolutions():
            raise ValueError(f"no evolution pending for {skill_id} at {milestone}")
        if choice is not None:
            if choice not in options:
                raise ValueError(f"{choice} is not an option for {skill_id}")
            state.form = choice
        state.milestones_done.add(milestone)


# --- saving and loading ----------------------------------------------------------------
def character_to_dict(ch: Character) -> dict[str, Any]:
    """Everything about a character that must survive a save. Equipment is saved
    by item id (on-the-fly Item objects from the simulator are saved by their id)."""
    return {
        "name": ch.name,
        "protagonist": ch.protagonist,
        "companion_id": ch.companion_id,
        "tactic": ch.tactic,
        "skills": {s.id: {"level": s.level, "xp": s.xp, "form": s.form,
                          "milestones_done": sorted(s.milestones_done)}
                   for s in ch.skills.values()},
        "items": dict(ch.items),
        "flags": sorted(ch.flags),
        "tag_counts": [[tag, state, n] for (tag, state), n in ch.tag_counts.items()],
        "equipment": {slot: getattr(item, "id", item) for slot, item in ch.equipment.items()},
        "hp": ch.hp, "mana": ch.mana, "down": ch.down,
        "conditions": dict(ch.conditions), "deaths": ch.deaths,
    }


def character_from_dict(d: Mapping[str, Any], book: SkillBook | None = None) -> Character:
    ch = Character(d["name"], book=book)
    ch.protagonist = d.get("protagonist", False)
    ch.companion_id = d.get("companion_id")
    ch.tactic = d.get("tactic", "manual")
    for skill_id, s in d["skills"].items():
        ch.skills[skill_id] = SkillState(skill_id, level=s["level"], xp=s["xp"], form=s["form"],
                                         milestones_done=set(s["milestones_done"]))
    ch.items = Counter(d["items"])
    ch.flags = set(d["flags"])
    ch.tag_counts = Counter({(tag, state): n for tag, state, n in d["tag_counts"]})
    ch.equipment = dict(d["equipment"])
    ch.hp, ch.mana, ch.down = d["hp"], d["mana"], d["down"]
    ch.conditions = dict(d["conditions"])
    ch.deaths = d["deaths"]
    return ch
