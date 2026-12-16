"""Clicks through the Python browser version (its game runner) with a scripted
player, menus and pop-up screens alike, and prints every snapshot the page
would have drawn, for tests/web.diff.test.js to compare against."""
import datetime as _dt
import json, random, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from rankersim.game import saves as saves_mod
from rankersim.game.saves import SaveManager
from rankersim.web.server import Runner


class FixedClock(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)


saves_mod.datetime = FixedClock


def weight(o, n, limit):
    if n >= limit:
        if o in ("Quit to title", "Quit"):
            return 100
        if o in ("Leave the portal", "Leave the base", "Back to the city", "Back", "Done", "Flee"):
            return 50
        return 1
    if o in ("Quit", "Quit to title"):
        return 0
    if o.startswith(("Go to", "Enter", "Go on", "Take the trial", "Anchor", "Commit")):
        return 8
    if o in ("Back", "Flee"):
        return 1
    if o in ("Sleep", "Items", "Party", "Shop"):
        return 3
    return 2


def act_for(kind, data, r):
    k = r.randint(0, 9)
    if k < 3:
        return {"do": "close"}
    if kind == "inventory":
        bag, members = data["bag"], data["members"]
        if not bag:
            return {"do": "close"}
        it = r.choice(bag)
        m = r.randint(0, len(members) - 1)
        if k < 6 and it["usable"]:
            return {"do": "use", "item": it["id"], "member": m}
        if k < 8 and it["equip"]:
            return {"do": "equip", "item": it["id"], "member": m, "slot": r.choice(it["equip"])}
        return {"do": "unequip", "member": m, "slot": r.choice(["weapon", "offhand", "armor"])}
    if kind == "shop":
        if k == 9:
            return {"do": "buy", "cart": {}}
        if k < 7:
            it = r.choice(data["stock"])
            return {"do": "buy", "cart": {it["id"]: r.randint(1, 3)}}
        if not data["sellable"]:
            return {"do": "close"}
        it = r.choice(data["sellable"])
        return {"do": "sell", "cart": {it["id"]: r.randint(1, 2)}}
    if kind == "party":
        comps = [c for c in data["roster"] if c["companion"]]
        if not comps:
            return {"do": "close"}
        c = r.choice(comps)
        if k < 6:
            return {"do": "tactic", "companion": c["companion"], "tactic": r.choice(data["tactics"])}
        return {"do": "leave" if c["in_party"] else "join", "companion": c["companion"]}
    return {"do": "close"}


def play(seed, limit):
    with tempfile.TemporaryDirectory() as folder:
        r = Runner(SaveManager(folder), seed=seed)
        pick = random.Random(seed + 104729)
        snaps, clicks, in_screen = [r.snapshot()], [], 0
        for n in range(limit + 800):
            s = snaps[-1]
            if s["finished"]:
                break
            if s["screen"]:
                in_screen += 1
                a = {"do": "close"} if in_screen > 6 else act_for(s["screen"]["kind"], s["screen"]["data"], pick)
                clicks.append(["act", a])
                r.act(a)
            else:
                in_screen = 0
                opts = s["prompt"]["options"]
                w = [weight(o, n, limit) for o in opts]
                if sum(w) == 0:
                    w = [1] * len(opts)
                i = pick.choices(range(len(opts)), weights=w)[0]
                clicks.append(["choose", i])
                r.choose(i)
            snaps.append(r.snapshot())
        pages = [r.page(i) for i in range(len(r.pages))]
        return {"seed": seed, "clicks": clicks, "snaps": snaps, "pages": pages}


if __name__ == "__main__":
    n, limit = int(sys.argv[1]), int(sys.argv[2])
    print(json.dumps([play(s, limit) for s in range(n)]))
