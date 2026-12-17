"""The playable game (so far): a town on a calendar, one portal, and saves.

    python -m rankersim            # play
    python -m rankersim --auto     # battles fight themselves (menus still yours)

All story text is placeholder.
"""

from __future__ import annotations

import argparse
import random
from typing import Callable

from ..combat.battle import party_pools
from ..combat.cli import run_battle
from ..combat.data import items, resolve_item
from . import base, bonds, clock, town
from .expedition import Expedition, open_portal, portals, use_item
from .saves import SaveManager, can_save
from .state import BASE, GATE, PORTAL, WORLD, GameState

STARTING_PORTAL = "e_rank_portal"
ROOM_NAMES = {"fight": "Fight", "treasure": "Treasure", "safe": "Safe room", "boss": "Boss"}


class Quit(Exception):
    """Leave the game."""


class Game:
    def __init__(self, saves: SaveManager | None = None, auto: bool = False,
                 seed: int | None = None, read: Callable[[str], str] = input,
                 write: Callable[[str], None] = print):
        self.saves = saves or SaveManager()
        self.auto = auto
        self.rng = random.Random(seed)
        self.read, self.write = read, write
        self.state: GameState | None = None
        self.expedition: Expedition | None = None
        self.base_ex: base.BaseExpedition | None = None

    # --- helpers --------------------------------------------------------------------
    def fight(self, battle) -> str:
        """Drive a battle to its end (the browser version also shows it)."""
        return run_battle(battle, self.auto, self.rng, self.read, self.write)

    def menu(self, title: str, options: list[str]) -> int:
        """Numbered menu; returns the 0-based choice."""
        self.write(f"\n{title}")
        for i, o in enumerate(options, 1):
            self.write(f"  {i}. {o}")
        while True:
            raw = self.read("> ").strip()
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return int(raw) - 1
            self.write("Pick a number from the list.")

    def hub_menu(self, title: str, options: list[str]) -> int:
        """A place's main menu (town, gate, room, base). The browser shows these
        as the main buttons and everything else as pop-ups."""
        return self.menu(title, options)

    def title_menu(self, title: str, options: list[str]) -> int:
        return self.menu(title, options)

    def sleep(self) -> None:
        for line in clock.sleep(self.state):
            self.write(line)

    def party_status(self) -> None:
        for ch in self.state.party:
            max_hp, max_mana = party_pools(ch, len(self.state.party))
            hp = max_hp if ch.hp is None else ch.hp
            mana = max_mana if ch.mana is None else ch.mana
            down = "  DOWN" if ch.down else ""
            cond = "".join(f"  {c.upper()}" + (f" ({n})" if n > 0 else "")
                           for c, n in ch.conditions.items())
            self.write(f"  {ch.name}: HP {round(hp)}/{round(max_hp)}  "
                       f"MP {round(mana)}/{round(max_mana)}{down}{cond}")
            gear = [getattr(resolve_item(ch.equipment.get(slot)), "name", None)
                    for slot in ("weapon", "offhand", "armor")]
            self.write("      Gear: " + (", ".join(g for g in gear if g) or "none"))
            top = sorted(ch.main_list(), key=lambda s: -s.level)[:5]
            self.write("      " + ", ".join(f"{ch.definition(s.id).name} {s.level}"
                                            for s in top))
        self.write(f"  Money: {self.state.money}")

    def item_menu(self) -> None:
        usable = [i for i, n in self.state.inventory.items()
                  if n > 0 and items()[i].slot == "consumable"]
        others = {i: n for i, n in self.state.inventory.items()
                  if n > 0 and items()[i].slot != "consumable"}
        if others:
            self.write("  Carrying: " + ", ".join(f"{items()[i].name} x{n}"
                                                  for i, n in others.items()))
        if not usable:
            self.write("  No usable items.")
            return
        choice = self.menu("Use which item?", [f"{items()[i].name} x{self.state.inventory[i]}"
                                               for i in usable] + ["Back"])
        if choice == len(usable):
            return
        who = self.menu("On whom?", [c.name for c in self.state.party] + ["Back"])
        if who == len(self.state.party):
            return
        try:
            self.write(use_item(self.state, usable[choice], who))
        except ValueError as e:
            self.write(str(e))

    def save_menu(self, safe_room: bool = False) -> None:
        if not can_save(self.state, safe_room):
            self.write("You can't save here.")
            return
        slots = self.saves.list_slots()
        labels = [f"Slot {n}: " + (f"{m['label']} ({m['saved_at']})" if m else "empty")
                  for n, m in slots]
        choice = self.menu("Save to which slot?", labels + ["Back"])
        if choice == len(slots):
            return
        self.saves.save(choice + 1, self.state, label=self.where(), safe_room=safe_room)
        self.write("Saved.")

    def load_menu(self) -> bool:
        """Offer manual slots and arc checkpoints. Returns True if a save loaded."""
        options = [(f"Slot {n}: {m['label']} ({m['saved_at']})", ("slot", n))
                   for n, m in self.saves.list_slots() if m]
        options += [(f"{m['label']} ({m['saved_at']})", ("checkpoint", arc))
                    for arc, m in self.saves.list_checkpoints()]
        if not options:
            self.write("No saves yet.")
            return False
        choice = self.menu("Load which save?", [o[0] for o in options] + ["Back"])
        if choice == len(options):
            return False
        kind, key = options[choice][1]
        self.state = (self.saves.load(key) if kind == "slot"
                      else self.saves.load_checkpoint(key))
        self.expedition = (Expedition(self.state, self.rng)
                           if self.state.location["where"] == PORTAL else None)
        self.base_ex = None
        self.write("Loaded.")
        return True

    def where(self) -> str:
        loc = self.state.location
        if loc["where"] == PORTAL:
            return f"{portals()[loc['portal']].name}, floor {loc['floor'] + 1}"
        if loc["where"] == GATE:
            return f"Gate of {portals()[loc['portal']].name}"
        if loc["where"] == BASE:
            return f"Base: {base.biome_defs()[loc['biome']]['name']}"
        return "[Placeholder city]"

    def header(self) -> str:
        s = self.state
        owed = f"  |  Rent owed {s.rent.owed}" if s.rent.owed else ""
        home = "" if s.rent.housed else "  |  No home"
        return (f"{self.where()}  —  {clock.describe(s)}  |  Money {s.money}  |  "
                f"Rank {s.rank}{owed}{home}")

    def attempt(self, fn, *args, **kw):
        """Run a town action; show its refusal instead of crashing."""
        try:
            return fn(*args, **kw)
        except ValueError as e:
            self.write(f"Can't: {e}.")
            return None

    # --- screens -------------------------------------------------------------------------------
    def run(self) -> None:
        try:
            while True:
                self.title()
        except Quit:
            self.write("Goodbye.")

    def title(self) -> None:
        choice = self.title_menu("[Placeholder title]", ["New game", "Load", "Quit"])
        if choice == 2:
            raise Quit
        if choice == 0:
            self.state = GameState.new()
            self.write("[placeholder opening]")
            open_portal(self.state, STARTING_PORTAL, self.saves)  # arc checkpoint saved
            self.write(f"A portal has opened: {portals()[STARTING_PORTAL].name}.")
        elif not self.load_menu():
            return
        self.play()

    def play(self) -> None:
        """Loop over wherever the party is until it quits to the title."""
        while True:
            where = self.state.location["where"]
            if "game_over" in self.state.flags:
                if not self.game_over():
                    return
                continue
            if where == WORLD:
                if not self.world():
                    return
            elif where == GATE:
                self.gate()
            elif where == BASE:
                self.in_base()
            else:
                self.inside()

    def world(self) -> bool:
        s = self.state
        open_ones = [p for p in s.opened if not s.progress(p).completed]
        options = [f"Go to {portals()[p].name}" for p in open_ones]
        options += ["Association", "Shop", "Work a shift (1 slot)", "Craft: Alchemy (1 slot)",
                    "Spend time with someone (1 slot)", "Companions", "Party", "Items",
                    "Pocket dimension"]
        if s.rent.owed:
            options.append(f"Pay rent ({s.rent.owed})")
        if not s.rent.housed:
            options.append("Rent a new home")
        options += ["Sleep", "Save", "Load", "Quit to title"]
        choice = self.hub_menu(self.header(), options)
        if choice < len(open_ones):
            Expedition.go_to_gate(s, open_ones[choice])
            return True
        action = options[choice]
        if action == "Association":
            self.association()
        elif action == "Shop":
            self.shop()
        elif action.startswith("Work"):
            result = self.attempt(town.work_shift, s, rng=self.rng)
            for line in result.log if result else ():
                self.write(line)
        elif action.startswith("Craft"):
            self.craft()
        elif action.startswith("Spend time"):
            self.time_together()
        elif action == "Companions":
            self.companions()
        elif action == "Pocket dimension":
            self.pocket_dimension()
        elif action == "Party":
            self.party_status()
        elif action == "Items":
            self.item_menu()
        elif action.startswith("Pay rent"):
            if self.attempt(clock.pay, s):
                self.write("Rent paid.")
        elif action == "Rent a new home":
            if self.attempt(clock.rent_home, s):
                self.write("You move into a new place. [placeholder]")
        elif action == "Sleep":
            self.sleep()
        elif action == "Save":
            self.save_menu()
        elif action == "Load":
            self.load_menu()
        else:
            return False
        return True

    def pocket_dimension(self) -> None:
        """Anchor areas, tend biomes (no time), or go in (the day's entry)."""
        s = self.state
        while True:
            for bid in s.base:
                self.write("  " + base.describe(s, bid))
            if not s.base:
                self.write("  The pocket dimension is empty. [placeholder]")
            ready = base.anchorable(s)
            ids = list(s.base)
            options = ([f"Anchor {base.biome_defs()[b]['name']}" for b in ready]
                       + [f"Enter {base.biome_defs()[b]['name']} (uses today's entry and a slot)"
                          for b in ids]
                       + [f"Offer materials to {base.biome_defs()[b]['name']}" for b in ids]
                       + ["Back"])
            pick = self.menu("[Placeholder] Pocket dimension", options)
            if pick == len(options) - 1:
                return
            if pick < len(ready):
                self.write(base.anchor(s, ready[pick]))
                continue
            pick -= len(ready)
            if pick < len(ids):
                ex = self.attempt(base.BaseExpedition.enter, s, ids[pick], self.rng)
                if ex is not None:
                    self.base_ex = ex
                    self.write(base.biome_defs()[ids[pick]]["text"])
                    return
                continue
            bid = ids[pick - len(ids)]
            takes = [i for i in base.biome_defs()[bid]["offerings"] if s.inventory[i] > 0]
            if not takes:
                self.write("You have nothing this biome takes.")
                continue
            i = self.menu("Offer what?", [f"{items()[x].name} x{s.inventory[x]}" for x in takes]
                          + ["Back"])
            if i < len(takes):
                n = (1, s.inventory[takes[i]])[self.menu("How many?", ["1", "All"])]
                for line in self.attempt(base.offer, s, bid, takes[i], n) or ():
                    self.write(line)

    def in_base(self) -> None:
        """The biome's hub: fight, gather, or leave. Under dungeon rules."""
        ex = self.base_ex or base.BaseExpedition(self.state, self.rng)
        self.base_ex = ex
        s = self.state
        nodes = ex.gatherable()
        options = ["Fight" + ("" if ex.biome.encounters >= 1 else " (none left today)")]
        options += [f"Gather: {n['name']} ({int(ex.biome.nodes[n['id']])} left)" for n in nodes]
        options += ["Party", "Items", "Save", "Leave the base"]
        pick = self.hub_menu(f"{base.describe(s, ex.biome_id)}\n{clock.describe(s)}", options)
        if pick == 0:
            started = self.attempt(ex.fight)
            if started is None:
                return
            battle, log = started
            for line in log:
                self.write(line)
            self.fight(battle)
            outcome, loot, log = ex.finish_fight()
            if outcome == "victory":
                self.write(f"Loot: {loot.describe()}.")
            for line in log:
                self.write(line)
            if outcome == "defeat":
                self.base_ex = None
            return
        pick -= 1
        if pick < len(nodes):
            who = self.menu("Who gathers?", [c.name for c in s.party])
            result = self.attempt(ex.gather, nodes[pick]["id"], who)
            for line in result.log if result else ():
                self.write(line)
            return
        action = options[pick + 1]
        if action == "Party":
            self.party_status()
        elif action == "Items":
            self.item_menu()
        elif action == "Save":
            self.save_menu(safe_room=ex.at_hub)
        else:
            ex.leave()
            self.base_ex = None
            self.write("You leave the pocket dimension. [placeholder]")

    def companions(self) -> None:
        """Bonds, party changes, and tactics. None of this takes time."""
        s = self.state
        while True:
            for cid in s.bonds:
                where = "party" if s.companion(cid) in s.party else "bench"
                self.write(f"  {bonds.describe(s, cid)}  [{where}, "
                           f"tactic: {s.companion(cid).tactic}]")
            ids = list(s.bonds)
            if not ids:
                self.write("  No companions yet.")
                return
            pick = self.menu("Which companion?", [s.companion(c).name for c in ids] + ["Back"])
            if pick == len(ids):
                return
            cid = ids[pick]
            ch = s.companion(cid)
            in_party = ch in s.party
            what = self.menu(ch.name, ["Leave the party" if in_party else "Join the party",
                                       "Set tactic", "Back"])
            if what == 0:
                change = bonds.leave if in_party else bonds.join
                if self.attempt(lambda: change(s, cid) or True):
                    self.write(f"{ch.name} {'leaves' if in_party else 'joins'} the party.")
            elif what == 1:
                t = self.menu(f"Tactic for {ch.name}?",
                              [t.title() for t in bonds.TACTICS])
                bonds.set_tactic(s, cid, bonds.TACTICS[t])

    def time_together(self) -> None:
        s = self.state
        ids = list(s.bonds)
        if not ids:
            self.write("No one to spend time with yet.")
            return
        pick = self.menu("Spend time with whom?",
                         [bonds.describe(s, c) for c in ids] + ["Back"])
        if pick == len(ids):
            return
        cid = ids[pick]
        offered = bonds.hangouts(s, cid)
        if not offered:
            self.write("Nothing to do together right now.")
            return
        h = self.menu("What do you do?", [o["text"] for o in offered] + ["Back"])
        if h == len(offered):
            return
        result = self.attempt(bonds.spend_time, s, cid, offered[h]["id"], rng=self.rng)
        for line in result.log if result else ():
            self.write(line)

    def association(self) -> None:
        """Association business takes no time."""
        s = self.state
        self.write(town.rank_status(s))
        if not clock.eligible(s):
            return
        nxt = clock.next_rank(s)
        if self.menu(f"Take the {nxt}-rank trial? It uses today's portal entry and a slot. "
                     "You go alone.", ["Take the trial", "Back"]) == 1:
            return
        b = self.attempt(town.start_trial, s, rng=self.rng)
        if b is None:
            return
        self.write(town.trials()[nxt]["text"])
        self.fight(b)
        if town.finish_trial(s, b):
            self.write(f"You pass. You are now {s.rank}-rank. [placeholder]")
        else:
            self.write("You fail the trial. You can try again tomorrow. [placeholder]")

    def shop(self) -> None:
        s = self.state
        while True:
            choice = self.menu(f"[Placeholder shop]  Money {s.money}", ["Buy", "Sell", "Back"])
            if choice == 2:
                return
            if choice == 0:
                stock = list(town.shop_stock())
                pick = self.menu("Buy what?", [f"{items()[i].name}  {town.buy_price(i)}"
                                               for i in stock] + ["Back"])
                if pick == len(stock):
                    continue
                n = (1, 5, 10)[self.menu("How many?", ["1", "5", "10"])]
                if self.attempt(town.buy, s, stock[pick], n):
                    self.write(f"Bought {items()[stock[pick]].name} x{n}.")
            else:
                held = [i for i, n in s.inventory.items() if n > 0 and town.sell_price(i) > 0]
                if not held:
                    self.write("Nothing the shop will buy.")
                    continue
                pick = self.menu("Sell what?", [f"{items()[i].name} x{s.inventory[i]}  "
                                                f"{town.sell_price(i)} each" for i in held]
                                 + ["Back"])
                if pick < len(held) and self.attempt(town.sell, s, held[pick]):
                    self.write(f"Sold {items()[held[pick]].name}.")

    def craft(self) -> None:
        s = self.state
        if s.inventory["alchemy_kit"] <= 0:
            self.write("You need an Alchemy Kit (the shop sells them).")
            return
        who = self.menu("Who crafts? (uses one slot)", [c.name for c in s.party] + ["Back"])
        if who == len(s.party):
            return
        session = self.attempt(town.CraftingSession, s, s.party[who], rng=self.rng)
        while session is not None:
            ready = session.available()
            if not ready:
                self.write("No more materials for any recipe.")
                return
            pick = self.menu("Brew what? (as many as you like this session)",
                             [f"{r.name}  ({', '.join(f'{items()[i].name} x{n}' for i, n in r.inputs.items())})"
                              for r in ready] + ["Done"])
            if pick == len(ready):
                return
            self.write(session.forecast(ready[pick]).render())
            if self.menu("Brew it?", ["Brew", "Back"]) == 1:
                continue
            for line in session.craft(ready[pick]).log:
                self.write(line)

    def gate(self) -> None:
        portal_id = self.state.location["portal"]
        p = portals()[portal_id]
        cp = self.state.progress(portal_id).checkpoint
        choice = self.hub_menu(f"{self.where()}  [{p.rank}-rank]  {p.description}\n"
                           f"{clock.describe(self.state)}",
                           ["Enter (uses today's entry and a slot)", "Party", "Items", "Save",
                            "Back to the city"])
        if choice == 0:
            start = 0
            if cp > 0:
                start = self.menu("Start from which checkpoint?",
                                  [f"Floor {f + 1}" for f in range(cp + 1)])
            ex = self.attempt(Expedition.enter, self.state, start, self.rng)
            if ex is not None:
                self.expedition = ex
                self.write(f"You step through. [placeholder] Floor {start + 1}.")
        elif choice == 1:
            self.party_status()
        elif choice == 2:
            self.item_menu()
        elif choice == 3:
            self.save_menu()
        else:
            self.state.location = {"where": WORLD}

    def inside(self) -> None:
        ex = self.expedition or Expedition(self.state, self.rng)
        self.expedition = ex
        room = ex.current_room
        nxt = ex.next_room()
        here = ROOM_NAMES[room.type] if room else "Floor entrance"
        title = f"{self.where()}, {here}" + (f"  —  {room.text}" if room else "")
        go = (f"Go on (floor {nxt[0] + 1})" if nxt else "Go on")
        options = [go, "Party", "Items", "Save" + ("" if ex.in_safe_room else " (safe rooms only)"),
                   "Leave the portal" + ("" if ex.can_leave else " (safe rooms only)")]
        choice = self.hub_menu(title, options)
        if choice == 0:
            self.next_room(ex)
        elif choice == 1:
            self.party_status()
        elif choice == 2:
            self.item_menu()
        elif choice == 3:
            self.save_menu(safe_room=ex.in_safe_room)
        elif not ex.can_leave:
            self.write("You can only leave from a safe room or where you arrived on the floor.")
        else:
            ex.leave()
            self.expedition = None
            self.write("You leave the portal. [placeholder]")

    def next_room(self, ex: Expedition) -> None:
        result = ex.advance()
        if result.floor_reached is not None:
            self.write(f"Floor {result.floor_reached + 1}. Checkpoint unlocked.")
        room = result.room
        for line in result.conditions:
            self.write(line)
        self.write(f"{ROOM_NAMES[room.type]}: {room.text}")
        if result.loot is not None:
            self.write(f"Found: {result.loot.describe()}.")
        if result.battle is None:
            return
        self.fight(result.battle)
        outcome, loot = ex.finish_battle(result.battle)
        if outcome in ("victory", "completed"):
            self.write(f"Loot: {loot.describe()}.")
        if outcome == "completed":
            self.write(f"You take the core. {ex.portal.name} is complete and closes. "
                       "[placeholder]")
            self.expedition = None
        elif outcome == "fled":
            self.write("You fall back to the previous room.")

    def game_over(self) -> bool:
        """After a wipe: load a manual save or an arc checkpoint."""
        self.write("\nGAME OVER. [placeholder]")
        while True:
            choice = self.menu("Load a save?", ["Load", "Quit to title"])
            if choice == 1:
                return False
            if self.load_menu():
                return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--auto", action="store_true", help="battles fight themselves")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--saves", help="save folder (default ~/.rankersim/saves)")
    a = ap.parse_args()
    Game(SaveManager(a.saves) if a.saves else None, auto=a.auto, seed=a.seed).run()


if __name__ == "__main__":
    main()
