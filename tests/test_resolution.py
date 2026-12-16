"""Phase 1 tests, anchored to the design doc's worked examples."""

import random

import pytest

from rankersim.config import default_config
from rankersim.resolution import Check, Quality, Resolver, true_chance

R = Resolver.from_config()


# --- true chance (two-roll averaging) ---------------------------------------
@pytest.mark.parametrize("raw, expected", [
    (0, 0.0), (25, 12.5), (50, 50.0), (75, 87.5), (100, 100.0),
])
def test_true_chance_doc_values(raw, expected):
    assert true_chance(raw) == pytest.approx(expected)


def test_true_chance_symmetric_and_monotonic():
    prev = -1.0
    for raw in range(101):
        assert true_chance(raw) + true_chance(100 - raw) == pytest.approx(100.0)
        assert true_chance(raw) >= prev
        prev = true_chance(raw)


def test_raw_chance_matches_and_clamps():
    assert R.raw_chance(40, 40) == 50  # matching the difficulty
    assert R.raw_chance(65, 40) == 75  # beating it by 25
    assert R.raw_chance(15, 40) == 25  # falling 25 short
    assert R.raw_chance(500, 0) == 100
    assert R.raw_chance(0, 500) == 0


def test_attribute_bonus():
    assert R.attribute_bonus(0) == 0
    assert R.attribute_bonus(100) == pytest.approx(20)
    assert R.attribute_bonus(120) == pytest.approx(21.909, abs=1e-3)


# --- quality bands ----------------------------------------------------------
@pytest.mark.parametrize("margin, quality", [
    (-0.01, Quality.CRUDE), (0, Quality.STANDARD), (14.99, Quality.STANDARD),
    (15, Quality.FINE), (29.99, Quality.FINE), (30, Quality.MASTERWORK),
])
def test_quality_bands(margin, quality):
    assert R.quality(margin) == quality


# --- critical success / failure ---------------------------------------------
@pytest.mark.parametrize("level, rate", [(0, 5), (20, 6), (45, 7.25), (100, 10), (150, 10)])
def test_crit_success_rate(level, rate):
    assert R.crit_success_rate(level) == pytest.approx(rate)


@pytest.mark.parametrize("level, rate", [(0, 20), (50, 10.5), (100, 1), (150, 1)])
def test_crit_failure_rate(level, rate):
    assert R.crit_failure_rate(level) == pytest.approx(rate)


def test_botch_examples_from_doc():
    # A beginner who fails half the time botches about 10% of attempts.
    beginner = R.assess(Check(power=10, difficulty=10, skill_level=1))
    assert beginner.true_chance == 50
    assert beginner.botch_chance == pytest.approx(10, abs=0.2)
    # A recipe master who fails 0.2% of the time botches about once in 50,000.
    master = R.assess(Check(power=66.9, difficulty=40, skill_level=45, proficiency=100))
    assert 1 / (master.botch_chance / 100) == pytest.approx(50_000, rel=0.05)


def test_alchemy_worked_example():
    """Alchemy 45, Healing Potion 100, INT 120, base difficulty 40."""
    power = R.power(skill_level=45, attribute=120)
    assert power == pytest.approx(66.9, abs=0.05)
    a = R.assess(Check(power=power, difficulty=40, skill_level=45, proficiency=100))
    assert a.effective_difficulty == pytest.approx(20)
    assert a.true_chance == pytest.approx(99.8, abs=0.05)
    assert a.margin == pytest.approx(46.9, abs=0.05)
    assert a.quality == Quality.MASTERWORK
    assert a.crit_success_rate == pytest.approx(7.25)
    assert a.crit_failure_rate == pytest.approx(1)


def test_modifiers_add_to_power():
    assert R.power(10, 0, {"fine tools": 5, "night": -3}) == 12


# --- the roll ---------------------------------------------------------------
def test_automatic_success_skips_rolls():
    out = R.resolve(Check(power=200, difficulty=0), random.Random(1))
    assert out.success and out.automatic and out.rolls is None


def test_zero_chance_never_succeeds():
    rng = random.Random(2)
    assert not any(R.resolve(Check(power=0, difficulty=500), rng).success for _ in range(2000))


def test_seeded_rolls_are_deterministic():
    check = Check(power=30, difficulty=40, skill_level=30)
    a = [R.resolve(check, random.Random(7)) for _ in range(3)]
    assert a[0] == a[1] == a[2]


@pytest.mark.parametrize("power", [20, 40, 50, 65, 80])
def test_rolled_rates_match_forecast(power):
    """Honest odds: empirical rates match the assessed chances."""
    check = Check(power=power, difficulty=50, skill_level=40, proficiency=10)
    a = R.assess(check)
    rng = random.Random(power)
    n = 40_000
    outs = [R.resolve(check, rng) for _ in range(n)]
    succ = sum(o.success for o in outs) / n * 100
    crit = sum(o.critical for o in outs) / n * 100
    botch = sum(o.botch for o in outs) / n * 100
    assert succ == pytest.approx(a.true_chance, abs=1.0)
    assert crit == pytest.approx(a.true_chance * a.crit_success_rate / 100, abs=0.6)
    assert botch == pytest.approx(a.botch_chance, abs=0.6)


def test_successes_carry_quality_failures_do_not():
    rng = random.Random(3)
    check = Check(power=40, difficulty=50)
    for _ in range(200):
        o = R.resolve(check, rng)
        assert (o.quality is not None) == o.success
        if o.success:
            assert o.quality == Quality.CRUDE  # lucky success below difficulty
        assert not (o.critical and o.botch)


def test_config_is_the_single_source():
    cfg = default_config()
    custom = {**cfg, "resolution": {**cfg["resolution"],
                                    "quality": {"standard": 0, "fine": 5, "masterwork": 10}}}
    assert Resolver.from_config(custom).quality(6) == Quality.FINE
