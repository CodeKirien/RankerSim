"""Phase 6 tests: calendar slots, sleep, one portal a day, rent, the shop,
the errands job, an Alchemy crafting session, and rank trials."""

import json
import random
from datetime import date

import pytest

from rankersim.combat.data import items
from rankersim.config import default_config
from rankersim.game import clock, town
from rankersim.game.expedition import Expedition, open_portal
from rankersim.game.saves import SAVE_VERSION, SaveManager, migrate
from rankersim.game.state import GameState
from rankersim.resolution import Quality

CFG = default_config()
RENT = CFG["economy"]["rent"]


@pytest.fixture
def saves(tmp_path):
    return SaveManager(tmp_path)


@pytest.fixture
def state():
    return GameState.new()


def go_to(state, iso):
    """Sleep until the given date."""
    while state.date != iso:
        clock.sleep(state)


def strong(state, total=130):
    state.protagonist.attribute_override = dict.fromkeys(
        ("STR", "DEX", "END", "INT", "WIS", "CHA"), total / 6)


# --- calendar --------------------------------------------------------------------------------------
def test_new_game_starts_on_the_calendar(state):
    assert state.money == CFG["economy"]["starting_money"]
    assert state.date == CFG["calendar"]["start_date"] and state.slot == 0
    assert clock.describe(state) == "Mon 6 Apr 2026, Morning"


def test_four_slots_then_only_sleep(state):
    for name in ("Morning", "Afternoon", "Evening", "Night"):
        assert clock.slot_name(state) == name
        clock.spend_slot(state)
    assert clock.slot_name(state) == clock.LATE and clock.slots_left(state) == 0
    with pytest.raises(ValueError, match="sleep"):
        clock.spend_slot(state)
    clock.sleep(state)
    assert state.date == "2026-04-07" and clock.slot_name(state) == "Morning"


def test_sleep_restores_everyone(state):
    a, b = state.party[0], state.party[1]
    a.hp, a.mana, b.down = 5.0, 1.0, True
    a.conditions["poison"] = 0
    clock.sleep(state)
    assert a.hp is None and a.mana is None and not b.down and not a.conditions


def test_one_portal_a_day_while_the_association_is_open(state, saves):
    open_portal(state, "e_rank_portal", saves)
    Expedition.go_to_gate(state, "e_rank_portal")
    ex = Expedition.enter(state, 0, random.Random(1))
    assert state.portal_today and clock.slot_name(state) == "Afternoon"  # entering uses a slot
    ex.leave()  # from the floor start
    Expedition.go_to_gate(state, "e_rank_portal")
    with pytest.raises(ValueError, match="today's portal entry"):
        Expedition.enter(state, 0)
    clock.sleep(state)
    state.slot = 3  # Night
    with pytest.raises(ValueError, match="Night"):
        Expedition.enter(state, 0)
    state.slot = 0
    Expedition.enter(state, 0)


# --- rent ------------------------------------------------------------------------------------------
def test_rent_is_paid_automatically_on_the_first(state):
    state.money = 2000
    log = clock.pass_days(state, 25)  # Apr 6 -> May 1
    assert state.date == "2026-05-01"
    assert state.money == 2000 - RENT and state.rent.owed == 0
    assert any("paid automatically" in line for line in log)


def test_unpaid_rent_gets_a_notice_then_a_late_fee(state):
    state.money = 100
    log = []
    go_to(state, "2026-04-30")
    log = clock.sleep(state)  # May 1
    assert state.rent.owed == RENT and any("due" in line for line in log)
    go_to(state, "2026-05-05")
    assert state.rent.owed == RENT  # still in the grace period
    log = clock.sleep(state)  # May 6
    fee = round(0.05 * RENT)
    assert state.rent.owed == RENT + fee and any("late" in line for line in log)
    clock.pass_days(state, 3)
    assert state.rent.owed == RENT + fee  # the fee lands once


def test_rent_cannot_be_partly_paid(state):
    state.rent.owed, state.rent.unpaid_months, state.money = 900, 1, 899
    with pytest.raises(ValueError, match="in full"):
        clock.pay(state)
    assert state.money == 899 and state.rent.owed == 900
    state.money = 1000
    assert clock.pay(state) == 900 and state.money == 100 and state.rent.owed == 0
    with pytest.raises(ValueError):
        clock.pay(state)


def test_two_unpaid_months_lead_to_eviction(state):
    state.money = 0
    go_to(state, "2026-06-01")
    assert state.rent.unpaid_months == 2 and state.rent.eviction_on == "2026-07-01"
    go_to(state, "2026-06-30")
    assert state.rent.housed
    log = clock.sleep(state)
    assert not state.rent.housed and any("move out" in line for line in log)
    clock.pass_days(state, 40)
    assert state.rent.owed == 0  # no home, no rent
    with pytest.raises(ValueError):
        clock.rent_home(state)
    state.money = RENT
    clock.rent_home(state)
    assert state.rent.housed and state.money == 0


def test_paying_cancels_an_eviction(state):
    state.money = 0
    go_to(state, "2026-06-01")
    state.money = 10_000
    clock.pay(state)
    assert state.rent.eviction_on is None and state.rent.unpaid_months == 0
    go_to(state, "2026-07-02")
    assert state.rent.housed


# --- shop ------------------------------------------------------------------------------------------
def test_buy_and_sell_take_no_time(state):
    state.money = 1000
    assert town.buy(state, "minor_potion", 2) == 120
    assert state.money == 880 and clock.slot_name(state) == "Morning"
    assert town.sell(state, "minor_potion") == 30 and state.money == 910
    with pytest.raises(ValueError, match="need"):
        town.buy(state, "revive_tonic", 10)
    with pytest.raises(ValueError, match="sell that"):
        town.buy(state, "ogre_hide")


def test_shop_hours_and_unsellable_items(state):
    state.inventory["portal_core_e"] = 1
    with pytest.raises(ValueError, match="won't buy"):
        town.sell(state, "portal_core_e")
    state.slot = 3
    with pytest.raises(ValueError, match="closed"):
        town.buy(state, "herb")


def test_every_shop_item_has_a_price():
    assert all(items()[i].value > 0 for i in town.shop_stock())


# --- job -------------------------------------------------------------------------------------------
def test_a_shift_uses_a_slot_pays_and_trains(state):
    me = state.protagonist
    before = state.money
    result = town.work_shift(state, rng=random.Random(2))
    j = CFG["job"]["errands"]
    assert result.pay == j["base_pay"] + j["pay_per_success"] * result.successes
    assert state.money == before + result.pay and state.slot == 1
    assert "persuasion" in me.skills  # the job unlocks and trains Persuasion
    assert me.tag_counts[("running", None)] >= 1


def test_no_shifts_at_night(state):
    state.slot = 3
    with pytest.raises(ValueError, match="Night"):
        town.work_shift(state)


# --- crafting --------------------------------------------------------------------------------------
def test_crafting_needs_a_kit_and_materials(state):
    with pytest.raises(ValueError, match="Alchemy Kit"):
        town.CraftingSession(state, state.party[0])
    state.inventory["alchemy_kit"] = 1
    state.inventory["herb"] = 1  # a potion needs two
    with pytest.raises(ValueError, match="materials"):
        town.CraftingSession(state, state.party[0])
    assert state.slot == 0  # no slot spent


def test_one_slot_crafts_as_much_as_materials_allow(state):
    state.money = 1000
    town.buy(state, "alchemy_kit")
    town.buy(state, "herb", 10)
    s = town.CraftingSession(state, state.party[0], rng=random.Random(3))
    assert state.slot == 1
    made = 0
    while s.available():
        r = next(r for r in s.available() if r.id == "healing_potion")
        made += s.craft(r).made
    assert state.inventory["herb"] == 0 and state.slot == 1  # still one slot
    assert state.inventory["minor_potion"] == 3 + made
    assert "alchemy" in state.party[0].skills  # learned by doing
    assert "BREW MINOR POTION" in s.forecast(town.recipes()["healing_potion"]).render().upper()


def test_craft_outcomes(state, monkeypatch):
    state.money = 1000
    town.buy(state, "alchemy_kit")
    town.buy(state, "herb", 6)
    s = town.CraftingSession(state, state.party[0], rng=random.Random(1))
    r = town.recipes()["healing_potion"]

    class Out:
        def __init__(self, success, quality=None, critical=False):
            self.success, self.quality, self.critical = success, quality, critical

    def fake(result):
        monkeypatch.setattr(town, "perform", lambda *a, **k: (result, type("U", (), {
            "unlocked": [], "level_ups": []})()))

    fake(Out(False))
    assert s.craft(r).made == 0 and state.inventory["herb"] == 4  # inputs lost
    fake(Out(True, Quality.MASTERWORK))
    assert s.craft(r).made == 2
    fake(Out(True, Quality.STANDARD))
    assert s.craft(r).made == 1
    with pytest.raises(ValueError):
        s.craft(r)


# --- rank and trials --------------------------------------------------------------------------------
def test_rank_eligibility_and_one_notice(state):
    assert state.rank == "E" and not clock.eligible(state)
    assert "not yet eligible" in town.rank_status(state)
    strong(state)
    assert clock.eligible(state)
    assert any("eligible" in line for line in clock.sleep(state))
    assert not any("eligible" in line for line in clock.sleep(state))  # said once


def test_trial_is_solo_and_uses_the_days_entry(state):
    with pytest.raises(ValueError, match="not eligible"):
        town.start_trial(state)
    strong(state)
    b = town.start_trial(state, rng=random.Random(1))
    assert [c.ch for c in b.party] == [state.protagonist]
    assert state.portal_today and state.slot == 1
    for e in b.enemies:
        b._damage(e, 10**9)
    assert town.finish_trial(state, b) and state.rank == "D"
    with pytest.raises(ValueError):
        town.start_trial(state)  # not eligible for C yet


def test_failed_trial_is_not_game_over(state):
    strong(state)
    b = town.start_trial(state, rng=random.Random(1))
    b._damage(b.party[0], 10**9)
    assert not town.finish_trial(state, b) and state.rank == "E"
    assert "game_over" not in state.flags
    with pytest.raises(ValueError, match="down"):
        town.start_trial(state)
    state.protagonist.down = False
    with pytest.raises(ValueError, match="today's portal entry"):
        town.start_trial(state)
    clock.sleep(state)
    town.start_trial(state)  # try again the next day


def test_unwritten_trials_say_so(state):
    state.rank = "D"
    strong(state, total=400)
    with pytest.raises(ValueError, match="isn't written yet"):
        town.start_trial(state)


# --- saves -----------------------------------------------------------------------------------------
def test_calendar_rank_and_rent_round_trip(state):
    clock.pass_days(state, 30)
    state.rank = "D"
    back = GameState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert back.to_dict() == state.to_dict()


def test_version_1_saves_gain_a_calendar(state):
    d = state.to_dict()
    for k in ("date", "slot", "portal_today", "rank", "rent"):
        del d[k]
    assert SAVE_VERSION >= 2
    back = GameState.from_dict(migrate(1, d))
    assert back.date == CFG["calendar"]["start_date"] and back.rank == "E"
    assert back.rent.housed and back.rent.owed == 0


# --- the playable town --------------------------------------------------------------------------------
def test_town_menus(saves):
    from rankersim.game.cli import Game
    # New game -> Shop -> Buy -> Herb -> x5 -> Back -> Work a shift -> Sleep -> Quit
    answers = iter(["1", "3", "1", "5", "2", "3", "4", "10", "13", "3"])
    out = []
    Game(saves, auto=True, seed=1, read=lambda _: next(answers), write=out.append).run()
    text = "\n".join(out)
    assert "Bought Herb x5." in text and "Earned" in text and "You sleep." in text
    assert "Tue 7 Apr 2026, Morning" in text and "Goodbye." in text
    assert date(2026, 4, 6).weekday() == 0
