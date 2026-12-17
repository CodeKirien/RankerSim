"""Phase 3 tests: combat formulas against the design doc's numbers."""

import pytest

from rankersim.combat.rules import CombatRules

R = CombatRules.from_config()


@pytest.mark.parametrize("end, hp", [(16, 660), (170, 1925), (550, 3383)])
def test_hp_table(end, hp):
    # Doc: early 660, mid ~1,920, late ~3,390
    assert R.max_hp(end) == pytest.approx(hp, abs=1)


def test_early_stamina_about_38():
    assert R.max_stamina(16, 15) == pytest.approx(38, abs=0.5)


def test_mana_formula():
    assert R.max_mana(50, 50) == pytest.approx(60)


def test_caps():
    assert R.max_hp(10**7) == 9999
    assert R.max_hp(10**7, enemy=True) > 9999
    assert R.display(5000) == 9999


@pytest.mark.parametrize("power, stagger, cost", [
    (3, 3, 10), (4, 4, 22), (5, 5, 34), (2, 2, 6), (1, 1, 4), (4, 2, 10),
])
def test_technique_cost(power, stagger, cost):
    assert R.technique_cost(power, stagger) == pytest.approx(cost)


@pytest.mark.parametrize("power, stagger, cost", [(3, 3, 9), (4, 4, 19), (5, 5, 29), (1, 1, 3)])
def test_spell_cost(power, stagger, cost):
    assert R.spell_cost(power, stagger) == pytest.approx(cost)


def test_proficiency_halves_cost_at_100():
    assert R.technique_cost(4, 4, proficiency=100) == pytest.approx(11)
    assert R.spell_cost(3, 3, proficiency=50) == pytest.approx(6.75)


def test_early_stamina_budget_matches_doc():
    sp = R.max_stamina(16, 15)  # ~38
    assert 3 <= sp // R.technique_cost(3, 3) <= 4  # 3-4 standard techniques
    assert 1 <= sp // R.technique_cost(4, 4) <= 2  # 1-2 eight-notch techniques
    assert sp // R.technique_cost(5, 5) == 1  # once per fight


@pytest.mark.parametrize("cls, power, stagger, weight", [
    ("light", 2, 1, 0.8), ("normal", 3, 3, 1.0), ("heavy", 4, 3, 1.4),
    ("big", 3, 3, 1.5), ("normal", 5, 5, 1.4),
])
def test_action_weight(cls, power, stagger, weight):
    assert R.action_weight(cls, power, stagger) == pytest.approx(weight)


def test_delay_and_minimum_divisor():
    assert R.delay(1.0, 0) == pytest.approx(5.0)  # 100 / 20
    assert R.delay(1.0, 30) == pytest.approx(2.0)
    assert R.delay(1.0, -100) == pytest.approx(20.0)  # divisor never below 5
    assert R.delay(1.0, 0, multiplier=2.0) == pytest.approx(2.5)  # Lone Wolf hook


def test_burdens_and_speed():
    assert R.weapon_burden(10, b_str=8) == 6
    assert R.weapon_burden(2, b_str=8) == 0
    assert R.armor_burden(10, armor_skill=50) == 5
    assert R.speed(20, 6, 5) == 9


def test_hit_raw_is_hit_minus_avoid_capped():
    assert R.hit_raw(90, 20) == 70
    assert R.hit_raw(300, 0) == 100 and R.hit_raw(10, 50) == 0


def test_armor_and_defense():
    assert R.effective_armor(10, 0) == 5  # untrained wearers get half
    assert R.effective_armor(10, 100) == 10
    assert R.defense(5, 10) == 7  # + Toughness / 5


def test_resistance():
    assert R.resistance(b_wis=20, resistance_skill=50) == 20


def test_damage_formulas():
    assert R.physical_raw(might=3, skill=20, b_str=8, power=3) == 17
    assert R.physical_raw(might=3, skill=20, b_str=8, power=5) == pytest.approx(25.5)
    assert R.spell_raw(base=8, school=20, b_int=10, power=1) == pytest.approx(13.8)
    assert R.display(11) == 110


@pytest.mark.parametrize("element, mult", [
    ("fire", 1.5), ("earth", 0.5), ("dark", 0.0), ("wind", 1.0), (None, 1.0),
])
def test_elements(element, mult):
    assert R.element_multiplier(element, weak=("fire",), resist=("earth",),
                                immune=("dark",)) == mult


def test_opposed_pairs():
    opp = R.cfg["elements"]["opposites"]
    for a, b in [("fire", "water"), ("earth", "wind"), ("light", "dark")]:
        assert opp[a] == b and opp[b] == a


def test_notch_tables():
    assert [R.notch_power(n) for n in range(1, 6)] == [0.6, 0.8, 1.0, 1.25, 1.5]
    assert [R.notch_stagger(n) for n in range(1, 6)] == [5, 10, 15, 20, 30]


@pytest.mark.parametrize("weapon, notches", [
    ("brawling", (2, 3)), ("daggers", (2, 1)), ("swords", (3, 2)), ("axes", (4, 3)),
    ("hammers", (3, 4)), ("polearms", (3, 3)), ("bows", (3, 2)), ("crossbows", (4, 2)),
    ("explosives", (4, 4)), ("shield_bash", (1, 4)),
])
def test_basic_attack_table(weapon, notches):
    assert R.basic_notches(weapon) == notches


def test_two_handed_adds_a_stagger_notch_up_to_five():
    assert R.basic_notches("hammers", two_handed=True) == (3, 5)
    assert R.basic_notches("explosives", two_handed=True) == (4, 5)


def test_stagger_per_hit():
    assert R.stagger_amount(3, 0) == 15
    assert R.stagger_amount(3, 100) == pytest.approx(22.5)  # x (1 + skill / 200)
    assert R.stagger_amount(3, 0, weakness=True) == 30
    assert R.stagger_amount(3, 0, pressured=True) == pytest.approx(19.5)
    assert R.stagger_amount(3, 0, crit=True) == pytest.approx(22.5)


def test_parry_chance():
    assert R.parry_chance(40) == 10
    assert R.parry_chance(200) == 25  # max 25%


def test_crit_chance_single_value():
    # weapon 5 + Precision 20 x 0.1 + bonus 1 - avoid 2
    assert R.crit_chance(5, 20, crit_avoid=2, bonus=1) == pytest.approx(6)
