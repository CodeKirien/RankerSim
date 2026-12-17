"""A numbered-menu battle you can play in the terminal.

    python -m rankersim.combat.cli            # party vs goblins
    python -m rankersim.combat.cli --boss     # party vs the ogre
    python -m rankersim.combat.cli --auto     # watch the party fight itself
"""

from __future__ import annotations

import argparse
import random
from typing import Callable

from . import tactics
from .battle import Action, Battle
from .data import sample_party
from .view import queue_line, render_forecast, status_line

ENCOUNTERS = {"goblins": ["goblin", "goblin", "goblin_shaman", "hobgoblin"], "boss": ["ogre"]}


def auto_choice(b: Battle, opts: list[Action], rng: random.Random) -> Action:
    """A simple party policy: revive, heal the wounded, else hit the weakest foe."""
    actor = b.current
    revive = [o for o in opts if o.kind == "move" and o.move == "raise"]
    if revive:
        return revive[0]
    hurt = [o for o in opts if o.kind == "move" and o.move == "mend" and o.target.hp_fraction < 0.4]
    if hurt:
        return min(hurt, key=lambda o: o.target.hp_fraction)
    attacks = [o for o in opts if o.kind in ("attack", "move") and o.target.side == "enemy"]
    return max(attacks, key=lambda o: b.profile(actor, o).damage
               * b.profile(actor, o).hit_chance / max(1.0, o.target.hp))


def run_battle(b: Battle, auto: bool = False, rng: random.Random | None = None,
               read: Callable[[str], str] = input,
               write: Callable[[str], None] = print,
               menu: Callable[[str, list[str]], int] | None = None,
               forecast: Callable | None = None) -> str:
    """Drive one battle with numbered menus (or the auto policy) to its end.

    With `menu` (title, options -> 0-based choice), choices go through it
    instead of `read`, and the status lines are left to the interface (the
    browser version draws them in its sidebar). With `forecast` (battle,
    actor, action), the interface shows the forecast instead of the text box."""
    rng = rng or random.Random()
    shown = 0
    while True:
        actor = b.advance()
        for line in b.log[shown:]:
            write(line)
        shown = len(b.log)
        if actor is None:
            break
        if menu is None:
            write("")
            for c in b.party + b.enemies:
                write("  " + status_line(b, c))
            write(queue_line(b))
        opts = b.options(actor)
        if auto:
            choice = auto_choice(b, opts, rng)
            write(f"{actor.name}: {choice.label()}")
            b.act(choice)
            continue
        if actor.ch.tactic != "manual":  # the companion acts on its own
            choice = tactics.choose(b, actor, actor.ch.tactic, rng)
            write(f"{actor.name} ({actor.ch.tactic.title()}): {choice.label()}")
            b.act(choice)
            continue
        if menu is not None:
            # Two steps: the action, then (if there's a choice) its target.
            groups: dict[str, list[Action]] = {}
            for o in opts:
                groups.setdefault(o.label().split(" → ")[0], []).append(o)
            verbs = list(groups)
            while True:
                group = groups[verbs[menu(f"{actor.name}'s turn.", verbs)]]
                o = group[0]
                if len(group) > 1:
                    t = menu("On whom?", [x.target.name for x in group] + ["Back"])
                    if t == len(group):
                        continue
                    o = group[t]
                if forecast is not None:
                    forecast(b, actor, o)
                else:
                    write(render_forecast(b, actor, o))
                if menu("Commit?", ["Commit", "Back"]) == 0:
                    write(f"{actor.name}: {o.label()}")
                    b.act(o)
                    break
            continue
        write(f"\n{actor.name}'s turn.")
        for i, o in enumerate(opts, 1):
            write(f"  {i:>2}. {o.label()}")
        while True:
            raw = read("Choose an action: ").strip()
            if raw.isdigit() and 1 <= int(raw) <= len(opts):
                o = opts[int(raw) - 1]
                write(render_forecast(b, actor, o))
                if read("Commit? [y/n] ").strip().lower().startswith("y"):
                    b.act(o)
                    break
            else:
                write("Pick a number from the list.")
    return b.outcome


def play(encounter: str = "goblins", auto: bool = False, seed: int | None = None,
         read: Callable[[str], str] = input, write: Callable[[str], None] = print) -> str:
    rng = random.Random(seed)
    party, inventory = sample_party()
    b = Battle(party, ENCOUNTERS[encounter], inventory, rng=rng, ambush="roll")
    return run_battle(b, auto, rng, read, write)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--boss", action="store_true")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    play("boss" if a.boss else "goblins", a.auto, a.seed)


if __name__ == "__main__":
    main()
