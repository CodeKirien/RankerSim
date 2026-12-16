"""Phase 7 tests: companions, bond ranks and ceilings, rank rewards, party
changes, tactics, companion growth by use, and Lone Wolf from fighting alone.

The tests use their own companion data (FIXTURE), so the real
companions.json can be rewritten freely."""

import copy
import json
import random

import pytest

import rankersim.combat.data as combat_data
import rankersim.game.bonds as bonds_mod
import rankersim.game.state as state_mod
from rankersim.combat.battle import Action, Battle
from rankersim.combat.cli import run_battle
from rankersim.combat.tactics import choose
from rankersim.config import default_config
from rankersim.game import bonds, clock
from rankersim.game.saves import migrate
from rankersim.game.state import GATE, GameState

POINTS = default_config()["bonds"]["rank_points"]

FIXTURE = [
    {"id": "alpha", "name": "[Alpha]", "role": "tank",
     "build": {"skills": {"hammers": 10, "toughness": 10, "evasion": 5}, "weapon": "maul"},
     "starts_recruited": True, "starts_in_party": True, "ceiling": 10, "traits": {},
     "rank_text": {"2": "[rank 2 scene]"},
     "rank_rewards": {"2": [{"flag": "catalyst:fire", "to": "protagonist", "text": "[catalyst]"}],
                      "3": [{"item": "buckler"}],
                      "4": [{"skill": "first_aid", "to": "companion"}]},
     "hangouts": [
         {"id": "talk", "text": "[talk]", "points": 10},
         {"id": "train", "text": "[train]", "points": 1, "trains": [["hammers", 20]]},
         {"id": "night", "text": "[night]", "points": 5, "slots": ["Night"]},
         {"id": "late", "text": "[rank 3+]", "points": 5, "min_rank": 3},
         {"id": "hurt", "text": "[hurt]", "points": -12, "offense": True, "ceiling_drop": 3},
     ]},
    {"id": "beta", "name": "[Beta]", "role": "healer",
     "build": {"skills": {"healing_magic": 14, "mend": 8, "raise": 3, "evasion": 5},
               "weapon": "oak_wand"},
     "starts_recruited": True, "starts_in_party": False, "ceiling": 10,
     "hangouts": [{"id": "talk", "text": "[talk]", "points": 4}]},
    {"id": "gamma", "name": "[Gamma]", "role": "striker",
     "build": {"skills": {"swords": 10}, "weapon": "iron_sword"},
     "starts_recruited": False, "hangouts": []},
]


@pytest.fixture(autouse=True)
def fixture_companions(monkeypatch):
    for mod in (combat_data, bonds_mod, state_mod):
        monkeypatch.setattr(mod, "companion_defs", lambda: FIXTURE)


@pytest.fixture
def state():
    return GameState.new()


# --- roster ------------------------------------------------------------------------------------------
def test_new_game_roster_from_data(state):
    assert [c.name for c in state.party] == ["[Protagonist]", "[Alpha]"]
    assert [c.name for c in state.bench] == ["[Beta]"]
    assert set(state.bonds) == {"alpha", "beta"}  # gamma isn't met yet
    assert bonds.rank(state.bonds["alpha"]) == 1  # rank 1 = met


def test_recruit_join_and_leave(state):
    ch = bonds.recruit(state, "gamma")
    assert ch in state.bench and state.bonds["gamma"].points == 0
    with pytest.raises(ValueError):
        bonds.recruit(state, "gamma")
    bonds.join(state, "gamma")
    bonds.join(state, "beta")
    assert len(state.party) == 4
    bonds.leave(state, "alpha")
    assert state.companion("alpha") in state.bench
    with pytest.raises(ValueError, match="already"):
        bonds.join(state, "gamma")
    small = copy.deepcopy(default_config())
    small["party"]["max_size"] = 3
    with pytest.raises(ValueError, match="full"):
        bonds.join(state, "alpha", config=small)


def test_party_changes_only_in_town(state):
    state.location = {"where": GATE, "portal": "e_rank_portal"}
    with pytest.raises(ValueError, match="town"):
        bonds.join(state, "beta")


def test_sleep_restores_the_bench_too(state):
    beta = state.companion("beta")
    beta.hp, beta.down = 1.0, True
    clock.sleep(state)
    assert beta.hp is None and not beta.down


# --- ranks, points, ceilings ----------------------------------------------------------------------------
def test_ranks_from_points():
    assert bonds.rank_from_points(0) == 1
    assert bonds.rank_from_points(POINTS[1] - 1) == 1
    assert bonds.rank_from_points(POINTS[1]) == 2
    assert bonds.rank_from_points(10**6) == 10


def test_time_together_uses_a_slot_and_earns_points(state):
    r = bonds.spend_time(state, "alpha", "talk")
    assert state.slot == 1 and state.bonds["alpha"].points == 10
    assert (r.old_rank, r.new_rank) == (1, 2)
    assert "[talk]" in r.log and "[rank 2 scene]" in r.log
    assert "Bond with [Alpha]: +10 (10 pts)." in r.log


def test_time_together_trains_the_companion(state):
    alpha = state.companion("alpha")
    before = alpha.skills["hammers"].xp + alpha.skills["hammers"].level * 10**6
    bonds.spend_time(state, "alpha", "train", rng=random.Random(1))
    assert alpha.skills["hammers"].xp + alpha.skills["hammers"].level * 10**6 > before


def test_hangouts_by_slot_and_rank(state):
    ids = lambda: {h["id"] for h in bonds.hangouts(state, "alpha")}
    assert "night" not in ids() and "late" not in ids()
    state.slot = 3
    assert "night" in ids()
    state.slot = 0
    bonds.add_points(state, "alpha", POINTS[2])
    assert "late" in ids()
    with pytest.raises(ValueError, match="isn't something"):
        state.bonds["alpha"].points = 0
        bonds.spend_time(state, "alpha", "late")


def test_rank_rewards_are_given_once(state):
    me = state.protagonist
    r = bonds.add_points(state, "alpha", POINTS[3])  # straight to rank 4
    assert r.new_rank == 4
    assert "fire_magic" in me.skills  # the catalyst unlocked a skill
    assert state.inventory["buckler"] == 1
    assert state.companion("alpha").has("first_aid")
    bonds.add_points(state, "alpha", -POINTS[3])  # fall back to rank 1 ...
    bonds.add_points(state, "alpha", POINTS[3])  # ... and climb again
    assert state.inventory["buckler"] == 1  # no second reward


def test_offenses_lower_the_ceiling_for_good(state):
    bonds.add_points(state, "alpha", POINTS[6])  # rank 7
    r = bonds.spend_time(state, "alpha", "hurt")
    b = state.bonds["alpha"]
    assert b.ceiling == 7 and b.offenses == ["hurt"]
    assert r.new_rank <= 7
    bonds.add_points(state, "alpha", 10**6)  # repair only reaches the ceiling
    assert bonds.rank(b) == 7 and b.points == POINTS[7] - 1
    assert "ceiling" in bonds.describe(state, "alpha")


def test_ceiling_has_a_floor_and_story_can_set_it(state):
    for i in range(20):
        bonds.offend(state, "beta", f"o{i}")
    assert state.bonds["beta"].ceiling == 1
    bonds.set_ceiling(state, "beta", 6)
    assert state.bonds["beta"].ceiling == 6
    bonds.set_terms(state, "beta", "open")
    assert state.bonds["beta"].terms == "open"


def test_points_never_go_below_zero(state):
    bonds.add_points(state, "alpha", -50)
    assert state.bonds["alpha"].points == 0


# --- tactics ---------------------------------------------------------------------------------------------
def battle_with(state, foes=("goblin", "goblin"), seed=1):
    return Battle(state.party, list(foes), state.inventory, rng=random.Random(seed))


def test_tactic_settings(state):
    bonds.set_tactic(state, "alpha", "assault")
    assert state.companion("alpha").tactic == "assault"
    with pytest.raises(ValueError):
        bonds.set_tactic(state, "alpha", "berserk")


def test_assault_attacks_and_conserve_spends_nothing(state):
    b = battle_with(state)
    alpha = next(c for c in b.party if c.ch.companion_id == "alpha")
    a = choose(b, alpha, "assault")
    assert a.target.side == "enemy"
    c = choose(b, alpha, "conserve")
    p = b.profile(alpha, c)
    assert p.cost_stamina == 0 and p.cost_mana == 0


def test_support_heals_and_revives(state):
    bonds.join(state, "beta")
    b = battle_with(state)
    beta = next(c for c in b.party if c.ch.companion_id == "beta")
    hurt = b.party[0]
    hurt.hp = hurt.max_hp * 0.2
    act = choose(b, beta, "support")
    assert act.move == "mend" and act.target is hurt
    hurt.down, hurt.hp = True, 0
    assert choose(b, beta, "support").move == "raise"


def test_companions_with_tactics_act_on_their_own(state):
    bonds.set_tactic(state, "alpha", "assault")
    b = battle_with(state, seed=3)
    out = []
    answers = iter(["1", "y"] * 200)  # only the protagonist asks
    run_battle(b, auto=False, rng=random.Random(1), read=lambda _: next(answers),
               write=out.append)
    assert any("[Alpha] (Assault):" in line for line in out)
    assert not any("[Alpha]'s turn." in line for line in out)


# --- growth by use and Lone Wolf -----------------------------------------------------------------------------
def test_companions_grow_by_use_in_battle(state):
    alpha = state.companion("alpha")
    before = sum(t for (tag, s), t in alpha.tag_counts.items())
    bonds.set_tactic(state, "alpha", "assault")
    b = battle_with(state)
    answers = iter(["1", "y"] * 200)
    run_battle(b, rng=random.Random(1), read=lambda _: next(answers), write=lambda _: None)
    assert sum(t for (tag, s), t in alpha.tag_counts.items()) > before


def test_fighting_alone_unlocks_and_trains_lone_wolf(state):
    me = state.protagonist
    for _ in range(25):
        b = Battle([me], ["goblin"], rng=random.Random(2))
        b.current = b.party[0]
        b.act(Action("attack", b.enemies[0]))
        if me.has("lone_wolf"):
            break
    assert me.has("lone_wolf")
    assert me.tag_counts[("solo_combat", None)] >= 20


def test_fighting_in_a_party_does_not_train_lone_wolf(state):
    me = state.protagonist
    b = Battle(state.party, ["goblin"], rng=random.Random(2))
    b.current = b.party[0]
    b.act(Action("attack", b.enemies[0]))
    assert me.tag_counts[("solo_combat", None)] == 0


# --- saves -------------------------------------------------------------------------------------------------
def test_bonds_bench_and_tactics_round_trip(state):
    bonds.add_points(state, "alpha", 30)
    bonds.offend(state, "beta", "x")
    bonds.set_tactic(state, "alpha", "support")
    back = GameState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert back.to_dict() == state.to_dict()
    assert back.companion("alpha").tactic == "support"
    assert back.companion("beta") in back.bench


def test_version_2_saves_gain_companions(state):
    d = state.to_dict()
    for k in ("bench", "bonds"):
        del d[k]
    for c in d["party"]:
        c.pop("companion_id", None)
        c.pop("tactic", None)
    back = GameState.from_dict(migrate(2, d))
    assert back.companion("alpha").name == "[Alpha]"
    assert set(back.bonds) == {"alpha"}


# --- the playable game --------------------------------------------------------------------------------------
def test_companion_menus(tmp_path):
    from rankersim.game.cli import Game
    from rankersim.game.saves import SaveManager
    # New game -> Spend time -> Alpha -> Talk -> Companions -> Beta -> Join -> Back -> Quit
    answers = iter(["1", "6", "1", "1", "7", "2", "1", "3", "13", "3"])
    out = []
    Game(SaveManager(tmp_path), auto=True, seed=1, read=lambda _: next(answers),
         write=out.append).run()
    text = "\n".join(out)
    assert "[talk]" in text and "Bond with [Alpha] reached rank 2." in text
    assert "[Beta] joins the party." in text and "Goodbye." in text
