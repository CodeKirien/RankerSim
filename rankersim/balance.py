"""Phase 4: the balance simulator.

Runs thousands of fights and checks the design targets:
  * about five hits per side in an even fight, at every stage
  * sensible stagger timing for regular, elite, and boss bars
  * Lone Wolf at about three people's worth, and a full party strongest
  * the notch budget (no over-budget move is simply better)

    python -m rankersim.balance                     # default config
    python -m rankersim.balance --fights 2000 --seed 7
    python -m rankersim.balance --set combat.stagger.regular=120

`--set` overrides any config value for one run, so tuning ideas can be
tried before they are written into data/config.toml.
"""

from __future__ import annotations

import argparse
import copy
import random
import statistics
import tomllib
from dataclasses import dataclass
from typing import Any, Mapping

from .combat.battle import ENEMY, Action, Battle
from .combat.data import EnemyDef, Item, build_character
from .combat.rules import CombatRules
from .config import default_config

RANKS = ("regular", "elite", "boss")


# --- config overrides -------------------------------------------------------------
def with_overrides(overrides: Mapping[str, str] | None = None,
                   config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Copy the config and set dotted keys, e.g. {"combat.stagger.regular": "120"}."""
    cfg = copy.deepcopy(dict(config or default_config()))
    for key, raw in (overrides or {}).items():
        *path, last = key.split(".")
        node = cfg
        for part in path:
            node = node[part]
        if last not in node:
            raise KeyError(f"unknown config key {key}")
        node[last] = tomllib.loads(f"v = {raw}")["v"]
    return cfg


# --- builds -------------------------------------------------------------------------
def _stage(cfg: Mapping[str, Any], stage: str) -> Mapping[str, Any]:
    return cfg["balance"]["stages"][stage]


def stage_gear(cfg: Mapping[str, Any], stage: str) -> tuple[Item, Item]:
    s = _stage(cfg, stage)
    weapon = Item(f"{stage}_sword", f"{stage.title()} Sword", "weapon", skill="swords",
                  might=s["weapon_might"], accuracy=s["weapon_accuracy"], crit=s["weapon_crit"])
    armor = Item(f"{stage}_armor", f"{stage.title()} Armor", "armor", skill="medium_armor",
                 rating=s["armor_rating"])
    return weapon, armor


def stage_skills(cfg: Mapping[str, Any], stage: str) -> dict[str, int]:
    s = _stage(cfg, stage)
    return {"swords": s["skill"], "evasion": s["skill"], "toughness": s["toughness"],
            "medium_armor": s["armor_skill"]}


def stage_attributes(cfg: Mapping[str, Any], stage: str, end: float | None = None) -> dict:
    a = _stage(cfg, stage)["attribute"]
    attrs = dict.fromkeys(("STR", "DEX", "END", "INT", "WIS", "CHA"), a)
    if end is not None:
        attrs["END"] = end
    return attrs


def fighter(cfg: Mapping[str, Any], stage: str, name: str = "[Fighter]", lone_wolf: int = 0):
    """An even fighter for `stage`. With lone_wolf > 0 it has Lone Wolf at that level."""
    skills = stage_skills(cfg, stage)
    if lone_wolf:
        skills["lone_wolf"] = lone_wolf
    weapon, armor = stage_gear(cfg, stage)
    ch = build_character(name, skills, weapon, armor, attributes=stage_attributes(cfg, stage))
    ch.protagonist = bool(lone_wolf)
    return ch


def mirror(cfg: Mapping[str, Any], stage: str, rank: str = "regular",
           end: float | None = None) -> EnemyDef:
    """An enemy with exactly the fighter's build (optionally a different END)."""
    weapon, armor = stage_gear(cfg, stage)
    return EnemyDef(id=f"mirror_{stage}_{rank}", name="[Mirror]", rank=rank, profile="wild",
                    skills=stage_skills(cfg, stage), weapon=weapon, armor=armor,
                    concealment=0, cunning=0, attributes=stage_attributes(cfg, stage, end))


# --- running fights -------------------------------------------------------------------
def focus_fire(b: Battle) -> Action:
    """Every party member basic-attacks the weakest enemy standing."""
    target = min((e for e in b.enemies if e.active), key=lambda e: e.hp)
    return Action("attack", target)


def fight(cfg: Mapping[str, Any], party, foes, rng: random.Random,
          max_turns: int = 5000) -> Battle:
    b = Battle(party, foes, rng=rng, config=cfg)
    for _ in range(max_turns):
        if b.advance() is None:
            return b
        b.act(focus_fire(b))
    raise RuntimeError("fight did not finish")


@dataclass
class Spread:
    mean: float
    median: float
    p10: float
    p90: float
    n: int

    @classmethod
    def of(cls, values: list[float]) -> "Spread":
        if not values:
            return cls(float("nan"), float("nan"), float("nan"), float("nan"), 0)
        v = sorted(values)
        q = lambda f: v[min(len(v) - 1, int(f * len(v)))]
        return cls(statistics.fmean(v), statistics.median(v), q(0.1), q(0.9), len(v))

    def __str__(self) -> str:
        return f"mean {self.mean:.2f}  median {self.median:g}  10-90% {self.p10:g}-{self.p90:g}"


# --- metric 1: hits per side in an even fight -------------------------------------------
def even_fight(cfg: Mapping[str, Any], stage: str, fights: int, rng: random.Random) -> dict:
    """1v1 mirror duels: landed hits needed to put each side down."""
    hits, swings, wins = [], [], 0
    for _ in range(fights):
        b = fight(cfg, [fighter(cfg, stage)], [mirror(cfg, stage)], rng)
        wins += b.outcome == "victory"
        for c in b.combatants:
            if c.down:
                hits.append(c.hits_taken)
    rules = CombatRules.from_config(cfg)
    probe = Battle([fighter(cfg, stage)], [mirror(cfg, stage)], rng=random.Random(0), config=cfg)
    me, foe = probe.party[0], probe.enemies[0]
    p = probe.profile(me, Action("attack", foe))
    return {"stage": stage, "hits_to_down": Spread.of(hits), "party_win_rate": wins / fights,
            "hit_damage": p.damage, "hit_chance": p.hit_chance, "max_hp": me.max_hp,
            "defense": probe.defense(foe), "plain_hits": me.max_hp / p.damage if p.damage else
            float("inf"), "stamina": rules.max_stamina(_stage(cfg, stage)["attribute"],
                                                      _stage(cfg, stage)["attribute"])}


# --- metric 2: stagger timing ------------------------------------------------------------------
def party_of(cfg: Mapping[str, Any], stage: str, size: int = 4) -> list:
    return [fighter(cfg, stage, f"[Fighter {i + 1}]") for i in range(size)]


def stagger_timing(cfg: Mapping[str, Any], stage: str, fights: int, rng: random.Random,
                   attackers: int = 4) -> dict:
    """Landed basic hits until the first Stagger, by a party focus-firing one enemy.

    The enemy is a sturdy dummy (huge HP) so timing is not cut short by the
    kill. `in_4v4` is how often each enemy in a real 4v4 mirror fight gets
    staggered before it falls.
    """
    out = {}
    for rank in RANKS:
        firsts, staggered, total = [], 0, 0
        for _ in range(fights):
            b = Battle(party_of(cfg, stage, attackers),
                       [mirror(cfg, stage, rank, end=10**6)], rng=rng, config=cfg)
            foe = b.enemies[0]
            for _ in range(2000):
                if b.advance() is None or foe.first_stagger_hit is not None:
                    break
                b.act(Action("attack", foe))
            if foe.first_stagger_hit is not None:
                firsts.append(foe.first_stagger_hit)
            real = fight(cfg, party_of(cfg, stage), [mirror(cfg, stage, rank) for _ in range(4)],
                         rng)
            staggered += sum(e.first_stagger_hit is not None for e in real.enemies)
            total += len(real.enemies)
        out[rank] = {"hits_to_stagger": Spread.of(firsts), "never": fights - len(firsts),
                     "in_4v4": staggered / total}
    return out


def stagger_by_notch(cfg: Mapping[str, Any], stage: str, fights: int,
                     rng: random.Random) -> dict[int, dict]:
    """The same timing, if the party's basic attack had each Stagger notch."""
    out = {}
    for notch in range(1, 6):
        power = cfg["combat"]["basic_attacks"]["swords"][0]
        c = with_overrides({"combat.basic_attacks.swords": f"[{power}, {notch}]"}, cfg)
        out[notch] = stagger_timing(c, stage, fights, rng)
    return out


# --- metric 3: Lone Wolf ----------------------------------------------------------------------
def break_even(rates: Mapping[int, float]) -> float:
    """Enemy count (interpolated) at which the win rate falls to 50%."""
    counts = sorted(rates)
    if rates[counts[0]] < 0.5:
        return counts[0] - 0.5 + rates[counts[0]]
    for lo, hi in zip(counts, counts[1:]):
        if rates[lo] >= 0.5 > rates[hi]:
            return lo + (rates[lo] - 0.5) / (rates[lo] - rates[hi])
    return float(counts[-1])  # wins even against the most enemies tried


def worth(cfg: Mapping[str, Any], stage: str, size: int, wolf: int, fights: int,
          rng: random.Random) -> tuple[float, dict[int, float]]:
    """How many even enemies this party beats half the time."""
    rates: dict[int, float] = {}
    for n in range(1, cfg["balance"]["lone_wolf_max_enemies"] + 1):
        wins = 0
        for _ in range(fights):
            party = [fighter(cfg, stage, "[Lead]", lone_wolf=wolf)]
            party += [fighter(cfg, stage, f"[Ally {i}]") for i in range(1, size)]
            wins += fight(cfg, party, [mirror(cfg, stage) for _ in range(n)], rng).outcome \
                == "victory"
        rates[n] = wins / fights
        if rates[n] == 0 and n > size:  # every larger group wins too
            break
    return break_even(rates), rates


def lone_wolf(cfg: Mapping[str, Any], stage: str, fights: int, rng: random.Random) -> dict:
    """Break-even enemy counts for plain parties and Lone Wolf 100 parties.

    A plain party's break-even count is its yardstick: if a solo Lone Wolf
    breaks even where a plain trio does, it is worth three people.
    """
    plain = {k: worth(cfg, stage, k, 0, fights, rng)[0] for k in range(1, 5)}
    wolf = {k: worth(cfg, stage, k, 100, fights, rng)[0] for k in range(1, 4)}
    return {"plain": plain, "lone_wolf_100": wolf,
            "people": {k: people(v, plain) for k, v in wolf.items()}}


def people(value: float, plain: Mapping[int, float]) -> float:
    """Convert a break-even count to 'people', using the plain parties as a ruler."""
    sizes = sorted(plain)
    if value <= plain[sizes[0]]:
        return sizes[0] * value / plain[sizes[0]]
    for lo, hi in zip(sizes, sizes[1:]):
        if plain[lo] <= value <= plain[hi]:
            return lo + (value - plain[lo]) / (plain[hi] - plain[lo])
    top = sizes[-1]  # beyond a full party: extrapolate with the last step
    step = plain[top] - plain[sizes[-2]]
    return top + (value - plain[top]) / step


# --- metric 4: the notch budget ------------------------------------------------------------------
def notch_table(cfg: Mapping[str, Any]) -> list[dict]:
    """Per action-time and per Stamina, relative to a standard 3/3 technique."""
    r = CombatRules.from_config(cfg)
    base_w = r.action_weight("normal", 3, 3)
    base_dmg = r.notch_power(3) / base_w
    base_stag = r.notch_stagger(3) / base_w
    rows = []
    for power in range(1, 6):
        for stagger in range(1, 6):
            w = r.action_weight("normal", power, stagger)
            cost = r.technique_cost(power, stagger)
            rows.append({
                "notches": f"{power}/{stagger}", "total": power + stagger, "weight": w,
                "stamina": cost, "mana": r.spell_cost(power, stagger),
                "damage_per_time": r.notch_power(power) / w / base_dmg,
                "stagger_per_time": r.notch_stagger(stagger) / w / base_stag,
                "damage_per_stamina": r.notch_power(power) / cost,
            })
    return rows


def notch_check(rows: list[dict], budget: int = 6) -> list[str]:
    """Problems: an over-budget move that beats an on-budget move on time AND cost."""
    issues = []
    on_budget = [r for r in rows if r["total"] == budget]
    for r in rows:
        if r["total"] <= budget:
            continue
        for s in on_budget:
            if (r["damage_per_time"] >= s["damage_per_time"]
                    and r["stagger_per_time"] >= s["stagger_per_time"]
                    and r["stamina"] <= s["stamina"]):
                issues.append(f"{r['notches']} dominates {s['notches']}")
    return issues


# --- report --------------------------------------------------------------------------------------
def run(fights: int = 500, seed: int = 1, overrides: Mapping[str, str] | None = None,
        stages=("early", "mid", "late")) -> dict:
    cfg = with_overrides(overrides)
    rng = random.Random(seed)
    return {
        "config": cfg,
        "even": [even_fight(cfg, s, fights, rng) for s in stages],
        "stagger": {s: stagger_timing(cfg, s, max(50, fights // 4), rng) for s in stages},
        "stagger_by_notch": stagger_by_notch(cfg, "mid", max(20, fights // 10), rng),
        "lone_wolf": lone_wolf(cfg, "mid", max(60, fights // 4), rng),
        "notches": notch_table(cfg),
    }


def verdicts(results: dict) -> dict[str, bool]:
    cfg = results["config"]["balance"]
    out = {}
    for e in results["even"]:
        out[f"even fight {e['stage']}: ~5 hits per side"] = (
            cfg["target_hits_low"] <= e["hits_to_down"].mean <= cfg["target_hits_high"])
    lw = results["lone_wolf"]
    solo = lw["people"][1]
    out["Lone Wolf solo a bit above 3 people"] = abs(solo - cfg["lone_wolf_target_people"]) <= \
        cfg["lone_wolf_tolerance"]
    out["full party strongest"] = all(lw["plain"][4] >= v for v in lw["lone_wolf_100"].values())
    out["smaller parties stay viable"] = all(v >= 1.0 for v in lw["lone_wolf_100"].values())
    out["notch budget holds"] = not notch_check(results["notches"])
    for stage, ranks in results["stagger"].items():
        reg, boss = ranks["regular"]["hits_to_stagger"], ranks["boss"]["hits_to_stagger"]
        out[f"stagger {stage}: regular before boss"] = reg.n > 0 and (
            boss.n == 0 or reg.mean < boss.mean)
    return out


def report(results: dict) -> str:
    lines = ["== Even fights (1v1 mirror, basic attacks) =="]
    for e in results["even"]:
        lines.append(f"{e['stage']:>5}: hit {e['hit_damage']:.0f} dmg at {e['hit_chance']:.0f}%, "
                     f"HP {e['max_hp']:.0f}, Def {e['defense']:.1f}, "
                     f"HP/hit {e['plain_hits']:.1f}")
        lines.append(f"       landed hits to go down: {e['hits_to_down']}   "
                     f"(party wins {e['party_win_rate']:.0%})")
    lines.append("\n== Stagger timing (landed basic hits to first Stagger) ==")
    lines.append("(a party of 4 focus-firing; 'in 4v4' = share of enemies staggered before falling)")
    for stage, ranks in results["stagger"].items():
        for rank, s in ranks.items():
            lines.append(f"{stage:>5} {rank:<7}: {s['hits_to_stagger']}  never: {s['never']}  "
                         f"in 4v4: {s['in_4v4']:.0%}")
    lines.append("mid stage, if the basic attack had each Stagger notch "
                 "(landed hits to stagger / staggered before falling in 4v4):")
    for notch, ranks in results["stagger_by_notch"].items():
        lines.append(f"  notch {notch}: " + "   ".join(
            f"{rank} {v['hits_to_stagger'].mean:5.1f} / {v['in_4v4']:4.0%}"
            for rank, v in ranks.items()))
    lw = results["lone_wolf"]
    lines.append("\n== Lone Wolf (mid stage): even enemies beaten half the time ==")
    lines.append("plain party size:  " + "  ".join(f"{k}: {v:.2f}" for k, v in lw["plain"].items()))
    lines.append("with Lone Wolf 100:" + "  ".join(f"{k}: {v:.2f}" for k, v in
                                                   lw["lone_wolf_100"].items()))
    lines.append("worth in people:   " + "  ".join(f"{k}: {v:.2f}" for k, v in
                                                   lw["people"].items())
                 + "   (doc: solo ~3, duo ~3.3, trio ~3.7)")
    lines.append("\n== Notch budget (relative to a 3/3 technique) ==")
    lines.append("notches  weight  SP   MP    dmg/time  stagger/time")
    for r in results["notches"]:
        if r["total"] >= 5:
            lines.append(f"  {r['notches']}    {r['weight']:.1f}   {r['stamina']:>4.0f} "
                         f"{r['mana']:>5.1f}   {r['damage_per_time']:>6.2f}    "
                         f"{r['stagger_per_time']:>6.2f}")
    issues = notch_check(results["notches"])
    lines.append("issues: " + ("; ".join(issues) if issues else "none"))
    lines.append("\n== Targets ==")
    for name, ok in verdicts(results).items():
        lines.append(f"  [{'PASS' if ok else 'MISS'}] {name}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fights", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    a = ap.parse_args()
    overrides = dict(s.split("=", 1) for s in a.set)
    print(report(run(a.fights, a.seed, overrides)))


if __name__ == "__main__":
    main()
