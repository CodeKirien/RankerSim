"""Phase 1 forecast tests: Analysis ranges, honest formatting, boxes."""

import pytest

from rankersim.forecast import (Forecast, chance_range, format_chance, format_percent,
                                format_value, render_box, uncertainty)
from rankersim.resolution import Check, Resolver

R = Resolver.from_config()


@pytest.mark.parametrize("analysis, u", [(0, 25), (60, 10), (100, 0), (140, 0)])
def test_uncertainty(analysis, u):
    assert uncertainty(analysis) == pytest.approx(u)


def test_ranges():
    assert format_chance(80, 10) == "70–90%"
    assert chance_range(95, 10) == (85, 100)
    assert chance_range(3, 10) == (0, 13)
    assert format_value(13, 25) == "10–16"
    assert format_value(13, 0) == "13"


@pytest.mark.parametrize("p, s", [
    (0, "0%"), (0.3, "<1%"), (66.4, "66%"), (66.5, "67%"), (99.8, ">99%"), (100, "100%"),
])
def test_format_percent_is_honest(p, s):
    assert format_percent(p) == s


def test_hidden_chance():
    assert format_chance(66, hidden=True) == "??%"


def test_box_shape():
    box = render_box("LOCKPICK", ["Iron-banded chest", "x" * 100])
    assert all(len(line) == 42 for line in box)
    assert box[0].startswith("┌─ LOCKPICK ─") and box[0].endswith("┐")
    assert box[2].endswith("… │")


def lockpick(power, **kw):
    a = R.assess(Check(power=power, difficulty=40, skill_level=20))
    return Forecast("Lockpick", a, target="Iron-banded chest",
                    on_fail=["pick breaks", "noise"], **kw)


def test_lockpick_forecast_like_doc():
    f = lockpick(power=48.8)
    text = f.render()
    assert "SUCCESS 66%" in text
    assert "ON FAIL pick breaks · noise" in text
    assert "QUALITY" not in text and not f.skipped


def test_hidden_forecast_hides_numbers():
    text = lockpick(power=48.8, hidden=True, graded=True, show_crit=True).render()
    assert "SUCCESS ??%" in text and "QUALITY" not in text and "CRIT" not in text


def test_graded_forecast_shows_quality_and_crit():
    text = lockpick(power=80, graded=True, show_crit=True).render()
    assert "QUALITY Masterwork" in text and "CRIT    6%" in text


def test_automatic_action_skips_forecast():
    assert lockpick(power=500).skipped


def test_uncertain_forecast_shows_range():
    assert "SUCCESS 41–91%" in lockpick(power=48.8, uncertainty=25).render()


# --- ranges with the true value at a random, per-instance spot ---------------
from rankersim.forecast import RangeOffsets, value_range  # noqa: E402


def test_offsets_are_fixed_per_instance_and_differ_between_instances():
    import random
    rng = random.Random(5)
    goblin_a, goblin_b = RangeOffsets(rng), RangeOffsets(rng)
    assert goblin_a.get("hit") == goblin_a.get("hit")  # no jumping between turns
    assert goblin_a.get("hit") != goblin_b.get("hit")  # same type, own spot
    assert goblin_a.get("hit") != goblin_a.get("damage")  # each stat on its own


def test_offset_places_truth_off_centre():
    assert chance_range(80, 10, offset=0.0) == (80, 100)  # truth at the bottom
    assert chance_range(80, 10, offset=1.0) == (60, 80)  # truth at the top
    assert chance_range(80, 10, offset=0.25) == (75, 95)
    assert format_chance(80, 10, offset=0.25) == "75–95%"


@pytest.mark.parametrize("offset", [0.0, 0.1, 0.37, 0.5, 0.9, 1.0])
@pytest.mark.parametrize("true", [0, 3, 50, 97, 100])
def test_range_always_contains_the_truth(true, offset):
    lo, hi = chance_range(true, 25, offset)
    assert lo <= true <= hi
    vlo, vhi = value_range(140, 25, offset)
    assert vlo <= 140 <= vhi


def test_range_narrows_with_analysis_until_exact():
    widths = []
    for analysis in (0, 40, 80, 100):
        lo, hi = chance_range(60, uncertainty(analysis), offset=0.3)
        widths.append(hi - lo)
    assert widths == sorted(widths, reverse=True) and widths[-1] == 0
    assert format_chance(60, uncertainty(100), offset=0.3) == "60%"


def test_forecast_uses_its_instance_offset():
    f = lockpick(power=48.8, uncertainty=10, offset=0.0)
    assert "SUCCESS 66–86%" in f.render()
