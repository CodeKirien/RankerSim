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
