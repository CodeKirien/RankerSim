"""Pre-Layer 6 tests: dual wielding, shields, ranged and thrown weapons,
Precision crits, poison timers, Purify, heal XP, per-enemy bars, and the
INT/WIS reveal discount."""

import random
from dataclasses import replace

import pytest

from rankersim.combat.battle import PARTY, Action, Battle
from rankersim.combat.data import build_character, enemies, items, offhand_problem
from rankersim.combat.rules import CombatRules
from rankersim.combat.view import render_forecast
from rankersim.config import default_config
from rankersim.forecast import reveal_discount
from rankersim.game.expedition import tick_conditions
from rankersim.game.state import GameState

R = CombatRules.from_config()


class FixedRng(random.Random):
    def __init__(self, value=0.5):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


def hero(weapon="iron_sword", offhand=None, **skills):
    base = {"swords": 20, "evasion": 10, "toughness": 10, "one_handed": 10}
    return build_character("[Hero]", {**base, **skills}, weapon, None, offhand=offhand)


def goblin(**changes):
    return replace(enemies()["goblin"], **changes)


def battle(party=None, foes=None, rng=None, **kw):
    return Battle(party or [hero()], foes or [goblin()], rng=rng or FixedRng(), **kw)


def sure_hit(p):
    return replace(p, hit_raw=100.0, crit=0.0)


# --- equipment rules --------------------------------------------------------------------------
@pytest.mark.parametrize("main, off, ok", [
    ("iron_sword", "steel_dagger", True),
    ("rusty_dagger", "iron_sword", True),
    ("iron_sword", "buckler", True),
    (None, "kite_shield", True),
    ("oak_wand", "buckler", True),
    ("maul", "buckler", False),        # two hands
    ("short_bow", "buckler", False),   # bows need both hands
    ("war_axe", "steel_dagger", False),
    ("oak_wand", "steel_dagger", False),
    ("iron_sword", "minor_potion", False),
])
def test_offhand_rules(main, off, ok):
    assert (offhand_problem(main, off) is None) == ok


def test_build_character_refuses_a_bad_offhand():
    with pytest.raises(ValueError, match="both hands"):
        hero(weapon="maul", offhand="buckler")


# --- dual wielding --------------------------------------------------------------------------
def test_offhand_penalty_shrinks_with_level():
    assert R.offhand_hit_penalty(0) == 25 and R.offhand_hit_penalty(100) == 5
    assert R.offhand_damage(0) == 0.3 and R.offhand_damage(100) == pytest.approx(0.5)
    assert R.offhand_damage(50) == pytest.approx(0.4)


def test_dual_wield_attack_adds_an_offhand_hit():
    b = battle(party=[hero(offhand="steel_dagger", daggers=10)], rng=FixedRng(0.2))
    me, foe = b.party[0], b.enemies[0]
    p = b.profile(me, Action("attack", foe))
    assert p.follow is not None and p.follow.name == "Off-hand"
    assert p.follow.hit == pytest.approx(
        items()["steel_dagger"].accuracy + 10 + b.b(me, "DEX") - 25)
    assert "+ OFF-HAND" in render_forecast(b, me, Action("attack", foe))
    foe.hp = foe.max_hp = 10**6
    b.current = me
    b.act(Action("attack", foe))
    assert foe.hits_taken == 2
    assert "dual_wielding" in me.ch.skills  # the style unlocks by use


def test_dual_wield_training_lowers_the_penalty():
    lo = battle(party=[hero(offhand="steel_dagger", daggers=10)])
    hi = battle(party=[hero(offhand="steel_dagger", daggers=10, dual_wielding=100)])
    plo = lo.profile(lo.party[0], Action("attack", lo.enemies[0])).follow
    phi = hi.profile(hi.party[0], Action("attack", hi.enemies[0])).follow
    assert phi.hit - plo.hit == pytest.approx(20)
    assert phi.damage / plo.damage == pytest.approx(0.5 / 0.3)


def test_no_offhand_follow_up_without_a_second_weapon():
    b = battle()
    assert b.profile(b.party[0], Action("attack", b.enemies[0])).follow is None


def test_dual_wield_adds_weight_to_speed():
    one = battle(party=[hero()])
    two = battle(party=[hero(offhand="steel_dagger")])
    assert two.speed(two.party[0]) <= one.speed(one.party[0])


# --- shields -------------------------------------------------------------------------------------
def test_block_chance_and_reduction():
    assert R.block_chance(15, 40) == 25
    assert R.block_chance(25, 200) == 35  # capped
    assert R.block_reduction(0) == 0.35 and R.block_reduction(100) == 0.6


def test_attacks_on_a_shielded_target_forecast_the_block():
    b = battle(foes=[goblin(offhand="buckler")])
    p = b.profile(b.party[0], Action("attack", b.enemies[0]))
    assert p.block_chance == 15  # buckler 15, goblin has no Shields skill
    assert "BLOCK 15%" in render_forecast(b, b.party[0], Action("attack", b.enemies[0]))


def test_a_block_cuts_damage_and_trains_shields():
    me = hero(offhand="kite_shield", shields=20)
    b = battle(party=[me])
    foe, c = b.enemies[0], b.party[0]
    p = b.profile(foe, Action("attack", c))
    assert p.block_chance == pytest.approx(25 + 20 / 4)
    before = c.hp
    xp = me.skills["shields"].xp
    b._attack(foe, c, replace(sure_hit(p), block_chance=100.0))
    assert before - c.hp == pytest.approx(p.damage * (1 - R.block_reduction(20)))
    assert me.skills["shields"].xp > xp


def test_shield_bash_uses_its_own_notches():
    b = battle(party=[hero(offhand="buckler", shields=10)])
    me, foe = b.party[0], b.enemies[0]
    bash = Action("bash", foe)
    assert bash in b.options(me) and bash.label() == "Shield Bash → Goblin"
    p = b.profile(me, bash)
    assert (p.power, p.stagger) == (1, 4) and p.skill == "shields" and p.melee
    assert Action("bash", foe) not in battle().options(battle().party[0])


# --- ranged --------------------------------------------------------------------------------------
def archer(**skills):
    base = {"bows": 20, "evasion": 10, "toughness": 10}
    return build_character("[Archer]", {**base, **skills}, "short_bow")


def test_bow_shots_are_ranged_and_train_marksmanship():
    b = battle(party=[archer()])
    me, foe = b.party[0], b.enemies[0]
    p = b.profile(me, Action("attack", foe))
    assert not p.melee and "marksmanship" in p.tags and "ranged" in p.tags
    assert (p.power, p.stagger) == (3, 2)
    b.current = me
    b.act(Action("attack", foe))
    assert "marksmanship" in me.ch.skills


def test_ranged_shots_cannot_be_parried():
    parry_foe = goblin(weapon="iron_sword", skills={**enemies()["goblin"].skills,
                                                     "swords": 10, "one_handed": 100})
    b = battle(party=[archer()], foes=[parry_foe], rng=FixedRng(0.01))
    me, foe = b.party[0], b.enemies[0]
    b._attack(me, foe, b.profile(me, Action("attack", foe)))
    assert foe.hits_taken == 1  # a melee hit would be parried at this roll


def test_first_strike_scales_with_marksmanship():
    assert R.first_strike(0) == 0.25 and R.first_strike(100) == 0.75
    plain = battle(party=[archer()])
    trained = battle(party=[archer(marksmanship=100)])
    full = plain.rules.delay(1.0, plain.speed(plain.party[0]))
    assert plain.party[0].timer == pytest.approx(full * 0.75)
    assert trained.party[0].timer == pytest.approx(full * 0.25)


def test_aimed_shot_needs_marksmanship_and_a_ranged_weapon():
    b = battle(party=[archer()])
    shot = Action("move", b.enemies[0], "aimed_shot")
    assert shot not in b.options(b.party[0])  # Marksmanship not learned yet
    b = battle(party=[archer(marksmanship=5)])
    me, foe = b.party[0], b.enemies[0]
    shot = Action("move", foe, "aimed_shot")
    assert shot in b.options(me)
    basic, aimed = b.profile(me, Action("attack", foe)), b.profile(me, shot)
    assert aimed.hit == pytest.approx(basic.hit + 15)
    assert aimed.crit == pytest.approx(basic.crit + 10)
    assert aimed.cost_stamina > 0 and aimed.weight > basic.weight
    assert shot not in battle(party=[hero(marksmanship=5)]).options(
        battle(party=[hero(marksmanship=5)]).party[0])


# --- thrown --------------------------------------------------------------------------------------
def test_throwing_uses_up_the_item_and_scales_with_throwing():
    b = battle(party=[hero(daggers=10)])
    b.inventory["throwing_knife"] = 2
    me, foe = b.party[0], b.enemies[0]
    throw = Action("throw", foe, item="throwing_knife")
    assert throw in b.options(me) and throw.label() == "Throw Throwing Knife → Goblin"
    p = b.profile(me, throw)
    assert not p.melee and "throwing" in p.tags
    b.current = me
    b.act(throw)
    assert b.inventory["throwing_knife"] == 1
    assert "throwing" in me.ch.skills
    me.ch.skills["throwing"].level = 100
    assert b.profile(me, throw).pre_defense == pytest.approx(p.pre_defense * 1.5)


def test_firebombs_hit_weaknesses_and_are_not_recovered():
    b = battle(party=[hero()])
    b.inventory["firebomb"] = 1
    p = b.profile(b.party[0], Action("throw", b.enemies[0], item="firebomb"))
    assert p.element == "fire" and p.element_mult == 1.5  # goblins are weak to fire
    assert not items()["firebomb"].recoverable


def test_thrown_weapons_come_back_after_a_win():
    assert R.recover_chance(0) == 0.5 and R.recover_chance(200) == 0.95
    b = battle(party=[hero()], rng=FixedRng(0.4))
    b.inventory["throwing_knife"] = 1
    me = b.party[0]
    b.thrown.append((me, "throwing_knife"))
    b.inventory["throwing_knife"] -= 1
    b._damage(b.enemies[0], 10**9)
    assert b.outcome == "victory" and b.inventory["throwing_knife"] == 1
    assert b.recovered["throwing_knife"] == 1


def test_thrown_weapons_are_lost_when_fleeing():
    b = battle(party=[hero()], rng=FixedRng(0.01))
    b.thrown.append((b.party[0], "throwing_knife"))
    b.outcome = "fled"
    b._finish_battle()
    assert b.inventory.get("throwing_knife", 0) == 0


# --- Precision ----------------------------------------------------------------------------------
def test_precision_raises_crit_and_unlocks_from_crits():
    b = battle(party=[hero()], rng=FixedRng(0.01))
    me, foe = b.party[0], b.enemies[0]
    weapon_crit = items()["iron_sword"].crit
    assert b.profile(me, Action("attack", foe)).crit == pytest.approx(weapon_crit)
    foe.hp = foe.max_hp = 10**6
    for _ in range(3):  # a roll of 1 always crits
        b._attack(me, foe, b.profile(me, Action("attack", foe)))
    assert "precision" in me.ch.skills
    me.ch.skills["precision"].level = 50
    assert b.profile(me, Action("attack", foe)).crit == pytest.approx(weapon_crit + 5)


# --- poison timers and cures --------------------------------------------------------------------
def test_poison_lasts_ten_turns_in_a_fight():
    cfg = default_config()["combat"]["status"]["poison"]
    assert cfg["duration"] == 10 and cfg["room_steps"] == 3
    b = battle()
    me = b.party[0]
    me.statuses["poison"] = cfg["duration"]
    for _ in range(10):
        assert "poison" in me.statuses
        b._end_turn(me, 1.0)
    assert "poison" not in me.statuses


def test_poison_ticks_per_room_and_never_kills_outside_fights():
    s = GameState.new()
    ch = s.party[0]
    ch.conditions["poison"] = 10
    log = tick_conditions(s)
    assert ch.conditions["poison"] == 7 and ch.hp is not None and any("poison" in x for x in log)
    ch.hp = 5.0
    tick_conditions(s)
    assert ch.hp == 1.0 and ch.conditions["poison"] == 4
    tick_conditions(s, rooms=2)  # 6 steps, but only 4 remain
    assert "poison" not in ch.conditions and ch.hp == 1.0
    assert ch.tag_counts[("survived_poison", None)] == 1


def test_untimed_conditions_last_until_cured():
    s = GameState.new()
    s.party[0].conditions["poison"] = 0  # 0 = until cured
    tick_conditions(s, rooms=5)
    assert s.party[0].conditions == {"poison": 0}


def healer(**skills):
    base = {"healing_magic": 14, "mend": 8, "evasion": 8, "toughness": 6}
    return build_character("[Healer]", {**base, **skills}, "oak_wand")


def test_purify_cures_poison_and_trains():
    me = healer()
    me.check_unlocks()  # healing_magic 14 unlocks Purify (needs 5)
    assert "purify" in me.skills
    b = battle(party=[me, hero()])
    ally = b.party[1]
    assert not [o for o in b.options(b.party[0]) if o.move == "purify"]
    ally.statuses["poison"] = 10
    cure = Action("move", ally, "purify")
    assert cure in b.options(b.party[0])
    assert "CURES Poison" in render_forecast(b, b.party[0], cure)
    xp = me.skills["purify"].xp
    b.current = b.party[0]
    b.act(cure)
    assert "poison" not in ally.statuses and me.skills["purify"].xp > xp


# --- heal XP -------------------------------------------------------------------------------------
def lifetime_xp(ch, skill):
    st, d = ch.skills[skill], ch.definition(skill)
    return ch.prog.total_xp(st.level, d.tier, d.kind == "subskill") + st.xp


def test_heals_train_like_an_even_match():
    me = healer()
    b = battle(party=[me, hero()])
    ally = b.party[1]
    ally.hp = 1.0
    p = b.profile(b.party[0], Action("move", ally, "mend"))
    xp = lifetime_xp(me, "mend")
    b.current = b.party[0]
    b.act(Action("move", ally, "mend"))
    restored = ally.hp - 1.0
    assert restored == pytest.approx(min(p.heal, ally.max_hp - 1.0))
    expected = b.prog.xp_per_use(restored / 10, 50, me.definition("mend").activity, True)
    assert lifetime_xp(me, "mend") - xp == pytest.approx(expected)


def test_overhealing_trains_less():
    def gained(missing):
        me = healer()
        b = battle(party=[me, hero()])
        b.party[1].hp = b.party[1].max_hp - missing
        before = lifetime_xp(me, "healing_magic")
        b.current = b.party[0]
        b.act(Action("move", b.party[1], "mend"))
        return lifetime_xp(me, "healing_magic") - before
    assert gained(10) < gained(150)


# --- per-enemy HP ----------------------------------------------------------------------------------
def test_enemy_hp_multiplier():
    plain = battle(foes=[goblin(hp_mult=1.0)]).enemies[0]
    small = battle(foes=[goblin()]).enemies[0]  # goblins: x0.9
    assert small.max_hp == pytest.approx(plain.max_hp * 0.9)


# --- INT/WIS reveal discount ----------------------------------------------------------------------
def test_reveal_discount_is_small_and_capped():
    assert reveal_discount(40, 8, 8) == pytest.approx(36)    # (8 + 8) / 4 = 4 levels
    assert reveal_discount(10, 40, 40) == pytest.approx(7.5)  # capped at 25%
    assert reveal_discount(80, 0, 0) == 80


def test_party_side_of_new_actions():
    """Throw is party-only (it uses the shared inventory)."""
    b = battle(party=[hero()], foes=[goblin(offhand="buckler")])
    b.inventory["throwing_knife"] = 1
    foe = b.enemies[0]
    assert not [o for o in b.options(foe) if o.kind == "throw"]
    assert [o for o in b.options(foe) if o.kind == "bash"]
    assert b.party[0].side == PARTY
