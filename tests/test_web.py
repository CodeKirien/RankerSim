"""The browser version: the game runner behind the page, and the local server."""

import json
import urllib.error
import urllib.request

import pytest

from rankersim.game.saves import SaveManager
from rankersim.web.server import App, Runner, serve


@pytest.fixture
def saves(tmp_path):
    return SaveManager(tmp_path)


def pick(runner, label):
    """Click the option whose text starts with `label`."""
    options = runner.snapshot()["prompt"]["options"]
    i = next(i for i, o in enumerate(options) if o.startswith(label))
    runner.choose(i)
    return runner.snapshot()


# --- the runner -----------------------------------------------------------------------------------
def test_title_then_new_game(saves):
    r = Runner(saves, seed=1)
    s = r.snapshot()
    assert s["prompt"]["title"] == "[Placeholder title]" and s["sidebar"] is None
    s = pick(r, "New game")
    assert "A portal has opened" in " ".join(s["page"])
    sb = s["sidebar"]
    assert sb["money"] == 500 and sb["rank"] == "E" and sb["when"].endswith("Morning")
    assert [m["name"] for m in sb["party"]][0] == "[Protagonist]"
    assert set(sb["attributes"]) == {"STR", "DEX", "END", "INT", "WIS", "CHA"}
    assert "Shop" in s["prompt"]["options"]


def test_a_battle_through_buttons(saves):
    r = Runner(saves, seed=3)
    pick(r, "New game")
    pick(r, "Go to")
    pick(r, "Enter")
    s = pick(r, "Go on")
    assert s["prompt"]["title"].endswith("'s turn.")
    battle = s["sidebar"]["battle"]
    assert battle and battle["enemies"] and battle["queue"]
    assert any(m["acting"] for m in s["sidebar"]["party"])
    assert "Attack" in s["prompt"]["options"]  # actions first, targets second
    foe = battle["enemies"][0]
    assert foe["state"] == "active" and not foe["scanned"]
    # Not scanned yet: only rough bands, no exact numbers.
    assert foe["hp"] == {"band": "Healthy", "frac": 1.0, "exact": False}
    assert foe["stagger"]["exact"] is False and "cur" not in foe["stagger"]
    me = s["sidebar"]["party"][0]
    assert me["sp"]["cur"] == me["sp"]["max"] > 0
    s = pick(r, "Attack")
    if s["prompt"]["title"] == "On whom?":
        assert s["prompt"]["options"][-1] == "Back"
        r.choose(0)
        s = r.snapshot()
    assert s["prompt"]["title"] == "Commit?"
    f = s["forecast"]
    assert f["name"] == "Attack" and f["target"].startswith("Goblin")
    assert f["power"]["word"] in ("Light", "Moderate", "Heavy", "Severe", "Massive")
    assert "adds" not in f["stagger"]  # not scanned: no exact stagger share
    assert s["prompt"]["style"] == "battle"
    s = pick(r, "Commit")
    assert "Attack" in " ".join(s["page"])


def test_back_from_the_target_menu(saves):
    r = Runner(saves, seed=3)
    for label in ("New game", "Go to", "Enter", "Go on"):
        pick(r, label)
    s = pick(r, "Attack")
    if s["prompt"]["title"] == "On whom?":
        s = pick(r, "Back")
        assert s["prompt"]["title"].endswith("'s turn.")


def test_town_shows_stamina_and_a_short_title(saves):
    r = Runner(saves, seed=1)
    s = pick(r, "New game")
    assert s["prompt"]["title"] == "What will you do?"  # the rest is on screen already
    assert all(m["sp"]["cur"] == m["sp"]["max"] > 0 for m in s["sidebar"]["party"])
    assert s["sidebar"]["housed"] is True


def test_recent_pages_come_along(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    s = pick(r, "Association")
    assert s["recent"] and any("portal has opened" in line for page in s["recent"] for line in page)


def test_bad_choices_are_refused(saves):
    r = Runner(saves, seed=1)
    with pytest.raises(ValueError):
        r.choose(99)


def test_pages_keep_the_history(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    pick(r, "Association")
    s = r.snapshot()
    assert s["page_count"] >= 2
    assert any("portal has opened" in line for line in r.page(0) + r.page(1))
    assert any("Total attributes" in line for line in s["page"])


def test_quitting_ends_and_restart_starts_over(saves):
    app = App(saves, seed=1)
    pick(app.runner, "Quit")
    assert app.runner.snapshot()["finished"]
    app.restart()
    assert app.runner.snapshot()["prompt"]["title"] == "[Placeholder title]"


# --- pop-ups and screens ------------------------------------------------------------------------
def screen(runner):
    s = runner.snapshot()
    assert s["screen"] is not None, s["prompt"]
    assert s["prompt"] == {"title": "", "options": [], "style": "screen"}
    return s["screen"]["data"]


def test_menus_come_in_styles(saves):
    r = Runner(saves, seed=1)
    assert r.snapshot()["prompt"]["style"] == "title"
    s = pick(r, "New game")
    assert s["prompt"]["style"] == "hub" and s["screen"] is None
    s = pick(r, "Save")
    assert s["prompt"]["style"] == "popup" and s["prompt"]["options"][-1] == "Back"


def test_the_inventory_screen_uses_and_equips(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    pick(r, "Items")
    d = screen(r)
    assert d["members"][0]["name"] == "[Protagonist]" and d["money"] == 500
    assert set(d["members"][0]["equipment"]) == {"weapon", "offhand", "armor"}
    assert {"weapons", "consumables"} <= set(d["categories"])
    # Bad actions are refused with a notice and change nothing.
    r.act({"do": "equip", "member": 0, "item": "no_such_item"})
    d2 = screen(r)
    assert d2["notice"]["bad"] and d2["bag"] == d["bag"]
    usable = next((b for b in d["bag"] if b["usable"]), None)
    if usable:
        r.act({"do": "use", "member": 0, "item": usable["id"]})
        d3 = screen(r)
        left = {b["id"]: b["count"] for b in d3["bag"]}.get(usable["id"], 0)
        assert left == usable["count"] - 1 and not d3["notice"]["bad"]
    weapon = d["members"][0]["equipment"]["weapon"]
    if weapon:
        r.act({"do": "unequip", "member": 0, "slot": "weapon"})
        d4 = screen(r)
        assert d4["members"][0]["equipment"]["weapon"] is None
        assert any(b["id"] == weapon["id"] for b in d4["bag"])
        r.act({"do": "equip", "member": 0, "item": weapon["id"], "slot": "weapon"})
        assert screen(r)["members"][0]["equipment"]["weapon"]["id"] == weapon["id"]
    r.act({"do": "close"})
    s = r.snapshot()
    assert s["screen"] is None and s["prompt"]["style"] == "hub"


def test_the_shop_screen_buys_and_sells_a_cart(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    pick(r, "Shop")
    d = screen(r)
    assert d["open"] and d["stock"] and d["keeper"].startswith("[")
    price = {x["id"]: x["price"] for x in d["stock"]}
    r.act({"do": "buy", "cart": {"minor_potion": 2, "herb": 1}})
    d = screen(r)
    cost = 2 * price["minor_potion"] + price["herb"]
    assert d["money"] == 500 - cost and not d["notice"]["bad"]
    # Too expensive: refused as a whole, nothing bought.
    r.act({"do": "buy", "cart": {"chain_shirt": 999}})
    d2 = screen(r)
    assert d2["notice"]["bad"] and d2["money"] == d["money"]
    r.act({"do": "buy", "cart": {}})
    assert screen(r)["notice"]["bad"]
    herb = next(x for x in d["sellable"] if x["id"] == "herb")
    r.act({"do": "sell", "cart": {"herb": 1}})
    assert screen(r)["money"] == d["money"] + herb["price"]
    r.act({"do": "close"})
    assert any("Bought" in line for page in r.pages for line in page)


def test_the_party_screen_shows_everyone(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    pick(r, "Party")
    d = screen(r)
    me = d["roster"][0]
    assert me["protagonist"] and me["in_party"] and me["bond"] is None
    assert me["skills"] and all(0 <= sk["progress"] <= 1 for sk in me["skills"])
    assert me["hp"]["cur"] == me["hp"]["max"] > 0
    assert d["tactics"] and d["in_town"] and d["max_size"] >= 1
    r.act({"do": "tactic", "companion": "nobody", "tactic": "assault"})
    assert screen(r)["notice"]["bad"]
    r.act({"do": "close"})
    assert r.snapshot()["screen"] is None


def test_actions_need_a_screen_and_a_verb(saves):
    r = Runner(saves, seed=1)
    with pytest.raises(ValueError):
        r.act({"do": "close"})  # the title menu isn't a screen
    pick(r, "New game")
    pick(r, "Items")
    with pytest.raises(ValueError):
        r.act({"item": "herb"})
    with pytest.raises(ValueError):
        r.choose(0)  # a screen takes actions, not menu choices


def test_sleeping_sends_a_fade_event(saves):
    r = Runner(saves, seed=1)
    pick(r, "New game")
    before = r.snapshot()["sidebar"]["when"]
    s = pick(r, "Sleep")
    if s["prompt"]["style"] == "popup" and s["prompt"]["options"]:  # a confirmation, if any
        s = pick(r, s["prompt"]["options"][0])
    ev = [e for e in s["events"] if e["kind"] == "sleep"]
    assert ev and ev[-1]["before"] == before and ev[-1]["after"] == s["sidebar"]["when"] != before
    assert ev[-1]["id"] >= 1


def test_enemies_carry_their_scan(saves):
    r = Runner(saves, seed=3)
    for label in ("New game", "Go to", "Enter", "Go on"):
        s = pick(r, label)
    scan = s["sidebar"]["battle"]["enemies"][0]["scan"]
    assert scan["level"] == 0 and not scan["scanned"]
    assert set(scan["layers"]) == {"stats", "affinities", "moves", "drops"}
    assert all(not layer["open"] and layer["needs"] >= 1 for layer in scan["layers"].values())


# --- the server -------------------------------------------------------------------------------------
@pytest.fixture
def server(saves):
    srv = serve(port=0, open_browser=False, saves=saves, seed=1)
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def get(url):
    with urllib.request.urlopen(url, timeout=10) as res:
        return res.status, res.read()


def post(url, data):
    req = urllib.request.Request(url, json.dumps(data).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read())


def test_serves_the_page_and_assets(server):
    status, body = get(server + "/")
    assert status == 200 and b"RankerSim" in body and b"/app.js" in body
    for path in ("/app.js", "/screens.js", "/fx.js", "/style.css", "/ui/button-normal.png", "/ui/icons/heart.png",
                 "/ui/fonts/rajdhani-600.woff2"):
        assert get(server + path)[0] == 200


def test_api_round_trip(server):
    state = json.loads(get(server + "/api/state")[1])
    assert state["prompt"]["options"][0] == "New game"
    state = post(server + "/api/choose", {"index": 0})
    assert state["sidebar"]["money"] == 500
    page = json.loads(get(server + "/api/page?i=0")[1])
    assert "page" in page


def test_api_refuses_bad_requests(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        post(server + "/api/choose", {"index": 42})
    assert e.value.code == 400
    for path in ("/../server.py", "/nothing.js", "/api/page?i=999"):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(server + path)
        assert e.value.code == 404


def test_restart_over_http(server):
    post(server + "/api/choose", {"index": 2})  # Quit
    state = post(server + "/api/restart", {})
    assert state["prompt"]["title"] == "[Placeholder title]" and not state["finished"]
