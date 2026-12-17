"""Equipment: the shared bag and each character's weapon / off-hand / armor slots."""

import pytest

from rankersim.game import gear
from rankersim.game.state import GameState


@pytest.fixture
def state():
    s = GameState.new()
    s.inventory.update({"steel_dagger": 1, "war_axe": 1, "buckler": 1, "chain_shirt": 1,
                        "rusty_dagger": 1, "short_bow": 1})
    return s


def gear_of(s, member=0):
    return {k: (v if isinstance(v, str) or v is None else v.id)
            for k, v in s.party[member].equipment.items()}


def test_equipping_swaps_with_the_bag(state):
    log = gear.equip(state, 0, "chain_shirt")
    assert gear_of(state)["armor"] == "chain_shirt"
    assert state.inventory["chain_shirt"] == 0 and state.inventory["leather_vest"] == 1
    assert any("puts away Leather Vest" in line for line in log)


def test_unequip_returns_to_the_bag(state):
    gear.unequip(state, 0, "armor")
    assert gear_of(state)["armor"] is None and state.inventory["leather_vest"] == 1
    with pytest.raises(ValueError):
        gear.unequip(state, 0, "armor")


def test_shield_and_dual_wield_go_in_the_off_hand(state):
    gear.equip(state, 0, "buckler", "offhand")
    assert gear_of(state)["offhand"] == "buckler"
    gear.equip(state, 0, "steel_dagger", "offhand")  # sword + dagger: dual wielding
    assert gear_of(state)["offhand"] == "steel_dagger" and state.inventory["buckler"] == 1
    with pytest.raises(ValueError):
        gear.equip(state, 0, "chain_shirt", "offhand")


def test_two_handed_weapons_clear_the_off_hand(state):
    gear.equip(state, 0, "buckler", "offhand")
    log = gear.equip(state, 0, "war_axe")
    assert gear_of(state)["weapon"] == "war_axe" and gear_of(state)["offhand"] is None
    assert state.inventory["buckler"] == 1 and state.inventory["iron_sword"] == 1
    assert any("needs both hands" in line for line in log)
    with pytest.raises(ValueError, match="both hands"):
        gear.equip(state, 0, "buckler", "offhand")


def test_bad_equips_change_nothing(state):
    before = (gear_of(state), dict(state.inventory))
    for args in [("minor_potion",), ("herb",), ("nothing_like_this",), ("short_bow", "offhand")]:
        with pytest.raises((ValueError, KeyError)):
            gear.equip(state, 0, *args)
    assert (gear_of(state), dict(state.inventory)) == before


def test_categories_and_descriptions():
    from rankersim.combat.data import items
    assert gear.category(items()["war_axe"]) == "weapons"
    assert gear.category(items()["buckler"]) == "armor"
    assert gear.category(items()["firebomb"]) == "consumables"
    assert gear.category(items()["alchemy_kit"]) == "key"
    assert gear.slots_for(items()["steel_dagger"]) == ("weapon", "offhand")
    assert gear.slots_for(items()["war_axe"]) == ("weapon",)
    assert "Two-handed" in gear.describe(items()["war_axe"])[0]
    assert gear.describe(items()["minor_potion"])[0].startswith("Restores")
