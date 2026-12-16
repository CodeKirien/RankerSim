"""Phase 2 tests: a character's unlocks, XP routing, attributes, and power."""

import random
from dataclasses import replace

import pytest

from rankersim.actions import can_attempt, default_actions, forecast, perform
from rankersim.character import Character, SkillState
from rankersim.resolution import Quality
from rankersim.skills import SkillBook

A = default_actions()


def make(**levels):
    ch = Character()
    for skill, level in levels.items():
        ch.skills[skill] = SkillState(skill, level=level)
    return ch


def fixed_attributes(ch, **attrs):
    base = dict.fromkeys(("STR", "DEX", "END", "INT", "WIS", "CHA"), 0.0)
    ch.attributes = lambda: {**base, **attrs}
    return ch


# --- unlocks ------------------------------------------------------------------
def test_free_unlock_first_herb():
    ch = Character()
    assert not ch.has("foraging")
    _, use = perform(ch, A["forage"], 5, rng=random.Random(1))
    assert use.unlocked == ["foraging"] and use.xp["foraging"] > 0


def test_item_gated_unlock():
    ch = Character()
    assert not can_attempt(ch, A["pick_lock"])
    ch.give_item("lockpicks")
    assert not ch.has("lockpicking")  # owning the tool is not enough
    _, use = perform(ch, A["pick_lock"], 10, rng=random.Random(1))
    assert "lockpicking" in use.unlocked


def test_event_catalyst_unlock():
    ch = Character()
    unlocked = ch.grant_flag("catalyst:fire")
    assert unlocked[0] == "fire_magic" and ch.level("fire_magic") == 1
    assert "fireball" in unlocked  # its first spell comes with it


def test_compound_hidden_condition():
    """Dodging 30 attacks below 25% HP unlocks Desperate Evasion."""
    ch = Character()
    for _ in range(50):
        ch.record(["evasion"], 10, 50, True)  # healthy dodges don't count
    for _ in range(29):
        ch.record(["evasion"], 10, 50, True, states=["hp_below_25"])
    assert not ch.has("desperate_evasion")
    use = ch.record(["evasion"], 10, 50, True, states=["hp_below_25"])
    assert "desperate_evasion" in use.unlocked


def test_every_data_condition_is_understood():
    ch = Character()
    for d in ch.book:
        for cond in d.unlock:
            ch.condition_met(cond)  # raises on an unknown condition


# --- XP routing -----------------------------------------------------------------
def test_tags_train_every_listening_skill():
    ch = make(swords=5, one_handed=5)
    use = ch.record(["melee", "blade", "swords", "one_handed"], 10, 50, True)
    assert set(use.xp) == {"swords", "one_handed"}


def test_failure_gives_half_xp():
    a, b = make(swords=5), make(swords=5)
    win = a.record(["swords"], 10, 50, True).xp["swords"]
    lose = b.record(["swords"], 10, 50, False).xp["swords"]
    assert lose == win / 2


def test_level_ups_and_cap():
    ch = make(swords=1)
    use = ch.gain_xp("swords", ch.prog.total_xp(20))
    assert ch.level("swords") == 20 and use.level_ups == [("swords", 1, 20)]
    ch.gain_xp("swords", 1e9)
    assert ch.level("swords") == 100 and ch.skills["swords"].xp == 0


def test_rarity_slows_a_real_skill():
    ch = make(swords=10, fire_magic=10)  # fire magic is Honed (x1.1)
    assert ch.xp_needed("fire_magic") == pytest.approx(1.1 * ch.xp_needed("swords"))


# --- attributes -------------------------------------------------------------------
def test_cross_skill_splits_half_to_each():
    attrs = make(swords=60).attributes()
    assert attrs["STR"] == 30 and attrs["DEX"] == 30


def test_specialist_charisma():
    assert make(bargaining=100).attributes()["CHA"] == 100


def test_subskills_styles_and_system_skills_feed_nothing():
    ch = make(healing_potion=100, one_handed=100, lone_wolf=100)
    assert ch.total_attributes() == 0


# --- sub-skills -------------------------------------------------------------------
def test_alchemy_worked_example_through_a_character():
    ch = fixed_attributes(make(alchemy=45, healing_potion=100), INT=120)
    ch.give_item("alchemy_kit")
    f = forecast(ch, A["brew_healing_potion"], 40)
    a = f.assessment
    assert a.power == pytest.approx(66.9, abs=0.05)
    assert a.effective_difficulty == pytest.approx(20)
    assert a.true_chance == pytest.approx(99.8, abs=0.05)
    assert a.quality == Quality.MASTERWORK
    assert a.crit_success_rate == pytest.approx(7.25)


def test_subskill_trains_itself_and_parent_and_lives_on_detail_page():
    ch = make(alchemy=10, healing_potion=1)
    use = ch.record(["healing_potion"], 10, 50, True)  # parent trained even untagged
    assert set(use.xp) == {"alchemy", "healing_potion"}
    assert [s.id for s in ch.subskills_of("alchemy")] == ["healing_potion"]
    assert "healing_potion" not in [s.id for s in ch.main_list()]


def test_subskill_levels_ten_times_faster():
    ch = make(alchemy=10, healing_potion=10)
    assert ch.xp_needed("healing_potion") == pytest.approx(ch.xp_needed("alchemy") / 10)


# --- child skills -----------------------------------------------------------------
def test_child_starts_at_quarter_of_lower_parent():
    ch = make(swords=60, fire_magic=55)
    use = ch.record(["swords"], 1, 100, True, automatic=True)
    assert "flame_blade" in use.unlocked
    assert ch.level("flame_blade") == 13


@pytest.mark.parametrize("levels, attrs, flame, sword", [
    ((1, 60, 55), dict(STR=170, DEX=170, INT=120), 71, 86),   # just fused
    ((100, 100, 100), dict(STR=550, DEX=550, INT=550), 177, 147),  # mastered
])
def test_child_power_table(levels, attrs, flame, sword):
    fb, sw, fire = levels
    ch = fixed_attributes(make(flame_blade=fb, swords=sw, fire_magic=fire), **attrs)
    assert ch.power("flame_blade") == pytest.approx(flame, abs=1)
    assert ch.power("swords") == pytest.approx(sword, abs=1)


def test_child_weights_are_capped():
    book = SkillBook.load()  # private copy; the shared data stays untouched
    book.defs["flame_blade"] = replace(book["flame_blade"], self_weight=1.0)  # 1.8 total
    ch = Character(book=book)
    for skill in ("flame_blade", "swords", "fire_magic"):
        ch.skills[skill] = SkillState(skill, level=100)
    fixed_attributes(ch)
    assert ch.power("flame_blade") == pytest.approx(130)  # capped at 1.3 x 100


def test_child_gives_parents_thirty_percent():
    ch = make(swords=60, fire_magic=55, flame_blade=13)
    use = ch.record(["flame_blade"], 50, 50, True)
    assert use.xp["swords"] == pytest.approx(0.3 * use.xp["flame_blade"])
    assert use.xp["fire_magic"] == pytest.approx(0.3 * use.xp["flame_blade"])


def test_child_contributes_half_to_each_attribute():
    attrs = make(flame_blade=40).attributes()
    assert attrs["STR"] == 20 and attrs["INT"] == 20


# --- styles -----------------------------------------------------------------------
def test_styles_level_on_core_curve_and_add_no_power():
    ch = make(one_handed=10, swords=10)
    assert ch.xp_needed("one_handed") == ch.xp_needed("swords")
    with pytest.raises(ValueError):
        ch.power("one_handed")


# --- evolution ----------------------------------------------------------------------
def test_evolution_offered_at_milestone_and_player_picks():
    ch = make(swords=9)
    use = ch.gain_xp("swords", ch.xp_needed("swords"))
    assert use.evolutions == [("swords", 10, ("swordsmanship", "brutal_edge"))]
    ch.evolve("swords", 10, "brutal_edge")
    d = ch.definition("swords")
    assert d.name == "Brutal Edge" and ch.level("swords") == 10
    assert ch.attributes()["STR"] == 8 and ch.pending_evolutions() == []
    assert "swords" in d.listens_for  # keeps its base abilities


def test_evolution_can_be_declined_or_rejected():
    ch = make(swords=10)
    with pytest.raises(ValueError):
        ch.evolve("swords", 10, "flame_blade")
    ch.evolve("swords", 10, None)
    assert ch.definition("swords").name == "Swords" and ch.pending_evolutions() == []


# --- hidden information -------------------------------------------------------------
def test_unfamiliar_task_shows_question_marks():
    ch = Character()
    ch.give_item("lockpicks")
    assert "SUCCESS ??%" in forecast(ch, A["pick_lock"], 10).render()
    perform(ch, A["pick_lock"], 10, rng=random.Random(1))
    assert "??%" not in forecast(ch, A["pick_lock"], 10).render()


# --- reveal thresholds by target rarity ---------------------------------------------
@pytest.mark.parametrize("tier, level_needed", [
    ("common", 1), ("rare", 10), ("epic", 25), ("unique", 40), ("legendary", 60), ("mythic", 80),
])
def test_reveal_level_follows_target_tier(tier, level_needed):
    ch = make(lockpicking=level_needed - 1)
    ch.give_item("lockpicks")
    hidden = forecast(ch, A["pick_lock"], 10, target_tier=tier).render()
    ch.skills["lockpicking"].level = level_needed
    shown = forecast(ch, A["pick_lock"], 10, target_tier=tier).render()
    assert "??%" in hidden and "??%" not in shown


def test_action_can_override_tier_threshold():
    ch = make(insight=7)  # INT/WIS take up to 25% off: level 10 -> 7.5
    assert "??%" in forecast(ch, A["haggle"], 10, target_tier="common").render()
    ch.skills["insight"].level = 10
    assert "??%" not in forecast(ch, A["haggle"], 10, target_tier="mythic").render()
