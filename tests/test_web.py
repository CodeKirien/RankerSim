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
    assert any(line.startswith("┌─ FORECAST") for line in s["page"])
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
    for path in ("/app.js", "/style.css", "/ui/button-normal.png", "/ui/icons/heart.png",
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
