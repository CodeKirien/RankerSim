"""Runs a set of seeded battles in the Python version and prints everything
that happened as JSON, for tests/combat.diff.test.js to compare against."""
import json, random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from rankersim.combat.battle import Battle
from rankersim.combat.cli import ENCOUNTERS, run_battle
from rankersim.combat.data import sample_party

TACTICS = ["manual", "assault", "support", "conserve"]

def scripted_menu(calls):
    def menu(title, options):
        calls.append([title, list(options)])
        if title == "Commit?":
            return 0
        return (len(calls) * 7) % len(options)
    return menu

def party_state(party):
    return [[c.name, round(c.hp, 6) if c.hp is not None else None, round(c.mana, 6) if c.mana is not None else None,
             c.down, sorted(c.conditions.items()), sorted((s.id, s.level, round(s.xp, 6)) for s in c.skills.values())]
            for c in party]

# Extra scenarios: gear builds for the protagonist and odd encounters.
BUILDS = [
    {},
    {"weapon": "steel_dagger", "offhand": "rusty_dagger", "skills": {"daggers": 20, "dual_wielding": 15}},
    {"weapon": "iron_sword", "offhand": "kite_shield", "skills": {"shields": 20, "taunt": 10}},
    {"weapon": "short_bow", "skills": {"marksmanship": 18, "bows": 18}},
    {"weapon": "maul", "armor": "iron_plate", "skills": {"maces": 20, "two_handed": 12, "heavy_armor": 10, "intimidation": 15}},
    {"weapon": "gnarled_wand", "skills": {"fire_magic": 20, "wands": 10, "insight": 12}},
    {"weapon": "war_axe", "offhand": "buckler", "skills": {"axes": 15, "throwing": 20, "lone_wolf": 30}},
]
FOES = [["goblin", "goblin", "goblin_shaman", "hobgoblin"], ["ogre"], ["d_rank_examiner"],
        ["goblin_shaman", "goblin_shaman"], ["hobgoblin", "goblin"]]
EXTRA_INV = {"firebomb": 2, "throwing_axe": 2, "antidote": 1, "revive_tonic": 1}

def scenarios(n):
    for seed in range(n):
        for enc in ("goblins", "boss"):
            yield seed, ENCOUNTERS[enc], {}, False, enc
        yield seed, FOES[seed % len(FOES)], BUILDS[seed % len(BUILDS)], seed % 2 == 0, "mixed"

def equip(party, inv, build):
    from rankersim.character import SkillState
    me = party[0]
    for k in ("weapon", "offhand", "armor"):
        if k in build:
            me.equipment[k] = build[k]
    for sk, lv in build.get("skills", {}).items():
        if sk in me.book:
            me.skills[sk] = SkillState(sk, level=lv)
    for k, v in EXTRA_INV.items():
        inv[k] = inv.get(k, 0) + v

out = []
for seed, foes, build, solo, enc in scenarios(int(sys.argv[1]) if len(sys.argv) > 1 else 12):
    if True:
        rng = random.Random(seed)
        party, inv = sample_party()
        if enc == "mixed":
            equip(party, inv, build)
            if solo:
                party = party[:1]
        for i, c in enumerate(party[1:]):
            c.tactic = TACTICS[(seed + i) % 4]
        b = Battle(party, foes, inv, rng=rng, ambush="roll")
        lines, calls = [], []
        auto = seed % 3 == 0
        outcome = run_battle(b, auto, rng, write=lines.append, menu=None if auto else scripted_menu(calls))
        out.append({"seed": seed, "enc": enc, "foes": foes, "auto": auto, "outcome": outcome, "log": lines,
                    "calls": calls, "party": party_state(party), "inv": dict(inv)})
print(json.dumps(out))
