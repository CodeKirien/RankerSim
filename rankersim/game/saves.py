"""Ten manual save slots, one arc checkpoint per arc, and versioned saves.

Every save records SAVE_VERSION. Loading an older save runs it through
MIGRATIONS one version at a time, so old saves keep working after updates.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..config import default_config
from .state import BASE, GATE, PORTAL, WORLD, GameState

SAVE_VERSION = 5


def _v0_to_v1(state: dict[str, Any]) -> dict[str, Any]:
    """v0 (pre-release) called money "gold" and had no bestiary."""
    state = dict(state)
    state["money"] = state.pop("gold", 0)
    state.setdefault("bestiary", [])
    return state


def _v1_to_v2(state: dict[str, Any]) -> dict[str, Any]:
    """v1 (Phase 5) had no calendar, rank, or rent: start them fresh."""
    state = dict(state)
    state.setdefault("date", default_config()["calendar"]["start_date"])
    state.setdefault("slot", 0)
    state.setdefault("portal_today", False)
    state.setdefault("rank", "E")
    state.setdefault("rent", {"owed": 0, "unpaid_months": 0, "late_fee_month": None,
                              "eviction_on": None, "housed": True})
    return state


def _v2_to_v3(state: dict[str, Any]) -> dict[str, Any]:
    """v2 (Phase 6) had no companions: party members other than the
    protagonist become companions (matched to companions.json by name)."""
    from ..combat.data import companion_defs

    state = dict(state)
    by_name = {d["name"]: d for d in companion_defs()}
    bonds = {}
    party = []
    for c in state["party"]:
        c = {**c, "tactic": c.get("tactic", "manual")}
        if not c.get("protagonist") and c["name"] in by_name:
            d = by_name[c["name"]]
            c["companion_id"] = d["id"]
            bonds[d["id"]] = {"points": 0, "ceiling": d.get("ceiling", 10), "offenses": [],
                              "rewards_done": [], "terms": None, "flags": []}
        party.append(c)
    state["party"] = party
    state.setdefault("bench", [])
    state.setdefault("bonds", bonds)
    return state


def _v3_to_v4(state: dict[str, Any]) -> dict[str, Any]:
    """v3 (Phase 7) had no base."""
    state = dict(state)
    state.setdefault("base", {})
    return state


def _v4_to_v5(state: dict[str, Any]) -> dict[str, Any]:
    """v4 called the Scan skill "Libra" and kept no scan depth (old scans
    count as level 1)."""
    def rename(c: dict[str, Any]) -> dict[str, Any]:
        c = dict(c)
        c["skills"] = {("scan" if k == "libra" else k): v for k, v in c["skills"].items()}
        c["tag_counts"] = [["scan" if t == "libra" else t, s, n] for t, s, n in c["tag_counts"]]
        return c

    state = dict(state)
    state["party"] = [rename(c) for c in state["party"]]
    state["bench"] = [rename(c) for c in state.get("bench", [])]
    state.setdefault("scan_depth", [])
    return state


MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    0: _v0_to_v1, 1: _v1_to_v2, 2: _v2_to_v3, 3: _v3_to_v4, 4: _v4_to_v5}


def migrate(version: int, state: dict[str, Any]) -> dict[str, Any]:
    if version > SAVE_VERSION:
        raise ValueError(f"save is from a newer version ({version}) of the game")
    while version < SAVE_VERSION:
        state = MIGRATIONS[version](state)
        version += 1
    return state


def default_save_dir() -> Path:
    return Path(os.environ.get("RANKERSIM_SAVE_DIR", Path.home() / ".rankersim" / "saves"))


def can_save(state: GameState, safe_room: bool = False) -> bool:
    """Anywhere in the world except story scenes; in portals only in safe rooms
    or right before going in (at the gate); in the base only at a biome's hub
    (between fights and gathering)."""
    where = state.location["where"]
    if state.in_cutscene:
        return False
    if where in (WORLD, GATE):
        return True
    return where in (PORTAL, BASE) and safe_room


class SaveManager:
    def __init__(self, directory: Path | str | None = None, slots: int | None = None):
        self.dir = Path(directory) if directory else default_save_dir()
        self.slots = slots or default_config()["saves"]["manual_slots"]

    def _slot_path(self, n: int) -> Path:
        if not 1 <= n <= self.slots:
            raise ValueError(f"slot must be 1-{self.slots}")
        return self.dir / f"slot_{n:02d}.json"

    def _checkpoint_path(self, arc: str) -> Path:
        return self.dir / "checkpoints" / f"{arc}.json"

    def _write(self, path: Path, state: GameState, label: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": SAVE_VERSION, "label": label,
                "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "state": state.to_dict()}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)  # never leave a half-written save

    def _read(self, path: Path) -> GameState:
        data = json.loads(path.read_text(encoding="utf-8"))
        return GameState.from_dict(migrate(data.get("version", 0), data["state"]))

    def _meta(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return {"label": data.get("label", ""), "saved_at": data.get("saved_at", ""),
                "version": data.get("version", 0)}

    # --- manual slots -----------------------------------------------------------------
    def save(self, n: int, state: GameState, label: str = "", safe_room: bool = False) -> None:
        if not can_save(state, safe_room):
            raise PermissionError("you can't save here")
        self._write(self._slot_path(n), state, label)

    def load(self, n: int) -> GameState:
        return self._read(self._slot_path(n))

    def list_slots(self) -> list[tuple[int, dict[str, Any] | None]]:
        return [(n, self._meta(self._slot_path(n))) for n in range(1, self.slots + 1)]

    # --- arc checkpoints -----------------------------------------------------------------
    def save_checkpoint(self, arc: str, state: GameState) -> None:
        """Automatic, on the day a new story portal goes live. One per arc."""
        self._write(self._checkpoint_path(arc), state, f"Arc checkpoint: {arc}")

    def load_checkpoint(self, arc: str) -> GameState:
        return self._read(self._checkpoint_path(arc))

    def list_checkpoints(self) -> list[tuple[str, dict[str, Any]]]:
        folder = self.dir / "checkpoints"
        if not folder.exists():
            return []
        return [(p.stem, self._meta(p)) for p in sorted(folder.glob("*.json"))]

    def anything_to_load(self) -> bool:
        return any(m for _, m in self.list_slots()) or bool(self.list_checkpoints())
