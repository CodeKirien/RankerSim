"""Phase 5 tests: portal expeditions, loot, saves, checkpoints, and game over."""

import json
import random

import pytest

from rankersim.character import character_from_dict, character_to_dict
from rankersim.combat.battle import party_pools
from rankersim.game.cli import Game
from rankersim.game.clock import sleep
from rankersim.game.expedition import (Expedition, open_portal, portals, roll_loot,
                                       use_item)
from rankersim.game.saves import SAVE_VERSION, SaveManager, can_save, migrate
from rankersim.game.state import GATE, PORTAL, WORLD, GameState

PORTAL_ID = "e_rank_portal"


@pytest.fixture
def saves(tmp_path):
    return SaveManager(tmp_path)


@pytest.fixture
def state(saves):
    s = GameState.new()
    open_portal(s, PORTAL_ID, saves)
    return s


def enter(state, floor=0, seed=1):
    if state.portal_today:  # one entry a day: come back tomorrow
        sleep(state)
    Expedition.go_to_gate(state, PORTAL_ID)
    return Expedition.enter(state, floor, random.Random(seed))


def win(ex, result):
    b = result.battle
    for e in b.enemies:
        b._damage(e, 10**9)
    return ex.finish_battle(b)


def walk_to(ex, room_type):
    """Advance (winning every fight) until entering a room of `room_type`."""
    while True:
        r = ex.advance()
        if r.battle is not None and r.room.type != room_type:
            win(ex, r)
        if r.room.type == room_type:
            return r


# --- saving characters and state -------------------------------------------------------
def test_character_round_trip_keeps_everything():
    s = GameState.new()
    ch = s.party[0]
    ch.tag_counts[("evasion", "hp_below_25")] = 7
    ch.skills["swords"].level = 10
    ch.evolve("swords", 10, "brutal_edge")
    ch.flags.add("catalyst:fire")
    ch.conditions["poison"] = 0
    ch.hp, ch.down, ch.deaths = 123.0, False, 2
    back = character_from_dict(json.loads(json.dumps(character_to_dict(ch))))
    assert character_to_dict(back) == character_to_dict(ch)
    assert back.definition("swords").name == "Brutal Edge"
    assert back.attributes() == ch.attributes() and back.protagonist


def test_game_state_round_trip():
    s = GameState.new()
    s.money, s.bestiary = 55, {("goblin", 0)}
    s.progress(PORTAL_ID).checkpoint = 2
    back = GameState.from_dict(json.loads(json.dumps(s.to_dict())))
    assert back.to_dict() == s.to_dict()


# --- save slots, checkpoints, versions ----------------------------------------------------
def test_ten_manual_slots(saves, state):
    assert len(saves.list_slots()) == 10
    with pytest.raises(ValueError):
        saves.save(11, state)
    saves.save(3, state, label="test")
    assert saves.load(3).to_dict() == state.to_dict()
    meta = dict(saves.list_slots())[3]
    assert meta["label"] == "test" and meta["version"] == SAVE_VERSION
    assert not list(saves.dir.glob("*.tmp"))  # written atomically


def test_arc_checkpoint_saved_when_portal_opens_and_kept_separately(saves, state):
    assert [arc for arc, _ in saves.list_checkpoints()] == ["arc_1"]
    for n in range(1, 11):
        saves.save(n, state)  # filling every manual slot never touches it
    assert saves.load_checkpoint("arc_1").opened == [PORTAL_ID]
    open_portal(state, PORTAL_ID, saves)  # already open: no second checkpoint
    assert len(saves.list_checkpoints()) == 1


def test_v4_saves_rename_libra_to_scan(state):
    old = state.to_dict()
    me = old["party"][0]
    me["skills"]["libra"] = me["skills"].pop("scan")
    me["tag_counts"].append(["libra", None, 4])
    del old["scan_depth"]
    new = GameState.from_dict(migrate(4, old))
    assert new.protagonist.has("scan") and not new.protagonist.has("libra")
    assert new.protagonist.tag_counts[("scan", None)] == 4 and new.scan_depth == {}


def test_old_saves_migrate_and_newer_ones_are_refused(saves, state):
    old = state.to_dict()
    old["gold"] = old.pop("money")
    del old["bestiary"]
    path = saves.dir / "slot_01.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 0, "state": {**old, "gold": 77}}))
    loaded = saves.load(1)
    assert loaded.money == 77 and loaded.bestiary == set()
    with pytest.raises(ValueError, match="newer"):
        migrate(SAVE_VERSION + 1, {})


def test_where_you_can_save(state):
    assert can_save(state)  # main world
    state.in_cutscene = True
    assert not can_save(state)  # not during a story scene or mission
    state.in_cutscene = False
    Expedition.go_to_gate(state, PORTAL_ID)
    assert state.location["where"] == GATE and can_save(state)  # right before going in
    ex = Expedition.enter(state, 0, random.Random(1))
    assert not can_save(state, safe_room=ex.in_safe_room)
    walk_to(ex, "safe")
    assert ex.in_safe_room and can_save(state, safe_room=True)


def test_saving_outside_safe_rooms_is_refused(saves, state):
    ex = enter(state)
    with pytest.raises(PermissionError):
        saves.save(1, state, safe_room=ex.in_safe_room)


def test_safe_room_save_resumes_in_that_room(saves, state):
    ex = enter(state)
    walk_to(ex, "safe")
    where = dict(state.location)
    saves.save(1, state, safe_room=True)
    loaded = saves.load(1)
    assert loaded.location == where
    resumed = Expedition(loaded, random.Random(2))
    assert resumed.in_safe_room
    assert resumed.next_room()[0] == 1  # the next room is on floor 2


# --- moving through a portal -----------------------------------------------------------
def test_gate_and_entry_rules(state):
    with pytest.raises(ValueError):
        Expedition.enter(state)  # must go to the gate first
    s2 = GameState.new()
    with pytest.raises(ValueError):
        Expedition.go_to_gate(s2, PORTAL_ID)  # not open yet
    Expedition.go_to_gate(state, PORTAL_ID)
    with pytest.raises(ValueError):
        Expedition.enter(state, 1)  # floor 2's checkpoint is not unlocked


def test_rooms_in_order_fights_treasure_safe(state):
    ex = enter(state)
    r = ex.advance()
    assert r.room.type == "fight" and r.battle is not None
    with pytest.raises(ValueError):
        ex.advance()  # finish the fight first
    outcome, _ = win(ex, r)
    assert outcome == "victory" and ex.room_index == 0
    before = state.money
    r = ex.advance()
    assert r.room.type == "treasure" and r.loot.money > 0 and state.money > before


def test_reaching_a_floor_unlocks_its_checkpoint(state):
    ex = enter(state)
    r = None
    while r is None or r.floor_reached is None:
        r = ex.advance()
        if r.battle is not None:
            win(ex, r)
    assert r.floor_reached == 1 and state.progress(PORTAL_ID).checkpoint == 1
    walk_to(ex, "safe")
    ex.leave()
    ex = enter(state, floor=1)  # cleared floors are never replayed
    assert ex.floor == 1 and ex.next_room()[:2] == (1, 0)


def test_no_regeneration_inside(state):
    ex = enter(state)
    r = ex.advance()
    b = r.battle
    hurt = b.party[0]
    hurt.hp -= 200
    hurt.mana -= 5
    hurt.stamina = 0
    win(ex, r)
    r = walk_to(ex, "fight")
    c = r.battle.party[0]
    assert c.hp == pytest.approx(hurt.hp) and c.mana == pytest.approx(hurt.mana)
    assert c.stamina == c.max_stamina  # Stamina refills after every fight


def test_fled_fight_leaves_room_uncleared(state):
    ex = enter(state)
    r = ex.advance()
    r.battle.outcome = "fled"
    outcome, loot = ex.finish_battle(r.battle)
    assert outcome == "fled" and ex.room_index == -1 and loot.money == 0
    assert ex.advance().room.type == "fight"  # the same room again


def test_defeat_is_game_over(state):
    ex = enter(state)
    r = ex.advance()
    for c in r.battle.party:
        r.battle._damage(c, 10**9)
    assert ex.finish_battle(r.battle)[0] == "defeat"
    assert "game_over" in state.flags


def test_boss_gives_core_and_closes_portal(state):
    ex = enter(state)
    r = walk_to(ex, "boss")
    outcome, loot = win(ex, r)
    assert outcome == "completed"
    assert state.inventory["portal_core_e"] == 1
    assert state.progress(PORTAL_ID).completed and state.location == {"where": WORLD}
    with pytest.raises(ValueError, match="closed"):
        Expedition.go_to_gate(state, PORTAL_ID)


def test_cannot_leave_mid_fight(state):
    ex = enter(state)
    ex.advance()
    with pytest.raises(ValueError):
        ex.leave()


def test_leave_only_from_safe_rooms_or_the_floor_start(state):
    ex = enter(state)
    assert ex.at_floor_start and ex.can_leave
    win(ex, ex.advance())  # now in a cleared fight room
    assert not ex.can_leave
    with pytest.raises(ValueError, match="safe room"):
        ex.leave()
    walk_to(ex, "safe")
    ex.leave()
    assert state.location == {"where": WORLD}
    ex = enter(state)  # leaving from where you arrived is fine too
    ex.leave()
    assert state.location == {"where": WORLD}


# --- loot ---------------------------------------------------------------------------------
def test_loot_tables_and_fled_enemies_drop_nothing(state):
    loot = roll_loot("ogre", random.Random(1))
    assert 300 <= loot.money <= 400 and 1 <= loot.items["ogre_hide"] <= 2
    assert roll_loot("no_such_table", random.Random(1)).money == 0
    ex = enter(state)
    r = ex.advance()
    for e in r.battle.enemies:
        e.fled = True
    r.battle._check_outcome()
    outcome, loot = ex.finish_battle(r.battle)
    assert outcome == "victory" and loot.money == 0 and not loot.items


# --- items and rest outside combat ---------------------------------------------------------
def test_items_heal_revive_and_cure_outside_combat(state):
    ch = state.party[0]
    max_hp, _ = party_pools(ch, len(state.party))
    ch.hp = max_hp - 100
    use_item(state, "minor_potion", 0)
    assert ch.hp == pytest.approx(max_hp)  # capped at max
    ch.down, ch.hp = True, 0
    with pytest.raises(ValueError):
        use_item(state, "minor_potion", 0)  # revive first
    use_item(state, "revive_tonic", 0)
    assert not ch.down and ch.hp == pytest.approx(0.25 * max_hp)
    ch.conditions["poison"] = 0
    use_item(state, "antidote", 0)
    assert "poison" not in ch.conditions
    with pytest.raises(ValueError):
        use_item(state, "antidote", 0)  # none left


def test_sleep_restores_but_not_inside_portals(state):
    state.party[0].hp, state.party[1].down = 1, True
    state.party[2].conditions["poison"] = 5
    sleep(state)
    assert state.party[0].hp is None and not state.party[1].down
    assert not state.party[2].conditions  # sleep cures poison
    enter(state)
    with pytest.raises(ValueError):
        sleep(state)


# --- the playable game -------------------------------------------------------------------------
def run_script(saves, answers, seed=3):
    it = iter(answers)
    out = []
    game = Game(saves, auto=True, seed=seed, read=lambda _: next(it), write=out.append)
    try:
        game.run()
    except StopIteration:
        pass
    return game, out


def test_new_game_save_and_load_from_the_title(saves):
    # New game -> gate -> save in slot 1 -> city -> title -> load slot 1 (at the gate)
    # -> city -> title -> quit
    game, out = run_script(saves, ["1", "1", "4", "1", "5", "14", "2", "1", "5", "14", "3"])
    assert any("A portal has opened" in line for line in out)
    assert "Loaded." in out
    assert dict(saves.list_slots())[1] is not None
    assert "Goodbye." in out


def test_full_run_ends_in_completion_or_game_over_prompt(saves):
    game, out = run_script(saves, ["1", "1", "1"] + ["1"] * 300)
    text = "\n".join(out)
    assert "You take the core" in text or "GAME OVER" in text


def test_game_over_loads_the_arc_checkpoint(saves):
    state = GameState.new()
    open_portal(state, PORTAL_ID, saves)
    state.flags.add("game_over")
    game = Game(saves, auto=True, seed=1, read=lambda _: "1", write=lambda _: None)
    game.state = state
    assert game.game_over()  # "Load" -> the checkpoint is option 1
    assert "game_over" not in game.state.flags and game.state.opened == [PORTAL_ID]
