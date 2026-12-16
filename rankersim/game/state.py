"""The whole game in one object, so it can be saved and loaded."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..character import Character, character_from_dict, character_to_dict
from ..combat.data import sample_party

WORLD, GATE, PORTAL = "world", "gate", "portal"


@dataclass
class PortalProgress:
    checkpoint: int = 0  # deepest floor index you may start from
    completed: bool = False  # boss beaten and core taken; the portal closes


@dataclass
class GameState:
    party: list[Character]
    inventory: Counter = field(default_factory=Counter)
    money: int = 0
    bestiary: set[tuple[str, int]] = field(default_factory=set)
    portals: dict[str, PortalProgress] = field(default_factory=dict)
    opened: list[str] = field(default_factory=list)  # portals that have gone live
    flags: set[str] = field(default_factory=set)
    # Where the party is: world, at a portal's gate, or inside one.
    location: dict[str, Any] = field(default_factory=lambda: {"where": WORLD})
    in_cutscene: bool = False  # story scenes and missions block saving

    @classmethod
    def new(cls) -> "GameState":
        party, inventory = sample_party()
        return cls(party=party, inventory=Counter(inventory))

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
            "portals": {k: {"checkpoint": v.checkpoint, "completed": v.completed}
                        for k, v in self.portals.items()},
            "opened": list(self.opened),
            "flags": sorted(self.flags),
            "location": dict(self.location),
            "in_cutscene": self.in_cutscene,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GameState":
        return cls(
            party=[character_from_dict(c) for c in d["party"]],
            inventory=Counter(d["inventory"]),
            money=d["money"],
            bestiary={tuple(k) for k in d["bestiary"]},
            portals={k: PortalProgress(**v) for k, v in d["portals"].items()},
            opened=list(d["opened"]),
            flags=set(d["flags"]),
            location=dict(d["location"]),
            in_cutscene=d["in_cutscene"],
        )
