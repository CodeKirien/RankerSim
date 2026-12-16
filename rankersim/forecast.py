"""Phase 1: forecasts, Analysis uncertainty ranges, and terminal boxes.

A forecast is built from a resolution Assessment, so it always shows the true
odds. What Analysis changes is only how precisely the player sees them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from .config import default_config
from .resolution import Assessment


def _cfg(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return (config or default_config())["forecast"]


def uncertainty(analysis: float, config: Mapping[str, Any] | None = None) -> float:
    """U = max(0, 25 - Analysis / 4). Exact numbers at Analysis 100."""
    c = _cfg(config)
    return max(0.0, c["uncertainty_base"] - analysis / c["uncertainty_analysis_divisor"])


def chance_range(chance: float, u: float) -> tuple[float, float]:
    """True chance +/- U points, clamped to 0-100."""
    return max(0.0, chance - u), min(100.0, chance + u)


def value_range(value: float, u: float) -> tuple[float, float]:
    """A value such as damage, +/- U percent."""
    return value * (1 - u / 100.0), value * (1 + u / 100.0)


def _round(x: float) -> int:
    return int(math.floor(x + 0.5))


def format_percent(p: float) -> str:
    """Honest rounding: never show 0% or 100% unless it truly is."""
    if p <= 0:
        return "0%"
    if p >= 100:
        return "100%"
    if p < 1:
        return "<1%"
    if p > 99:
        return ">99%"
    return f"{_round(p)}%"


def format_chance(p: float, u: float = 0.0, hidden: bool = False) -> str:
    if hidden:
        return "??%"
    if u <= 0:
        return format_percent(p)
    lo, hi = chance_range(p, u)
    return f"{_round(lo)}–{_round(hi)}%"


def format_value(v: float, u: float = 0.0) -> str:
    if u <= 0:
        return str(_round(v))
    lo, hi = value_range(v, u)
    return f"{_round(lo)}–{_round(hi)}"


def render_box(title: str, lines: list[str], width: int | None = None,
               config: Mapping[str, Any] | None = None) -> list[str]:
    """A terminal box `width` characters wide with the title in the top border."""
    w = width or _cfg(config)["box_width"]
    inner = w - 4  # "│ " + content + " │"
    head = f"─ {title} "[: w - 2]
    out = ["┌" + head + "─" * (w - 2 - len(head)) + "┐"]
    for line in lines:
        line = line if len(line) <= inner else line[: inner - 1] + "…"
        out.append("│ " + line.ljust(inner) + " │")
    out.append("└" + "─" * (w - 2) + "┘")
    return out


@dataclass(frozen=True)
class Forecast:
    """A non-combat forecast: SUCCESS, optional QUALITY and CRIT, ON FAIL."""

    title: str
    assessment: Assessment
    target: str = ""
    on_fail: list[str] = field(default_factory=list)
    graded: bool = False  # show expected quality (potions, discounts...)
    show_crit: bool = False
    hidden: bool = False  # unfamiliar task: SUCCESS ??%
    uncertainty: float = 0.0

    @property
    def skipped(self) -> bool:
        """100% actions skip the forecast and simply succeed."""
        return self.assessment.automatic

    def lines(self) -> list[str]:
        a = self.assessment
        out = [self.target] if self.target else []
        out.append(f"SUCCESS {format_chance(a.true_chance, self.uncertainty, self.hidden)}")
        if self.graded and not self.hidden:
            out.append(f"QUALITY {a.quality.value}")
        if self.show_crit and not self.hidden:
            out.append(f"CRIT    {format_percent(a.crit_success_rate)}")
        if self.on_fail:
            out.append("ON FAIL " + " · ".join(self.on_fail))
        return out

    def render(self, config: Mapping[str, Any] | None = None) -> str:
        return "\n".join(render_box(self.title.upper(), self.lines(), config=config))
