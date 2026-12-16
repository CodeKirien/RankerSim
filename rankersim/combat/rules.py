"""Combat formulas from the design doc, as pure functions of the [combat] config."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

from ..config import default_config


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


@dataclass(frozen=True)
class CombatRules:
    cfg: Mapping[str, Any]

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None = None) -> "CombatRules":
        return cls((config or default_config())["combat"])

    # --- pools ---------------------------------------------------------------
    def max_hp(self, end: float, enemy: bool = False) -> float:
        """HP = 100 + 140 * sqrt(END), already in display units."""
        hp = self.cfg["hp_base"] + self.cfg["hp_per_sqrt_end"] * math.sqrt(max(0.0, end))
        return self.cap(hp, "enemy_max_hp" if enemy else "player_max_hp")

    def max_stamina(self, end: float, strength: float) -> float:
        c = self.cfg
        return self.cap(c["stamina_base"] + c["stamina_per_sqrt"] * math.sqrt(max(0, end + strength)),
                        "max_stamina")

    def max_mana(self, intelligence: float, wisdom: float) -> float:
        c = self.cfg
        return self.cap(c["mana_base"] + c["mana_per_sqrt"] * math.sqrt(max(0, intelligence + wisdom)),
                        "max_mana")

    def cap(self, value: float, key: str) -> float:
        caps = self.cfg["caps"]
        return min(value, caps[key]) if caps["enabled"] else value

    def lone_wolf_multiplier(self, empty_slots: int, level: float) -> float:
        """1 + (2/3 x empty slots x level factor); level factor 0.25 -> 1.0 at level 100."""
        c = self.cfg["lone_wolf"]
        factor = c["level_floor"] + (1 - c["level_floor"]) * min(100.0, max(0.0, level)) / 100
        return 1 + c["per_empty_slot"] * empty_slots * factor

    def lone_wolf_part(self, multiplier: float, stat: str) -> float:
        """The share of the Lone Wolf bonus one stat (damage, hp, mana, turns) gets."""
        return 1 + self.cfg["lone_wolf"]["share"][stat] * (multiplier - 1)

    # --- notches, weight, and cost -------------------------------------------------
    def notch_power(self, notch: int) -> float:
        return self.cfg["notches"]["power"][notch - 1]

    def notch_stagger(self, notch: int) -> float:
        return self.cfg["notches"]["stagger"][notch - 1]

    def notches_above(self, power: int, stagger: int) -> int:
        return max(0, power + stagger - self.cfg["notches"]["budget"])

    def action_weight(self, weight_class: str, power: int, stagger: int) -> float:
        w = self.cfg["weights"]
        return w[weight_class] + w["per_notch_above_budget"] * self.notches_above(power, stagger)

    def delay(self, weight: float, speed: float, multiplier: float = 1.0) -> float:
        """Timer increase after acting. Lone Wolf divides it by its multiplier."""
        c = self.cfg
        divisor = max(c["min_speed_divisor"], speed + c["speed_offset"])
        return weight * c["delay_scale"] / divisor / multiplier

    def _cost(self, prefix: str, power: int, stagger: int, proficiency: float) -> float:
        c = self.cfg["costs"]
        diff = power + stagger - self.cfg["notches"]["budget"]
        if diff >= 0:
            cost = c[f"{prefix}_base"] + c[f"{prefix}_per_notch_above"] * diff
        else:
            cost = max(c[f"{prefix}_min"], c[f"{prefix}_base"] + c[f"{prefix}_per_notch_below"] * diff)
        discount = c["max_proficiency_discount"] * _clamp(proficiency, 0, 100) / 100
        return cost * (1 - discount)

    def technique_cost(self, power: int, stagger: int, proficiency: float = 0) -> float:
        return self._cost("technique", power, stagger, proficiency)

    def spell_cost(self, power: int, stagger: int, proficiency: float = 0) -> float:
        return self._cost("spell", power, stagger, proficiency)

    # --- speed ------------------------------------------------------------------------
    def weapon_burden(self, weapon_weight: float, b_str: float) -> float:
        return max(0.0, weapon_weight - b_str / 2)

    def armor_burden(self, armor_weight: float, armor_skill: float) -> float:
        return armor_weight * (1 - _clamp(armor_skill, 0, 100) / 100)

    def speed(self, b_dex: float, weapon_burden: float, armor_burden: float) -> float:
        return b_dex - weapon_burden - armor_burden

    # --- hit, damage, defense ------------------------------------------------------
    def hit_raw(self, hit: float, avoid: float) -> float:
        """Hit chance before two-roll averaging: Hit - Avoid, capped 0-100."""
        return _clamp(hit - avoid, 0.0, 100.0)

    def effective_armor(self, rating: float, armor_skill: float) -> float:
        return rating * (0.5 + _clamp(armor_skill, 0, 100) / 200)

    def defense(self, effective_armor: float, toughness: float) -> float:
        return effective_armor + toughness / self.cfg["toughness_defense_divisor"]

    def resistance(self, b_wis: float, resistance_skill: float) -> float:
        return b_wis / 2 + resistance_skill / self.cfg["resistance_skill_divisor"]

    def physical_raw(self, might: float, skill: float, b_str: float, power: int) -> float:
        """Damage before Defense, internal units."""
        return (might + skill / 2 + b_str / 2) * self.notch_power(power)

    def spell_raw(self, base: float, school: float, b_int: float, power: int) -> float:
        return (base + school / 2 + b_int / 2) * self.notch_power(power)

    def element_multiplier(self, element: str | None, weak=(), resist=(), immune=()) -> float:
        e = self.cfg["elements"]
        if element is None:
            return 1.0
        if element in immune:
            return e["immune"]
        if element in weak:
            return e["weak"]
        if element in resist:
            return e["resist"]
        return 1.0

    def display(self, internal_damage: float) -> float:
        """x10 display scale, capped per hit."""
        return self.cap(max(0.0, internal_damage) * self.cfg["display_scale"], "damage")

    def crit_chance(self, weapon_crit: float, precision: float = 0, crit_avoid: float = 0,
                    bonus: float = 0) -> float:
        """Weapon crit + crit skills (Precision) + a move's bonus - enemy crit avoid."""
        return _clamp(weapon_crit + precision * self.cfg["crit_per_precision_level"] + bonus
                      - crit_avoid, 0.0, 100.0)

    @staticmethod
    def _by_level(lo: float, hi: float, level: float) -> float:
        """Linear from `lo` at level 0 to `hi` at level 100."""
        return lo + (hi - lo) * _clamp(level, 0, 100) / 100

    # --- off hand, shields, ranged, thrown ------------------------------------------
    def offhand_hit_penalty(self, dual_wielding: float) -> float:
        d = self.cfg["dual_wielding"]
        return self._by_level(d["hit_penalty_at_0"], d["hit_penalty_at_100"], dual_wielding)

    def offhand_damage(self, dual_wielding: float) -> float:
        d = self.cfg["dual_wielding"]
        return self._by_level(d["damage_at_0"], d["damage_at_100"], dual_wielding)

    def block_chance(self, shield_block: float, shields: float) -> float:
        s = self.cfg["shields"]
        return min(s["max_block"], shield_block + shields / s["block_per_level_divisor"])

    def block_reduction(self, shields: float) -> float:
        s = self.cfg["shields"]
        return self._by_level(s["reduction_at_0"], s["reduction_at_100"], shields)

    def first_strike(self, marksmanship: float) -> float:
        r = self.cfg["ranged"]
        return self._by_level(r["first_strike_at_0"], r["first_strike_at_100"], marksmanship)

    def thrown_damage(self, throwing: float) -> float:
        return 1 + throwing / self.cfg["throwing"]["damage_divisor"]

    def recover_chance(self, throwing: float) -> float:
        t = self.cfg["throwing"]
        return min(t["recover_max"], t["recover_base"] + throwing / t["recover_divisor"])

    def parry_chance(self, one_handed: float) -> float:
        p = self.cfg["parry"]
        return min(p["max"], one_handed / p["per_level_divisor"])

    # --- stagger ---------------------------------------------------------------------
    def stagger_bar(self, rank: str, own: float | None = None) -> float:
        """An enemy's own bar if its data sets one, otherwise its rank's default."""
        return own if own is not None else self.cfg["stagger"][rank]

    def stagger_amount(self, notch: int, skill: float, weakness: bool = False,
                       pressured: bool = False, crit: bool = False) -> float:
        s = self.cfg["stagger"]
        amount = self.notch_stagger(notch) * (1 + skill / s["skill_divisor"])
        if weakness:
            amount *= s["weakness"]
        if pressured:
            amount *= s["pressured"]
        if crit:
            amount *= s["crit"]
        return amount

    def basic_notches(self, weapon_type: str, two_handed: bool = False) -> tuple[int, int]:
        power, stagger = self.cfg["basic_attacks"][weapon_type]
        if two_handed:
            stagger = min(5, stagger + self.cfg["two_handed_stagger_bonus"])
        return power, stagger

    def status(self, status_id: str) -> Mapping[str, Any]:
        return self.cfg["status"][status_id]
