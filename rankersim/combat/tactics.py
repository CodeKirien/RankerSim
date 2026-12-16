"""Companion tactics: optional settings that let a companion pick its own
actions (the player still controls anyone set to manual).

    assault   the best expected damage against whoever is closest to falling,
              using any technique or spell it can afford
    support   revive, then heal the most hurt ally (below half HP), then cure;
              otherwise attack like Assault but only with free actions
    conserve  free actions only (basic attacks); spends Mana and items only to
              revive someone
"""

from __future__ import annotations

import random

from .battle import ENEMY, Action, Battle, Combatant
from .data import items, moves

HEAL_BELOW = 0.5


def _value(b: Battle, actor: Combatant, o: Action) -> float:
    """Expected damage as a share of the target's remaining HP."""
    p = b.profile(actor, o)
    return p.damage * p.hit_chance / 100 / max(1.0, o.target.hp)


def _free(b: Battle, actor: Combatant, o: Action) -> bool:
    p = b.profile(actor, o)
    return not (p.cost_stamina or p.cost_mana) and o.kind != "throw"


def _attacks(b: Battle, actor: Combatant, opts: list[Action], free_only: bool) -> list[Action]:
    out = [o for o in opts if o.kind in ("attack", "move", "bash", "throw")
           and o.target is not None and o.target.side == ENEMY
           and (o.kind != "move" or moves()[o.move].offensive)]
    if free_only:
        out = [o for o in out if _free(b, actor, o)]
    return out


def _revives(opts: list[Action], spells_only: bool = False) -> list[Action]:
    out = [o for o in opts if o.kind == "move" and moves()[o.move].kind == "revive"]
    if not spells_only:
        out += [o for o in opts if o.kind == "item" and items()[o.item].revive]
    return out


def choose(b: Battle, actor: Combatant, tactic: str,
           rng: random.Random | None = None) -> Action:
    opts = b.options(actor)
    if tactic in ("support", "conserve"):
        revive = _revives(opts, spells_only=False)
        if revive:
            return revive[0]
    if tactic == "support":
        heals = [o for o in opts if o.kind == "move" and moves()[o.move].kind == "heal"
                 and o.target.hp_fraction < HEAL_BELOW]
        if heals:
            return min(heals, key=lambda o: (o.target.hp_fraction, -b.profile(actor, o).heal))
        cures = [o for o in opts if o.kind == "move" and moves()[o.move].kind == "cure"]
        cures += [o for o in opts if o.kind == "item" and items()[o.item].cure]
        if cures:
            return cures[0]
    attacks = _attacks(b, actor, opts, free_only=tactic != "assault")
    if not attacks:
        attacks = _attacks(b, actor, opts, free_only=False) or opts
    return max(attacks, key=lambda o: _value(b, actor, o) if o.target is not None
               and o.target.side == ENEMY else -1.0)
