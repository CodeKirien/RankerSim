"""Phase 4 tests: the balance simulator and the Lone Wolf multiplier."""

import random

import pytest

from rankersim import balance
from rankersim.balance import (break_even, fighter, mirror, notch_check, notch_table, people,
                               with_overrides)
from rankersim.combat.battle import Action, Battle
from rankersim.combat.rules import CombatRules
from rankersim.config import default_config

CFG = default_config()
R = CombatRules.from_config()


# --- Lone Wolf -----------------------------------------------------------------
@pytest.mark.parametrize("empty, mult", [(3, 3.0), (2, 2.333), (1, 1.667), (0, 1.0)])
def test_lone_wolf_multiplier_table(empty, mult):
    assert R.lone_wolf_multiplier(empty, 100) == pytest.approx(mult, abs=1e-3)


def test_lone_wolf_level_factor():
    assert R.lone_wolf_multiplier(3, 0) == pytest.approx(1.5)  # a quarter of the bonus
    assert R.lone_wolf_multiplier(3, 50) == pytest.approx(1 + 2 * 0.625)


def wolf_battle(size, applies=None):
    cfg = with_overrides({"combat.lone_wolf.share": applies} if applies else None)
    party = [fighter(cfg, "mid", "[Lead]", lone_wolf=100)]
    party += [fighter(cfg, "mid", f"[Ally {i}]") for i in range(1, size)]
    return Battle(party, [mirror(cfg, "mid")], rng=random.Random(1), config=cfg)


FULL = "{ damage = 1.0, hp = 1.0, mana = 1.0, turns = 1.0 }"


def test_lone_wolf_scales_hp_mana_damage_and_turns_by_empty_slots():
    plain = Battle([fighter(CFG, "mid")], [mirror(CFG, "mid")], rng=random.Random(1))
    solo, duo, full = wolf_battle(1, FULL), wolf_battle(2, FULL), wolf_battle(4, FULL)
    base, foe = plain.party[0], plain.enemies[0]
    assert solo.party[0].max_hp == pytest.approx(3 * base.max_hp)
    assert solo.party[0].max_mana == pytest.approx(3 * base.max_mana)
    assert duo.party[0].max_hp == pytest.approx(7 / 3 * base.max_hp)
    assert full.party[0].max_hp == pytest.approx(base.max_hp)
    dmg = lambda b: b.profile(b.party[0], Action("attack", b.enemies[0])).damage
    assert dmg(solo) == pytest.approx(3 * dmg(plain))
    assert solo._delay(solo.party[0], 1.0) == pytest.approx(plain._delay(base, 1.0) / 3)


def test_default_share_is_045_for_damage_and_turns():
    plain = Battle([fighter(CFG, "mid")], [mirror(CFG, "mid")], rng=random.Random(1))
    solo = wolf_battle(1)
    dmg = lambda x: x.profile(x.party[0], Action("attack", x.enemies[0])).damage
    assert dmg(solo) == pytest.approx(1.9 * dmg(plain))
    assert solo._delay(solo.party[0], 1.0) == pytest.approx(plain._delay(plain.party[0], 1.0) / 1.9)
    assert solo.party[0].max_hp == pytest.approx(3 * plain.party[0].max_hp)


def test_only_the_protagonist_gets_lone_wolf():
    lead = fighter(CFG, "mid", "[Lead]", lone_wolf=100)
    companion = fighter(CFG, "mid", "[Companion]", lone_wolf=100)
    companion.protagonist = False  # has the skill, but is not the protagonist
    b = Battle([lead, companion], [mirror(CFG, "mid")], rng=random.Random(1))
    assert b.party[0].lone_wolf > 1.0
    assert b.party[1].lone_wolf == 1.0


def test_lone_wolf_share_is_configurable():
    plain = Battle([fighter(CFG, "mid")], [mirror(CFG, "mid")], rng=random.Random(1))
    dmg = lambda x: x.profile(x.party[0], Action("attack", x.enemies[0])).damage
    b = wolf_battle(1, applies="{ damage = 0.0, hp = 1.0, mana = 1.0, turns = 1.0 }")
    assert dmg(b) == pytest.approx(dmg(plain))  # no damage bonus
    assert b.party[0].max_hp == pytest.approx(3 * plain.party[0].max_hp)
    half = wolf_battle(1, applies="{ damage = 0.5, hp = 1.0, mana = 1.0, turns = 0.5 }")
    assert dmg(half) == pytest.approx(2 * dmg(plain))  # half of the x3 bonus = x2
    assert half._delay(half.party[0], 1.0) == pytest.approx(plain._delay(plain.party[0], 1.0) / 2)


# --- builds and overrides -----------------------------------------------------------
@pytest.mark.parametrize("stage, hit, defense, hp", [
    ("early", 110, 2, 660), ("mid", 380, 15, 1925), ("late", 680, 40, 3383),
])
def test_stage_builds_match_doc_targets(stage, hit, defense, hp):
    b = Battle([fighter(CFG, stage)], [mirror(CFG, stage)], rng=random.Random(0))
    me, foe = b.party[0], b.enemies[0]
    assert b.profile(me, Action("attack", foe)).damage == pytest.approx(hit, abs=2)
    assert b.defense(foe) == pytest.approx(defense, abs=0.1)
    assert me.max_hp == pytest.approx(hp, abs=1)


def test_overrides_copy_and_parse():
    cfg = with_overrides({"combat.stagger.regular": "120", "combat.lone_wolf.level_floor":
                          "0.5"})
    assert cfg["combat"]["stagger"]["regular"] == 120
    assert cfg["combat"]["lone_wolf"]["level_floor"] == 0.5
    assert default_config()["combat"]["stagger"]["regular"] == 100  # untouched
    with pytest.raises(KeyError):
        with_overrides({"combat.nope": "1"})


# --- metrics --------------------------------------------------------------------------
@pytest.mark.parametrize("stage", ["early", "mid", "late"])
def test_even_fights_take_about_five_hits(stage):
    r = balance.even_fight(CFG, stage, 80, random.Random(2))
    assert CFG["balance"]["target_hits_low"] <= r["hits_to_down"].mean <= \
        CFG["balance"]["target_hits_high"]
    assert 0.3 <= r["party_win_rate"] <= 0.7  # a mirror match is a coin flip


def test_heavier_stagger_staggers_sooner():
    by = balance.stagger_by_notch(CFG, "mid", 8, random.Random(3))
    means = [by[n]["regular"]["hits_to_stagger"].mean for n in (3, 4, 5)]
    assert means == sorted(means, reverse=True)


def test_break_even_and_people():
    assert break_even({1: 1.0, 2: 0.8, 3: 0.2, 4: 0.0}) == pytest.approx(2.5)
    assert break_even({1: 0.3, 2: 0.0}) == pytest.approx(0.8)
    plain = {1: 1.0, 2: 2.5, 3: 3.6, 4: 4.8}
    assert people(3.6, plain) == pytest.approx(3.0)
    assert people(3.05, plain) == pytest.approx(2.5)


def test_notch_budget_holds_and_check_detects_dominance():
    assert notch_check(notch_table(CFG)) == []
    rows = [{"notches": "3/3", "total": 6, "damage_per_time": 1, "stagger_per_time": 1,
             "stamina": 10},
            {"notches": "4/4", "total": 8, "damage_per_time": 1.1, "stagger_per_time": 1.1,
             "stamina": 9}]
    assert notch_check(rows) == ["4/4 dominates 3/3"]


def test_seeded_runs_repeat():
    a = balance.even_fight(CFG, "early", 20, random.Random(9))
    b = balance.even_fight(CFG, "early", 20, random.Random(9))
    assert a["hits_to_down"].mean == b["hits_to_down"].mean


def test_full_report_runs():
    text = balance.report(balance.run(fights=8, seed=1, stages=("early",)))
    assert "== Targets ==" in text and "PASS" in text
