"""Phase 2 tests: XP curve, XP per use, rarity, activity, attribute falloff."""

import json

import pytest

from rankersim.skills import Progression, SkillBook, SkillDef, default_skillbook

P = Progression.from_config()


# --- leveling curve ---------------------------------------------------------
def test_xp_to_next_is_ten_level_squared():
    assert [P.xp_to_next(n) for n in (1, 2, 10)] == [10, 40, 1000]


@pytest.mark.parametrize("level, total", [(20, 24_700), (50, 404_250), (100, 3_283_500)])
def test_total_xp_matches_doc(level, total):
    # "about 25,000 to level 20, 400,000 to level 50, 3.3 million to level 100"
    assert P.total_xp(level) == total


def test_level_79_is_the_halfway_point():
    half = P.total_xp(100) / 2
    assert P.total_xp(79) <= half < P.total_xp(80)


def test_rarity_slows_leveling():
    assert P.xp_to_next(10, "secret") == 2 * P.xp_to_next(10)
    assert P.xp_to_next(10, "divine") == 3 * P.xp_to_next(10)


def test_subskills_use_a_tenth_of_the_curve():
    assert P.xp_to_next(10, subskill=True) == pytest.approx(100)


# --- XP per use ---------------------------------------------------------------
@pytest.mark.parametrize("raw, mult", [(0, 3.0), (25, 2.0), (50, 1.0), (75, 0.55), (100, 0.1)])
def test_challenge_multiplier(raw, mult):
    assert P.challenge(raw) == pytest.approx(mult)


def test_xp_per_use_rules():
    assert P.xp_per_use(20, 50) == 200  # 10 x difficulty x 1.0
    assert P.xp_per_use(20, 50, success=False) == 100  # failure gives half
    assert P.xp_per_use(20, 50, automatic=True) == pytest.approx(20)  # x0.1
    assert P.xp_per_use(20, 50, activity="moderate") == 400
    assert P.xp_per_use(20, 50, activity="rare") == 1000


@pytest.mark.parametrize("level", [50, 99])
def test_expected_pace_near_own_level(level):
    # Even match at difficulty = level: about 50 uses per level at 50, ~100 near 99.
    uses = P.xp_to_next(level) / P.xp_per_use(level, 50)
    assert uses == pytest.approx(level)


@pytest.mark.parametrize("activity, uses", [("frequent", 5000), ("moderate", 2500), ("rare", 1000)])
def test_uses_to_master_by_activity(activity, uses):
    total = sum(P.xp_to_next(n) / P.xp_per_use(n, 50, activity) for n in range(1, 100))
    assert total == pytest.approx(uses, rel=0.02)


# --- attribute falloff --------------------------------------------------------
@pytest.mark.parametrize("levels, score", [
    ([8, 6, 4], 16.6),                # early game
    ([100], 100),                     # specialist
    ([60, 50, 40, 30, 20], 170),      # balanced
    ([100] * 10, 550),                # endgame generalist
    ([100] * 12, 570),                # 10% for every skill after the tenth
])
def test_falloff_table(levels, score):
    assert P.falloff(levels) == pytest.approx(score)


def test_falloff_sorts_first():
    assert P.falloff([4, 8, 6]) == pytest.approx(16.6)


# --- data -----------------------------------------------------------------------
def test_skill_data_loads_and_is_valid():
    book = default_skillbook()
    assert book["swords"].attributes == {"STR": 0.5, "DEX": 0.5}
    assert book["flame_blade"].parents == {"swords": 0.4, "fire_magic": 0.4}
    for d in book:
        assert d.tier in P.cfg["rarity"]
        assert d.activity in P.cfg["activity"]


def test_data_validation_catches_mistakes(tmp_path):
    bad = [{"id": "x", "name": "X", "kind": "core", "attributes": {"STR": 0.6, "DEX": 0.6}}]
    path = tmp_path / "skills.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="100%"):
        SkillBook.load(path)
    with pytest.raises(ValueError, match="unknown skill"):
        SkillBook([SkillDef(id="y", name="Y", kind="subskill", parent="nope")])


def test_doc_example_entry_parses():
    d = SkillDef.from_dict({"id": "desperate_evasion", "name": "Desperate Evasion",
                            "kind": "core", "tier": "secret", "attribute": "DEX",
                            "listens_for": ["evasion"],
                            "unlock": {"count": 30, "tag": "evasion", "while": "hp_below_25"},
                            "evolves_at": [10, 25, 50]})
    assert d.attributes == {"DEX": 1.0} and len(d.unlock) == 1
