"""Plays whole seeded games in the Python version with a scripted player and
prints everything as JSON, for tests/game.diff.test.js to compare against.

The player picks menu options at random (its own seeded generator, weighted
toward making progress), so the town, shop, jobs, crafting, companions,
portals, the base, saves and loads all get used."""
import datetime as _dt
import json, random, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from rankersim.game import saves as saves_mod
from rankersim.game.cli import Game
from rankersim.game.saves import SaveManager
from rankersim.web import views


class FixedClock(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)


saves_mod.datetime = FixedClock


class Abort(Exception):
    pass


def weight(o, n, limit):
    if n >= limit:  # wind down and quit
        if o in ("Quit to title", "Quit"):
            return 100
        if o in ("Leave the portal", "Leave the base", "Back to the city", "Back", "Done"):
            return 50
        return 1
    if o in ("Quit", "Quit to title"):
        return 0
    if o.startswith(("Go to", "Enter", "Go on", "Take the trial", "Anchor")):
        return 8
    if o == "Sleep":
        return 3
    return 2


class Scripted(Game):
    def __init__(self, seed, limit, folder):
        super().__init__(SaveManager(folder), auto=True, seed=seed, write=self._w)
        self.out, self.calls, self.views = [], [], []
        self.pick = random.Random(seed + 7919)
        self.limit = limit
        self.battle = None

    def _w(self, line):
        self.out.append(str(line))

    def menu(self, title, options):
        n = len(self.calls)
        if n > self.limit + 600:
            raise Abort
        self.calls.append([title, list(options)])
        w = [weight(o, n, self.limit) for o in options]
        if sum(w) == 0:
            w = [1] * len(options)
        return self.pick.choices(range(len(options)), weights=w)[0]

    def hub_menu(self, title, options):
        if len(self.calls) % 5 == 0:
            self.views.append({"inventory": views.inventory_data(self), "party": views.party_data(self),
                               "shop": views.shop_data(self), "sidebar": views.sidebar(self)})
        return self.menu(title, options)

    def title_menu(self, title, options):
        return self.menu(title, options)

    def fight(self, battle):
        self.battle = battle
        self.views.append({"battle_start": views.sidebar(self)})
        try:
            return super().fight(battle)
        finally:
            self.views.append({"battle_end": views.sidebar(self)})
            self.battle = None


def play(seed, limit):
    with tempfile.TemporaryDirectory() as folder:
        g = Scripted(seed, limit, folder)
        error = None
        try:
            g.run()
        except Abort:
            error = "abort"
        except Exception as e:  # report, so the JS side can be compared
            error = f"{type(e).__name__}: {e}"
        return {"seed": seed, "log": g.out, "calls": g.calls, "views": g.views, "error": error,
                "state": g.state.to_dict() if g.state else None}




def extras():
    """Things a short game never reaches: rent over months, eviction, rank
    trials, bonds pushed to their limits, and statuses wearing off."""
    from rankersim.combat.cli import run_battle
    from rankersim.game import bonds, clock, town
    from rankersim.game.expedition import tick_conditions
    from rankersim.game.state import GameState
    out = {}
    for money in (0, 950, 1900, 5000):
        s = GameState.new()
        s.money = money
        log = []
        for day in range(95):
            log += clock.sleep(s)
            if day == 40 and s.rent.owed and s.money >= s.rent.owed:
                log.append(f"paid {clock.pay(s)}")
            if not s.rent.housed and s.money >= 900:
                log.append(f"home {clock.rent_home(s)}")
                s.money += 3000
        out[f"rent{money}"] = {"log": log, "state": s.to_dict()}
    for seed in range(6):
        s = GameState.new()
        me = s.protagonist
        for st in me.skills.values():
            st.level = 10 + seed * 4
        log = clock.rank_notice(s) + [town.rank_status(s)]
        try:
            b = town.start_trial(s, rng=random.Random(seed))
            run_battle(b, True, None, input, log.append)
            log.append(str(town.finish_trial(s, b)))
            log.append(town.rank_status(s))
        except ValueError as e:
            log.append(f"refused: {e}")
        out[f"trial{seed}"] = {"log": log, "state": s.to_dict()}
    s = GameState.new()
    log = []
    for cid in list(s.bonds):
        log.append(bonds.describe(s, cid))
        for pts in (5, 30, 100, 400, -50):
            log += bonds.add_points(s, cid, pts).log
            log.append(bonds.describe(s, cid))
        log += bonds.offend(s, cid, "test").log + [bonds.describe(s, cid)]
        bonds.set_ceiling(s, cid, 12)
        log.append(bonds.describe(s, cid))
    for cid in ("tank", "healer", "mage"):
        try:
            bonds.recruit(s, cid)
        except ValueError as e:
            log.append(str(e))
    out["bonds"] = {"log": log, "state": s.to_dict()}
    s = GameState.new()
    for i, ch in enumerate(s.party):
        ch.conditions["poison"] = [3, 0, 7, -1][i % 4]
    log = []
    for _ in range(6):
        log += tick_conditions(s)
    out["conditions"] = {"log": log, "state": s.to_dict()}
    return out


if __name__ == "__main__":
    if sys.argv[1] == "extras":
        print(json.dumps(extras()))
    else:
        n, limit = int(sys.argv[1]), int(sys.argv[2])
        print(json.dumps([play(s, limit) for s in range(n)]))
