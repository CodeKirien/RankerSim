"""The whole game in one object, so it can be saved and loaded."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from ..character import Character, character_from_dict, character_to_dict
from ..combat.data import build_companion, companion_defs, sample_party
from ..config import default_config

WORLD, GATE, PORTAL, BASE = "world", "gate", "portal", "base"


@dataclass
class PortalProgress:
    checkpoint: int = 0  # deepest floor index you may start from
    completed: bool = False  # boss beaten and core taken; the portal closes


@dataclass
class RentState:
    """Rent is charged on the 1st and paid in full or not at all."""

    owed: int = 0
    unpaid_months: int = 0  # charges not yet paid
    late_fee_month: str | None = None  # "YYYY-MM" whose late fee was added
    eviction_on: str | None = None  # ISO date the party must move out
    housed: bool = True


@dataclass
class BondState:
    """One companion's bond. The rank comes from points (see game/bonds.py),
    never above the ceiling; offenses lower the ceiling for good."""

    points: int = 0
    ceiling: int = 10
    offenses: list[str] = field(default_factory=list)
    rewards_done: list[int] = field(default_factory=list)  # ranks already rewarded
    # Reserved for relationships (Layer 7 leaves them to the story):
    terms: str | None = None  # e.g. "exclusive" or "open"
    flags: list[str] = field(default_factory=list)


@dataclass
class BiomeState:
    """An anchored area in the base. Stocks are fractional so slow regrowth
    still adds up; only whole units can be fought or gathered."""

    growth: int = 0
    encounters: float = 0.0
    nodes: dict[str, float] = field(default_factory=dict)


@dataclass
class GameState:
    party: list[Character]  # who is in the party now, protagonist first
    inventory: Counter = field(default_factory=Counter)
    money: int = 0
    bestiary: set[tuple[str, int]] = field(default_factory=set)
    scan_depth: dict[tuple[str, int], int] = field(default_factory=dict)  # Scan level per type
    portals: dict[str, PortalProgress] = field(default_factory=dict)
    opened: list[str] = field(default_factory=list)  # portals that have gone live
    flags: set[str] = field(default_factory=set)
    # Where the party is: world, at a portal's gate, or inside one.
    location: dict[str, Any] = field(default_factory=lambda: {"where": WORLD})
    in_cutscene: bool = False  # story scenes and missions block saving
    # Calendar: a real date and the current slot (0 Morning .. 3 Night; 4 = the
    # day's slots are used up and only sleeping is left).
    date: str = "2026-04-06"
    slot: int = 0
    portal_today: bool = False  # one portal entry (or rank trial) per day
    rank: str = "E"
    rent: RentState = field(default_factory=RentState)
    bench: list[Character] = field(default_factory=list)  # recruited, not in the party
    bonds: dict[str, BondState] = field(default_factory=dict)  # by companion id
    base: dict[str, BiomeState] = field(default_factory=dict)  # anchored biomes by id

    @classmethod
    def new(cls) -> "GameState":
        party, inventory = sample_party()
        cfg = default_config()
        state = cls(party=party, inventory=Counter(inventory),
                    money=cfg["economy"]["starting_money"], date=cfg["calendar"]["start_date"])
        for d in companion_defs():
            if d.get("starts_recruited"):
                if not d.get("starts_in_party"):
                    state.bench.append(build_companion(d))
                state.bonds[d["id"]] = BondState(ceiling=d.get("ceiling", 10))
        return state

    @property
    def roster(self) -> list[Character]:
        """Everyone recruited: the party, then the bench."""
        return self.party + self.bench

    def companion(self, companion_id: str) -> Character:
        for ch in self.roster:
            if ch.companion_id == companion_id:
                return ch
        raise KeyError(f"{companion_id} has not been recruited")

    @property
    def protagonist(self) -> Character:
        return next(c for c in self.party if c.protagonist)

    def progress(self, portal_id: str) -> PortalProgress:
        return self.portals.setdefault(portal_id, PortalProgress())

    def to_dict(self) -> dict[str, Any]:
        return {
            "party": [character_to_dict(c) for c in self.party],
            "inventory": dict(self.inventory),
            "money": self.money,
            "bestiary": sorted([list(k) for k in self.bestiary]),
            "scan_depth": sorted([[k[0], k[1], v] for k, v in self.scan_depth.items()]),
            "portals": {k: {"checkpoint": v.checkpoint, "completed": v.completed}
                        for k, v in self.portals.items()},
            "opened": list(self.opened),
            "flags": sorted(self.flags),
            "location": dict(self.location),
            "in_cutscene": self.in_cutscene,
            "date": self.date,
            "slot": self.slot,
            "portal_today": self.portal_today,
            "rank": self.rank,
            "rent": asdict(self.rent),
            "bench": [character_to_dict(c) for c in self.bench],
            "bonds": {k: asdict(v) for k, v in self.bonds.items()},
            "base": {k: asdict(v) for k, v in self.base.items()},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GameState":
        return cls(
            party=[character_from_dict(c) for c in d["party"]],
            inventory=Counter(d["inventory"]),
            money=d["money"],
            bestiary={tuple(k) for k in d["bestiary"]},
            scan_depth={(e[0], e[1]): e[2] for e in d.get("scan_depth", [])},
            portals={k: PortalProgress(**v) for k, v in d["portals"].items()},
            opened=list(d["opened"]),
            flags=set(d["flags"]),
            location=dict(d["location"]),
            in_cutscene=d["in_cutscene"],
            date=d["date"],
            slot=d["slot"],
            portal_today=d["portal_today"],
            rank=d["rank"],
            rent=RentState(**d["rent"]),
            bench=[character_from_dict(c) for c in d["bench"]],
            bonds={k: BondState(**v) for k, v in d["bonds"].items()},
            base={k: BiomeState(**v) for k, v in d["base"].items()},
        )
