"""Text rendering for combat: forecasts, status lines, and the turn queue."""

from __future__ import annotations

from ..forecast import format_chance, format_percent, format_value, render_box, uncertainty
from .battle import ENEMY, Action, Battle, Combatant


def notches(n: int) -> str:
    return "●" * n + "○" * (5 - n)


def band(fraction: float, words=("Low", "Mid", "High")) -> str:
    return words[0] if fraction < 1 / 3 else words[1] if fraction < 2 / 3 else words[2]


def forecast_lines(b: Battle, actor: Combatant, action: Action) -> tuple[str, list[str]]:
    """The forecast shows only what this action can do, never the enemy's move."""
    p = b.profile(actor, action)
    t = action.target
    title = f"FORECAST: {p.name}" + (f" → {t.name}" if t else "")
    exact = t is None or t.side != ENEMY or b.scanned(t)
    u = 0.0 if exact else uncertainty(actor.level("analysis"))
    off = (lambda stat: t.offsets.get(stat)) if (t and t.offsets) else (lambda stat: 0.5)
    lines: list[str] = []
    if p.kind in ("physical", "spell"):
        lines.append(f"DMG {format_value(p.damage, u, off('damage'))}   "
                     f"HIT {format_chance(p.hit_chance, u, offset=off('hit'))}")
        stagger = f"+{round(p.stagger_amount)}" if exact and t.side == ENEMY else (
            "+?" if t.side == ENEMY else "—")
        lines.append(f"CRIT {format_percent(p.crit)}   STAGGER {stagger}")
        lines.append(f"POWER {notches(p.power)} STAGGER {notches(p.stagger)}")
        if exact and p.element_mult != 1.0:
            word = "WEAKNESS" if p.element_mult > 1 else "RESISTED" if p.element_mult else "IMMUNE"
            lines.append(f"{word} ×{p.element_mult:g} ({p.element})")
        if p.status:
            lines.append(f"STATUS {p.status.title()} "
                         f"{format_chance(p.status_chance, u, offset=off('status'))}")
        if p.block_chance:
            lines.append(f"BLOCK {format_percent(p.block_chance)} (shield)")
        if p.follow is not None:
            f = p.follow
            lines.append(f"+ OFF-HAND DMG {format_value(f.damage, u, off('damage'))}   "
                         f"HIT {format_chance(f.hit_chance, u, offset=off('hit'))}")
    elif p.kind == "cure":
        lines.append("CURES " + ", ".join(s.title() for s in p.cures if s in t.statuses))
    elif p.kind == "heal":
        lines.append(f"HEAL {round(p.heal)}")
    elif p.kind == "revive":
        lines.append(f"REVIVE with {round(p.heal)} HP")
    elif p.kind in ("libra", "check"):
        lines.append(f"SUCCESS {format_percent(p.hit_chance)}")
        lines.append("ON FAIL turn spent")
    elif p.kind == "item":
        lines.append("Always works")
    cost = []
    if p.cost_stamina:
        cost.append(f"{round(p.cost_stamina)} SP")
    if p.cost_mana:
        cost.append(f"{round(p.cost_mana)} MP")
    if cost:
        lines.append("COST " + " ".join(cost))
    return title, lines


def render_forecast(b: Battle, actor: Combatant, action: Action) -> str:
    title, lines = forecast_lines(b, actor, action)
    return "\n".join(render_box(title, lines))


def status_line(b: Battle, c: Combatant) -> str:
    flags = [s.upper() for s in c.statuses]
    if c.side == ENEMY:
        if c.fled:
            return f"{c.name}: fled"
        if c.down:
            return f"{c.name}: defeated"
        if b.scanned(c):
            hp = f"HP {round(c.hp)}/{round(c.max_hp)}"
            bar = f"STAGGER {round(c.stagger)}/{round(c.stagger_max)}"
        else:
            hp = band(c.hp_fraction, ("Critical", "Wounded", "Healthy"))
            bar = f"STAGGER {band(c.stagger / c.stagger_max)}"
        flags += ["STAGGERED"] * c.staggered + ["PRESSURED"] * c.pressured
        return f"{c.name}: {hp}  {bar}  {' '.join(flags)}".rstrip()
    if c.down:
        return f"{c.name}: DOWN"
    return (f"{c.name}: HP {round(c.hp)}/{round(c.max_hp)}  SP {round(c.stamina)}/"
            f"{round(c.max_stamina)}  MP {round(c.mana)}/{round(c.max_mana)}  "
            f"{' '.join(flags)}").rstrip()


def queue_line(b: Battle, n: int = 6) -> str:
    return "NEXT: " + " → ".join(c.name for c in b.queue_preview(n))
