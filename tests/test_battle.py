"""Phase 3 tests: the battle engine (queue, attacks, stagger, statuses, Scan...)."""

import random
from dataclasses import replace

import pytest

from rankersim.combat.battle import ENEMY, PARTY, Action, Battle
from rankersim.combat.cli import play
from rankersim.combat.data import build_character, enemies, sample_party
from rankersim.combat.view import render_forecast, status_line
from rankersim.forecast import uncertainty
from rankersim.resolution import true_chance


class FixedRng(random.Random):
    """random() always returns `value`: 0.5 gives the 'expected' outcome."""

    def __init__(self, value=0.5):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


def hero(name="[Hero]", weapon="iron_sword", armor=None, **skills):
    base = {"swords": 20, "evasion": 10, "toughness": 10, "one_handed": 10, "analysis": 0}
    return build_character(name, {**base, **skills}, weapon, armor)


def goblin(**changes):
    return replace(enemies()["goblin"], **changes)


def battle(party=None, foes=None, rng=None, **kw):
    return Battle(party or [hero()], foes or [goblin()], rng=rng or FixedRng(), **kw)


def attack(b, target=None, kind="attack", move=None):
    actor = b.advance()
    assert actor is not None and actor.side == PARTY
    b.act(Action(kind, target or b.enemies[0], move))
    return actor


# --- turn queue ------------------------------------------------------------------
def test_initial_timers_are_one_standard_delay():
    b = battle()
    for c in b.combatants:
        assert c.timer == pytest.approx(b.rules.delay(1.0, b.speed(c)))


def test_faster_fighters_get_more_turns():
    fast = hero("[Fast]", weapon="rusty_dagger", daggers=20, evasion=80)
    slow = hero("[Slow]", weapon="maul", hammers=20)
    b = battle(party=[fast, slow], foes=[goblin(skills={"toughness": 90})])
    assert b.speed(b.party[0]) > b.speed(b.party[1])
    order = [c.name for c in b.queue_preview(12)]
    assert order.count("[Fast]") > order.count("[Slow]")


def test_ties_go_to_higher_speed_then_party():
    b = battle(party=[hero("[A]"), hero("[B]", evasion=80)])
    for c in b.combatants:
        c.timer = 0.0
    assert b.next_actor() is b.party[1]  # same timer: higher Speed first
    b2 = battle(party=[hero()], foes=[goblin(skills={})])
    for c in b2.combatants:
        c.timer = 0.0
    b2.speed = lambda c: 0.0  # identical Speed: the player's side wins the tie
    assert b2.next_actor().side == PARTY


def test_ambush_winner_starts_at_zero():
    b = battle(ambush="party")
    assert all(c.timer == 0 for c in b.party)
    assert b.next_actor().side == PARTY
    b = battle(ambush="enemy")
    assert b.next_actor().side == ENEMY


def test_acting_pushes_the_timer_by_weighted_delay():
    b = battle(ambush="party")
    actor = b.advance()
    before = actor.timer
    b.act(Action("attack", b.enemies[0]))
    p = b.profile(actor, Action("attack", b.enemies[0]))
    assert actor.timer - before == pytest.approx(b.rules.delay(p.weight, b.speed(actor)))


# --- hit and damage ------------------------------------------------------------------
def test_profile_uses_doc_formulas():
    b = battle()
    me, foe = b.party[0], b.enemies[0]
    p = b.profile(me, Action("attack", foe))
    assert p.hit == pytest.approx(70 + 20 + b.b(me, "DEX"))  # accuracy + skill + b(DEX)
    assert p.avoid == pytest.approx(foe.level("evasion") + b.b(foe, "DEX"))
    assert p.hit_chance == pytest.approx(true_chance(min(100, max(0, p.hit - p.avoid))))
    pre = (3 + 20 / 2 + b.b(me, "STR") / 2) * 1.0  # sword: power notch 3
    assert p.damage == pytest.approx(10 * max(0, pre - b.defense(foe)))


def test_expected_roll_deals_exact_forecast_damage():
    b = battle(ambush="party")
    foe = b.enemies[0]
    expected = b.profile(b.party[0], Action("attack", foe)).damage
    attack(b)
    assert foe.max_hp - foe.hp == pytest.approx(expected)


def test_variance_is_five_percent_and_crits_double():
    rng = random.Random(1)
    seen = []
    for _ in range(300):
        b = battle(rng=rng, foes=[goblin(skills={"toughness": 30, "evasion": 0})])
        foe = b.enemies[0]
        expected = b.profile(b.party[0], Action("attack", foe)).damage
        b.party[0].timer = -1
        b.advance()
        b.act(Action("attack", foe))
        if foe.hp < foe.max_hp:
            seen.append((foe.max_hp - foe.hp) / expected)
    normal = [r for r in seen if r < 1.5]
    crits = [r for r in seen if r >= 1.5]
    assert all(0.95 <= r <= 1.05 for r in normal)
    assert crits and all(1.9 <= r <= 2.1 for r in crits)


def test_empirical_hit_rate_matches_forecast():
    b = battle(rng=random.Random(3))
    for raw in (20, 50, 80):
        hits = sum(b._roll(raw) for _ in range(20_000)) / 200
        assert hits == pytest.approx(true_chance(raw), abs=1.2)


def test_elemental_weakness_damage_stagger_and_pressured():
    mage = hero("[Mage]", weapon="oak_wand", wind_magic=20, gust=5, wands=5)
    b = battle(party=[mage], foes=[goblin(weak=("wind",))], ambush="party")
    foe = b.enemies[0]
    p = b.profile(b.party[0], Action("move", foe, "gust"))
    assert p.element_mult == 1.5
    assert p.stagger_amount == pytest.approx(b.rules.stagger_amount(3, 20, weakness=True))
    attack(b, kind="move", move="gust")
    assert foe.pressured
    assert b.profile(b.party[0], Action("move", foe, "gust")).stagger_amount == pytest.approx(
        b.rules.stagger_amount(3, 20, weakness=True, pressured=True))
    b._start_turn(foe)  # the goblin's next turn passes...
    b._end_turn(foe, 1.0)
    assert not foe.pressured  # ...and Pressured ends with it


def test_rarity_makes_results_bigger_not_odds_better():
    fire = hero(weapon="oak_wand", fire_magic=20, fireball=5)
    b = battle(party=[fire])
    a = Action("move", b.enemies[0], "fireball")
    p = b.profile(b.party[0], a)
    tier = b.prog.effect_multiplier("honed")
    assert tier == 1.05
    base = max(0, p.pre_defense - b.resistance(b.enemies[0], "fire")) * 1.5  # goblin weak to fire
    assert p.damage == pytest.approx(10 * base * tier)
    assert p.hit_chance == pytest.approx(true_chance(min(100, p.hit - p.avoid)))


# --- stagger --------------------------------------------------------------------------
def test_stagger_fills_then_enemy_loses_turn_and_bar_grows():
    b = battle(foes=[goblin(skills={"toughness": 99, "evasion": 0})], ambush="party")
    foe = b.enemies[0]
    foe.stagger = foe.stagger_max - 1
    attack(b)
    assert foe.staggered
    assert b.avoid(foe) == 0
    staggered_dmg = b.profile(b.party[0], Action("attack", foe)).damage
    foe.staggered = False
    normal_dmg = b.profile(b.party[0], Action("attack", foe)).damage
    foe.staggered = True
    assert staggered_dmg == pytest.approx(1.5 * normal_dmg)
    old_max = foe.stagger_max
    b._start_turn(foe)  # its next turn is lost
    assert not foe.staggered and foe.stagger == 0
    assert foe.stagger_max == pytest.approx(1.25 * old_max)


def test_stagger_drains_ten_percent_per_enemy_turn():
    b = battle()
    foe = b.enemies[0]
    foe.stagger = 50
    assert not b._start_turn(foe)
    assert foe.stagger == pytest.approx(50 - 0.10 * foe.stagger_max)


def test_stagger_bar_sizes():
    """Each enemy has its own bar; the rank only gives the default."""
    b = battle(foes=[goblin(), enemies()["hobgoblin"], enemies()["ogre"]])
    assert [e.stagger_max for e in b.enemies] == [60, 220, 500]
    plain = replace(enemies()["hobgoblin"], stagger_bar=None)
    assert battle(foes=[plain]).enemies[0].stagger_max == 200


# --- Scan, bestiary, and forecast ranges --------------------------------------------------
def test_unscanned_forecast_shows_ranges_scanned_is_exact():
    me = hero(analysis=10, scan=50)
    b = battle(party=[me], ambush="party", rng=FixedRng(0.01))
    foe = b.enemies[0]
    text = render_forecast(b, b.party[0], Action("attack", foe))
    assert "–" in text and "STAGGER +?" in text
    assert "Healthy" in status_line(b, foe)
    attack(b, kind="scan")
    assert b.scanned(foe)
    text = render_forecast(b, b.party[0], Action("attack", foe))
    assert "STAGGER +?" not in text and "%" in text
    assert "HP " in status_line(b, foe)


def test_scan_never_fails_and_trains():
    me = hero(scan=1)
    b = battle(party=[me], ambush="party", rng=FixedRng(0.999))  # worst possible roll
    foe = b.enemies[0]
    assert b.profile(b.party[0], Action("scan", foe)).hit_chance == 100
    attack(b, kind="scan")
    assert b.scanned(foe) and "Scan: Goblin analysed." in b.log
    assert me.skills["scan"].xp > 0 or me.level("scan") > 1


def test_scan_level_sets_how_much_is_revealed():
    shallow = battle(party=[hero(scan=3)], ambush="party")
    attack(shallow, kind="scan")
    foe = shallow.enemies[0]
    assert shallow.reveals(foe, "stats") and not shallow.reveals(foe, "affinities")
    deep = battle(party=[hero(scan=12)], ambush="party", scan_depth=dict(shallow.scan_depth),
                  bestiary=set(shallow.bestiary))
    attack(deep, kind="scan")
    foe = deep.enemies[0]
    assert deep.reveals(foe, "affinities") and deep.reveals(foe, "moves")
    assert not deep.reveals(foe, "drops")
    # A weaker scan later never forgets what a deeper one learned.
    again = battle(party=[hero(scan=2)], ambush="party", scan_depth=deep.scan_depth,
                   bestiary=deep.bestiary)
    attack(again, kind="scan")
    assert again.reveals(again.enemies[0], "moves")
    # Old saves knew types without a depth: those count as level 1.
    old = battle(bestiary={("goblin", 0)})
    assert old.scan_level(old.enemies[0]) == 1


def test_scan_knowledge_is_per_type_and_carries_over():
    bestiary = {("goblin", 0)}
    b = battle(foes=[goblin(), goblin()], bestiary=bestiary)
    assert all(b.scanned(e) for e in b.enemies)
    assert [e.name for e in b.enemies] == ["Goblin A", "Goblin B"]


def test_range_offsets_are_per_instance():
    b = battle(foes=[goblin(), goblin()], rng=random.Random(2))
    a, c = b.enemies
    assert a.offsets.get("hit") != c.offsets.get("hit")
    assert a.offsets.get("hit") == a.offsets.get("hit")


def test_range_width_follows_analysis():
    for analysis, text in [(60, "–"), (100, None)]:
        b = battle(party=[hero(analysis=analysis)])
        line = render_forecast(b, b.party[0], Action("attack", b.enemies[0])).splitlines()[1]
        assert ("–" in line) == (text is not None)  # exact numbers at Analysis 100
    assert uncertainty(60) == 10


def test_boss_must_be_rescanned_after_phase_change():
    b = battle(foes=["ogre"], bestiary={("ogre", 0)})
    boss = b.enemies[0]
    assert b.scanned(boss)
    b._damage(boss, boss.max_hp * 0.4)  # below 66%
    assert boss.phase == 1 and not b.scanned(boss)
    assert "[placeholder: the boss changes phase]" in b.log


# --- statuses ---------------------------------------------------------------------------
def test_burn_ticks_for_three_turns_then_ends():
    b = battle()
    foe = b.enemies[0]
    foe.statuses["burn"] = 3
    for _ in range(3):
        before = foe.hp
        b._start_turn(foe)
        assert before - foe.hp == pytest.approx(0.05 * foe.max_hp)
        b._end_turn(foe, 1.0)
    assert "burn" not in foe.statuses


def test_poison_persists_between_fights_until_cured():
    me = hero()
    b = battle(party=[me])
    b.party[0].statuses["poison"] = 6
    b.enemies[0].hp = 0
    b._damage(b.enemies[0], 0)  # end the fight
    b._check_outcome()
    assert me.conditions == {"poison": 6}  # the timer carries over too
    b2 = battle(party=[me], rng=FixedRng())
    assert "poison" in b2.party[0].statuses
    b2.inventory["antidote"] = 1
    b2.current = b2.party[0]
    b2.act(Action("item", b2.party[0], item="antidote"))
    assert "poison" not in b2.party[0].statuses


def test_stun_loses_the_next_action():
    b = battle()
    foe = b.enemies[0]
    foe.statuses["stun"] = 1
    assert b._start_turn(foe) is True and "stun" not in foe.statuses


def test_chill_fear_blind_silence():
    me = hero(weapon="oak_wand", fire_magic=20, fireball=5, power_strike=5)
    b = battle(party=[me])
    c = b.party[0]
    speed = b.speed(c)
    c.statuses["chill"] = 2
    assert b.speed(c) == speed - 10
    hit = b.profile(c, Action("attack", b.enemies[0])).hit
    c.statuses["blind"] = 2
    assert b.profile(c, Action("attack", b.enemies[0])).hit == pytest.approx(hit - 30)
    assert b.can_use(c, b_move("fireball"))
    c.statuses["silence"] = 2
    assert not b.can_use(c, b_move("fireball"))
    del c.statuses["silence"]
    c.statuses["fear"] = 2
    assert not b.can_use(c, b_move("fireball"))  # no offensive skills


def b_move(move_id):
    from rankersim.combat.data import moves
    return moves()[move_id]


def test_status_reapplication_refreshes_not_stacks():
    me = hero(rending_cut=5)
    b = battle(party=[me], ambush="party", rng=FixedRng(0.0))
    foe = b.enemies[0]
    foe.statuses["bleed"] = 1
    attack(b, kind="move", move="rending_cut")
    assert foe.statuses["bleed"] == 3


def test_resisting_a_status_trains_the_resisting_skill():
    me = hero(toughness=30)
    b = battle(party=[me], foes=[enemies()["hobgoblin"]], rng=FixedRng(0.99))
    p = replace(b.profile(b.enemies[0], Action("attack", b.party[0])), status="bleed")
    before = me.skills["toughness"].xp
    b._apply_status(b.enemies[0], b.party[0], p)
    assert "bleed" not in b.party[0].statuses and me.skills["toughness"].xp > before


# --- costs and resources -------------------------------------------------------------------
def test_techniques_cost_stamina_which_regenerates_and_refills():
    me = hero(power_strike=0)
    b = battle(party=[me], ambush="party")
    c = b.party[0]
    attack(b, kind="move", move="power_strike")
    assert c.stamina == pytest.approx(c.max_stamina + 0.0 - 10)  # regen capped at max first
    b._start_turn(c)
    assert c.stamina == pytest.approx(min(c.max_stamina, c.max_stamina - 10 + 0.1 * c.max_stamina))


def test_hp_and_mana_carry_over_stamina_does_not():
    me = hero()
    b = battle(party=[me])
    b.party[0].hp -= 100
    b.party[0].stamina = 0
    b.enemies[0].hp = 0
    b._damage(b.enemies[0], 0)
    b2 = battle(party=[me])
    assert b2.party[0].hp == pytest.approx(b2.party[0].max_hp - 100)
    assert b2.party[0].stamina == b2.party[0].max_stamina


# --- falling, reviving, defeat -----------------------------------------------------------------
def test_falling_counts_as_death_and_stays_down():
    a, c = hero("[A]"), hero("[B]")
    b = battle(party=[a, c])
    b._damage(b.party[0], 10**6)
    assert b.party[0].down and a.deaths == 1 and b.outcome is None
    b.enemies[0].hp = 0
    b._damage(b.enemies[0], 0)
    assert a.down  # even after the fight
    assert battle(party=[a, c]).party[0].down


def test_revive_with_item_and_raise():
    healer = hero("[Healer]", weapon="oak_wand", healing_magic=20, **{"raise": 5})
    b = battle(party=[healer, hero("[A]"), hero("[B]")], ambush="party")
    b.inventory["revive_tonic"] = 1
    b._damage(b.party[1], 10**6)
    b._damage(b.party[2], 10**6)
    actor = b.advance()
    b.act(Action("item", b.party[1], item="revive_tonic"))
    assert b.party[1].active and b.party[1].hp == pytest.approx(0.25 * b.party[1].max_hp)
    b.current = b.party[0]
    b.act(Action("move", b.party[2], "raise"))
    assert b.party[2].active


def test_defeat_when_whole_party_is_down():
    b = battle(party=[hero("[A]"), hero("[B]")])
    for c in b.party:
        b._damage(c, 10**6)
    assert b.outcome == "defeat" and b.advance() is None


# --- fleeing, intimidation, taunt, targeting ------------------------------------------------
def test_flee_not_offered_against_bosses():
    b = battle(foes=["ogre"], ambush="party")
    assert not any(o.kind == "flee" for o in b.options(b.advance()))


def test_successful_flee_ends_battle():
    b = battle(party=[hero(running=50)], ambush="party", rng=FixedRng(0.0))
    b.advance()
    b.act(Action("flee"))
    assert b.outcome == "fled"


def test_intimidate_only_weak_regular_enemies():
    me = hero(intimidation=60)
    b = battle(party=[me], foes=[goblin(), "ogre"], ambush="party", rng=FixedRng(0.0))
    actor = b.advance()
    assert not any(o.kind == "intimidate" for o in b.options(actor))
    gob, ogre = b.enemies
    gob.hp = gob.max_hp * 0.2
    ogre.hp = ogre.max_hp * 0.2
    targets = [o.target for o in b.options(actor) if o.kind == "intimidate"]
    assert targets == [gob]  # bosses never flee
    b.act(Action("intimidate", gob))
    assert gob.fled


def test_taunt_overrides_targeting():
    tank, other = hero("[Tank]", taunt=50), hero("[Other]")
    b = battle(party=[tank, other], foes=[goblin(profile="predator")])
    b.party[0].hp = b.party[0].max_hp  # predator would pick the weaker [Other]
    b.party[1].hp = 10
    foe = b.enemies[0]
    assert b.choose_target(foe) is b.party[1]
    foe.taunted_by = b.party[0]
    assert b.choose_target(foe) is b.party[0]


def test_targeting_profiles():
    big, small = hero("[Big]", toughness=90), hero("[Small]")
    caster = hero("[Caster]", weapon="oak_wand", fire_magic=10)
    b = battle(party=[big, small, caster])
    b.party[1].hp = 50
    e = b.enemies[0]
    e.enemy = goblin(profile="brute")
    assert b.choose_target(e) is b.party[0]
    e.enemy = goblin(profile="predator")
    assert b.choose_target(e) is b.party[1]
    e.enemy = goblin(profile="hunter")
    assert b.choose_target(e) is b.party[2]


# --- parry ------------------------------------------------------------------------------------
def test_parry_negates_melee_and_counters_at_fifty():
    me = hero(one_handed=100)
    b = battle(party=[me], rng=FixedRng(0.1))  # parry chance 25% > 10% roll
    foe, c = b.enemies[0], b.party[0]
    p = b.profile(foe, Action("attack", c))
    b._attack(foe, c, p)
    assert c.hp == c.max_hp
    assert foe.hp < foe.max_hp  # counterattack landed
    assert any("parries" in line for line in b.log)


# --- combat XP --------------------------------------------------------------------------------
def test_hit_trains_weapon_and_style_dodge_trains_evasion_hits_train_toughness():
    me = hero(armor="leather_vest", light_armor=5)
    me.equipment["armor"] = "leather_vest"
    b = battle(party=[me], ambush="party")
    c, foe = b.party[0], b.enemies[0]
    xp = lambda s: me.skills[s].xp + me.prog.total_xp(me.skills[s].level)
    before = {s: xp(s) for s in ("swords", "one_handed", "evasion", "toughness", "light_armor")}
    attack(b)
    assert xp("swords") > before["swords"] and xp("one_handed") > before["one_handed"]
    b._attack(foe, c, b.profile(foe, Action("attack", c)))  # expected roll: hits
    assert xp("toughness") > before["toughness"] and xp("light_armor") > before["light_armor"]
    miss = replace(b.profile(foe, Action("attack", c)), hit_raw=0.0)
    b._attack(foe, c, miss)
    assert xp("evasion") > before["evasion"]


def test_spell_trains_school_and_implement():
    me = hero(weapon="oak_wand", fire_magic=20, fireball=5, wands=5)
    b = battle(party=[me], ambush="party")
    before = me.skills["wands"].level, me.skills["wands"].xp, me.skills["fire_magic"].xp
    attack(b, kind="move", move="fireball")
    assert (me.skills["wands"].level, me.skills["wands"].xp) != before[:2]
    assert me.skills["fire_magic"].xp != before[2] or me.skills["fire_magic"].level > 20


# --- insight ------------------------------------------------------------------------------------
def test_insight_reveals_the_next_enemy_move():
    me = hero(insight=100)
    b = battle(party=[me], rng=FixedRng(0.0), ambush="party")
    b.advance()
    assert b.insight is not None and "Goblin" in b.insight


# --- whole battles -------------------------------------------------------------------------------
def test_act_rejects_unavailable_actions():
    b = battle(ambush="party")
    b.advance()
    with pytest.raises(ValueError):
        b.act(Action("move", b.enemies[0], "fireball"))


@pytest.mark.parametrize("seed", range(25))
def test_random_battles_always_finish(seed):
    rng = random.Random(seed)
    party, inv = sample_party()
    foes = ["ogre"] if seed % 5 == 0 else ["goblin", "goblin", "goblin_shaman", "hobgoblin"]
    b = Battle(party, foes, inv, rng=rng, ambush="roll")
    for _ in range(2000):
        actor = b.advance()
        if actor is None:
            break
        b.act(rng.choice(b.options(actor)))
    assert b.outcome in ("victory", "defeat", "fled")


def test_cli_plays_with_scripted_input():
    answers = iter(["9999", "1", "n"] + ["1", "y"] * 1000)
    out = []
    result = play("goblins", seed=1, read=lambda _: next(answers), write=out.append)
    assert result in ("victory", "defeat", "fled")
    assert any("FORECAST" in line for line in out)


def test_cli_auto_mode():
    assert play("boss", auto=True, seed=2, write=lambda _: None) in ("victory", "defeat")
