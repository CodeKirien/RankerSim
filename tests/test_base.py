"""Phase 8 tests: anchoring a completed portal's area, offerings and growth,
regrowth over days, and base expeditions under dungeon rules.

The tests use their own biome data (FIXTURE) so biomes.json can change."""

import json
import random

import pytest

import rankersim.game.base as base_mod
from rankersim.config import default_config
from rankersim.game import base, clock
from rankersim.game.saves import SaveManager, can_save, migrate
from rankersim.game.state import BASE, WORLD, GameState

LEVELS = default_config()["base"]["level_points"]

FIXTURE = {"test_area": {
    "id": "test_area", "portal": "test_portal", "core": "portal_core_e",
    "name": "[Test Area]", "text": "[test area]",
    "encounters": [["goblin"]], "encounter_cap": 2, "encounter_regrow": 1.0,
    "nodes": [{"id": "herbs", "name": "Herbs", "item": "herb", "skill": "foraging",
               "difficulty": 0, "yield": [2, 2], "cap": 2, "regrow": 0.5}],
    "offerings": {"goblin_fang": 5},
    "level_rewards": {"2": [{"item": "ogre_hide", "chance": 1.0}]},
}}


@pytest.fixture(autouse=True)
def fixture_biomes(monkeypatch):
    monkeypatch.setattr(base_mod, "biome_defs", lambda: FIXTURE)


@pytest.fixture
def state():
    s = GameState.new()
    s.progress("test_portal").completed = True
    s.inventory["portal_core_e"] = 1
    return s


def anchored(state):
    base.anchor(state, "test_area")
    return state.base["test_area"]


def win(ex):
    battle, _ = ex.fight()
    for e in battle.enemies:
        battle._damage(e, 10**9)
    return ex.finish_fight()


# --- anchoring -----------------------------------------------------------------------------------------
def test_anchoring_spends_the_core_and_starts_full(state):
    assert base.anchorable(state) == ["test_area"]
    b = anchored(state)
    assert state.inventory["portal_core_e"] == 0
    assert b.encounters == 2 and b.nodes == {"herbs": 2.0} and base.level(b) == 1
    assert state.slot == 0  # no time
    with pytest.raises(ValueError, match="already"):
        base.anchor(state, "test_area")


def test_only_completed_portals_with_their_core(state):
    state.progress("test_portal").completed = False
    with pytest.raises(ValueError, match="completed"):
        base.anchor(state, "test_area")
    state.progress("test_portal").completed = True
    state.inventory["portal_core_e"] = 0
    assert base.anchorable(state) == []
    with pytest.raises(ValueError, match="need"):
        base.anchor(state, "test_area")


# --- growth and levels ----------------------------------------------------------------------------------
def test_offerings_grow_the_biome(state):
    b = anchored(state)
    state.inventory["goblin_fang"] = 4
    log = base.offer(state, "test_area", "goblin_fang", 4)
    assert b.growth == 20 and base.level(b) == 2 and any("level 2" in x for x in log)
    with pytest.raises(ValueError, match="doesn't take"):
        state.inventory["herb"] = 1
        base.offer(state, "test_area", "herb")
    with pytest.raises(ValueError, match="that many"):
        base.offer(state, "test_area", "goblin_fang")


def test_levels_raise_caps_and_regrowth(state):
    b = anchored(state)
    node = FIXTURE["test_area"]["nodes"][0]
    assert base.encounter_cap("test_area", b) == 2 and base.node_cap(node, b) == 2
    b.growth = LEVELS[2]  # level 3
    assert base.encounter_cap("test_area", b) == 4 and base.node_cap(node, b) == 4
    b.encounters, b.nodes["herbs"] = 0, 0
    base.regrow(state)
    assert b.encounters == pytest.approx(1.5) and b.nodes["herbs"] == pytest.approx(0.75)


# --- regrowth -------------------------------------------------------------------------------------------
def test_regrowth_over_days_up_to_the_cap(state):
    b = anchored(state)
    b.encounters, b.nodes["herbs"] = 0, 0
    clock.sleep(state)  # sleeping regrows the base
    assert b.encounters == 1 and b.nodes["herbs"] == 0.5
    clock.pass_days(state, 10)
    assert b.encounters == 2 and b.nodes["herbs"] == 2


# --- base expeditions -------------------------------------------------------------------------------------
def test_entering_uses_the_days_entry(state):
    anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    assert state.location == {"where": BASE, "biome": "test_area"}
    assert state.portal_today and state.slot == 1
    ex.leave()
    with pytest.raises(ValueError, match="today's portal entry"):
        base.BaseExpedition.enter(state, "test_area")


def test_fights_deplete_loot_and_grow(state):
    b = anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    money = state.money
    outcome, loot, _ = win(ex)
    assert outcome == "victory" and b.encounters == 1 and b.growth == 3
    assert state.money == money + loot.money
    win(ex)
    with pytest.raises(ValueError, match="no enemies"):
        ex.fight()


def test_level_rewards_drop_after_wins(state):
    b = anchored(state)
    b.growth = LEVELS[1]
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    _, loot, _ = win(ex)
    assert loot.items["ogre_hide"] == 1 and state.inventory["ogre_hide"] >= 1


def test_dungeon_rules_inside(state):
    anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    battle, _ = ex.fight()
    hurt = battle.party[0]
    hurt.hp -= 100
    assert not ex.at_hub and not can_save(state, safe_room=ex.at_hub)
    with pytest.raises(ValueError, match="finish"):
        ex.leave()
    for e in battle.enemies:
        battle._damage(e, 10**9)
    ex.finish_fight()
    assert state.party[0].hp == pytest.approx(hurt.hp)  # no regeneration
    assert ex.at_hub and can_save(state, safe_room=True)
    with pytest.raises(ValueError):
        clock.sleep(state)


def test_a_wipe_in_the_base_is_game_over(state):
    anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    battle, _ = ex.fight()
    for c in battle.party:
        battle._damage(c, 10**9)
    assert ex.finish_fight()[0] == "defeat" and "game_over" in state.flags


def test_gathering_uses_nodes_and_trains(state):
    b = anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    r = ex.gather("herbs")
    assert r.found in (0, 2, 3) and b.nodes["herbs"] == 1 and b.growth == 1
    assert state.protagonist.tag_counts[("foraging", None)] == 1
    ex.gather("herbs")
    assert ex.gatherable() == []
    with pytest.raises(ValueError, match="nothing left"):
        ex.gather("herbs")


def test_poison_ticks_with_each_activity(state):
    anchored(state)
    ex = base.BaseExpedition.enter(state, "test_area", random.Random(1))
    state.protagonist.conditions["poison"] = 10
    ex.gather("herbs")
    assert state.protagonist.conditions["poison"] == 7


# --- saves ------------------------------------------------------------------------------------------------
def test_base_round_trip_and_hub_save(state, tmp_path):
    b = anchored(state)
    b.growth = 33
    base.BaseExpedition.enter(state, "test_area")
    saves = SaveManager(tmp_path)
    saves.save(1, state, safe_room=True)
    back = saves.load(1)
    assert back.base["test_area"].growth == 33 and back.location["where"] == BASE
    assert GameState.from_dict(json.loads(json.dumps(state.to_dict()))).to_dict() \
        == state.to_dict()


def test_version_3_saves_gain_an_empty_base(state):
    d = state.to_dict()
    del d["base"]
    assert GameState.from_dict(migrate(3, d)).base == {}


# --- the playable game --------------------------------------------------------------------------------------
def test_pocket_dimension_menus(tmp_path, state):
    from rankersim.game.cli import Game
    game_state = state
    out = []
    # Pocket dimension -> Anchor -> Enter -> (in base) Gather herbs -> protagonist
    # -> Leave the base -> Quit
    answers = iter(["9", "1", "1", "2", "1", "6", "13"])
    g = Game(SaveManager(tmp_path), auto=True, seed=1, read=lambda _: next(answers),
             write=out.append)
    g.state = game_state
    g.play()
    text = "\n".join(out)
    assert "is anchored in the base" in text and "[test area]" in text
    assert "You leave the pocket dimension." in text
    assert game_state.location == {"where": WORLD}
