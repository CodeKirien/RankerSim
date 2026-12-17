"""The browser version: a small local web server around the same game.

    python -m rankersim.web            # opens the game in your browser
    python -m rankersim.web --port 9000 --no-browser

The game runs exactly as in the terminal (same menus, same rules), in a
background thread. Each menu becomes a set of buttons; each click is one
choice. Everything the game writes between two clicks is one "page" of text,
and the page history can be paged back through. The sidebar is drawn from
the game state: the protagonist, the party, and the battle if there is one.

Only Python's standard library is used, and the server listens on this
computer only (127.0.0.1).
"""

from __future__ import annotations

import argparse
import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..combat.cli import run_battle
from ..combat.view import forecast_info
from ..game import bonds, clock, gear, town
from ..game.cli import Game, Quit
from ..game.expedition import use_item
from ..game.saves import SaveManager
from . import views
from .views import sidebar

STATIC = Path(__file__).parent / "static"
MAX_PAGES = 300
WAIT_SECONDS = 30
RECENT = 4  # earlier pages sent along with the current one
MAX_EVENTS = 20


def _notice(text: str, bad: bool = False) -> dict[str, Any]:
    return {"text": text, "bad": bad}


class WebGame(Game):
    """The terminal game with its menus routed to the browser.

    Menus come in styles the browser draws differently: "title", "hub" (a
    place's main buttons), "battle", and "popup" (everything else). Items,
    Party and the shop are full screens that answer with actions instead of
    menu choices."""

    def __init__(self, runner: "Runner", saves: SaveManager | None, seed: int | None):
        super().__init__(saves, auto=False, seed=seed, read=self._no_read, write=runner.write)
        self.runner = runner
        self.battle = None
        self.forecast: dict | None = None

    @staticmethod
    def _no_read(prompt: str) -> str:
        raise RuntimeError("the browser version answers through menus only")

    # --- menus
    def menu(self, title: str, options: list[str]) -> int:
        return self.runner.ask(title, options, "popup")

    def hub_menu(self, title: str, options: list[str]) -> int:
        return self.runner.ask(title, options, "hub")

    def title_menu(self, title: str, options: list[str]) -> int:
        return self.runner.ask(title, options, "title")

    def battle_menu(self, title: str, options: list[str]) -> int:
        if title != "Commit?":
            self.forecast = None
        try:
            return self.runner.ask(title, options, "battle")
        finally:
            self.forecast = None

    def header(self) -> str:
        # Where, when, money and rank are always on screen in the browser.
        return "What will you do?"

    def fight(self, battle) -> str:
        self.battle = battle
        try:
            return run_battle(battle, False, self.rng, self._no_read, self.write,
                              menu=self.battle_menu, forecast=self._show_forecast)
        finally:
            self.battle = None
            self.forecast = None

    def _show_forecast(self, b, actor, action) -> None:
        self.forecast = forecast_info(b, actor, action)

    def sleep(self) -> None:
        before = clock.describe(self.state)
        super().sleep()
        self.runner.event("sleep", {"before": before, "after": clock.describe(self.state)})

    # --- full screens
    def _screen(self, kind: str, build, handle) -> None:
        """Show a screen until it's closed; each action goes to `handle`, which
        returns the lines to report (or raises ValueError to refuse)."""
        notice = None
        while True:
            act = self.runner.ask_screen(kind, build(self, notice))
            if act.get("do") == "close":
                return
            try:
                log = handle(act)
            except (ValueError, KeyError, TypeError, IndexError) as e:
                notice = _notice(str(e).strip("'\"").capitalize() or "That didn't work.", True)
                continue
            for line in log:
                self.write(line)
            notice = _notice(" ".join(log)) if log else None

    def item_menu(self) -> None:
        s = self.state

        def handle(act: dict) -> list[str]:
            do = act.get("do")
            if do == "use":
                return [use_item(s, str(act["item"]), int(act["member"]))]
            if do == "equip":
                return gear.equip(s, int(act["member"]), str(act["item"]), act.get("slot"))
            if do == "unequip":
                return gear.unequip(s, int(act["member"]), str(act["slot"]))
            raise ValueError("unknown action")

        self._screen("inventory", views.inventory_data, handle)

    def shop(self) -> None:
        s = self.state

        def handle(act: dict) -> list[str]:
            do = act.get("do")
            cart = {str(k): int(v) for k, v in dict(act.get("cart") or {}).items() if int(v) > 0}
            if not cart:
                raise ValueError("the cart is empty")
            if not clock.open_now(s, "shop_slots"):
                raise ValueError(f"the shop is closed in the {clock.slot_name(s)}")
            if do == "buy":
                if any(i not in town.shop_stock() for i in cart):
                    raise ValueError("the shop doesn't sell that")
                cost = sum(town.buy_price(i) * n for i, n in cart.items())
                if cost > s.money:
                    raise ValueError(f"that costs {cost} and you have {s.money}")
                for i, n in cart.items():
                    town.buy(s, i, n)
                return [f"Bought {', '.join(f'{views.items()[i].name} x{n}' for i, n in cart.items())}"
                        f" for {cost}."]
            if do == "sell":
                for i, n in cart.items():
                    if s.inventory[i] < n:
                        raise ValueError(f"you don't have {n} {views.items()[i].name}")
                total = sum(town.sell(s, i, n) for i, n in cart.items())
                return [f"Sold {', '.join(f'{views.items()[i].name} x{n}' for i, n in cart.items())}"
                        f" for {total}."]
            raise ValueError("unknown action")

        self._screen("shop", views.shop_data, handle)

    def party_status(self) -> None:
        s = self.state

        def handle(act: dict) -> list[str]:
            do, cid = act.get("do"), str(act.get("companion"))
            ch = s.companion(cid)
            if do == "tactic":
                bonds.set_tactic(s, cid, str(act["tactic"]))
                return [f"{ch.name} will fight: {ch.tactic.title()}."]
            if do == "join":
                bonds.join(s, cid)
                return [f"{ch.name} joins the party."]
            if do == "leave":
                bonds.leave(s, cid)
                return [f"{ch.name} leaves the party."]
            raise ValueError("unknown action")

        self._screen("party", views.party_data, handle)


class Runner:
    """One game in a background thread, paused at each menu or screen until
    the browser answers."""

    def __init__(self, saves: SaveManager | None = None, seed: int | None = None):
        self.cond = threading.Condition()
        self.pages: list[list[str]] = [[]]
        self.prompt: dict[str, Any] | None = None  # the menu or screen waiting
        self.answer: Any = None
        self.asked = 0  # how many prompts have been shown
        self.finished = False
        self.error: str | None = None
        self.events: list[dict[str, Any]] = []
        self.event_count = 0
        self.game = WebGame(self, saves, seed)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.wait_for(0)

    def _run(self) -> None:
        try:
            self.game.run()
        except Quit:
            pass
        except Exception as e:  # show it rather than hang the page
            self.write(f"[error] {type(e).__name__}: {e}")
            self.error = str(e)
        with self.cond:
            self.finished = True
            self.prompt = None
            self.cond.notify_all()

    # --- called from the game thread
    def write(self, text: str) -> None:
        with self.cond:
            self.pages[-1].extend(str(text).split("\n"))

    def event(self, kind: str, data: dict[str, Any]) -> None:
        with self.cond:
            self.event_count += 1
            self.events.append({"id": self.event_count, "kind": kind, **data})
            del self.events[:-MAX_EVENTS]

    def _wait(self, prompt: dict[str, Any]) -> Any:
        with self.cond:
            self.prompt = prompt
            self.asked += 1
            self.cond.notify_all()
            while self.answer is None:
                self.cond.wait()
            answer, self.answer, self.prompt = self.answer, None, None
            return answer

    def ask(self, title: str, options: list[str], style: str = "popup") -> int:
        return self._wait({"type": "menu", "title": title, "options": list(options),
                           "style": style})

    def ask_screen(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        return self._wait({"type": "screen", "kind": kind, "data": data})

    # --- called from the web server
    def wait_for(self, asked: int) -> None:
        """Wait until the game shows a prompt after the `asked`-th one, or ends."""
        with self.cond:
            self.cond.wait_for(lambda: self.asked > asked or self.finished, WAIT_SECONDS)

    def _answer(self, kind: str, answer: Any) -> None:
        with self.cond:
            if self.prompt is None or self.prompt["type"] != kind:
                raise ValueError(f"the game isn't waiting for a {kind}")
            if kind == "menu" and not 0 <= answer < len(self.prompt["options"]):
                raise ValueError("no such choice")
            if any(line.strip() for line in self.pages[-1]):
                self.pages.append([])
                del self.pages[:-MAX_PAGES]
            asked = self.asked
            self.answer = answer
            self.cond.notify_all()
        self.wait_for(asked)

    def choose(self, index: int) -> None:
        self._answer("menu", index)

    def act(self, action: dict[str, Any]) -> None:
        if not isinstance(action, dict) or not action.get("do"):
            raise ValueError("an action needs a 'do'")
        self._answer("screen", dict(action))

    def page(self, i: int) -> list[str]:
        with self.cond:
            return list(self.pages[i])

    def snapshot(self) -> dict[str, Any]:
        with self.cond:
            p = self.prompt or {}
            menu = p if p.get("type") == "menu" else None
            screen = p if p.get("type") == "screen" else None
            return {
                "page": self._trimmed(self.pages[-1]),
                "page_count": len(self.pages),
                # The pages just before this one, so the log reads as one story.
                "recent": [self._trimmed(pg) for pg in self.pages[-1 - RECENT:-1]],
                "prompt": ({"title": menu["title"], "options": menu["options"],
                            "style": menu["style"]} if menu else
                           {"title": "", "options": [], "style": "screen"}),
                "screen": {"kind": screen["kind"], "data": screen["data"]} if screen else None,
                "forecast": self.game.forecast,
                "events": list(self.events),
                "finished": self.finished,
                "error": self.error,
                "sidebar": sidebar(self.game),
            }

    @staticmethod
    def _trimmed(lines: list[str]) -> list[str]:
        out = list(lines)
        while out and not out[0].strip():
            out.pop(0)
        return out


# --- HTTP -------------------------------------------------------------------------------------------
class App:
    """Holds the current game; a finished game can be restarted."""

    def __init__(self, saves: SaveManager | None = None, seed: int | None = None):
        self.saves, self.seed = saves, seed
        self.lock = threading.Lock()
        self.runner = Runner(saves, seed)

    def restart(self) -> None:
        with self.lock:
            self.runner = Runner(self.saves, self.seed)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # keep the console quiet
            pass

        def _send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, status: int = 200) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if url.path == "/api/state":
                return self._json(app.runner.snapshot())
            if url.path == "/api/page":
                try:
                    i = int(parse_qs(url.query).get("i", ["-1"])[0])
                    return self._json({"page": app.runner.page(i)})
                except (ValueError, IndexError):
                    return self._json({"error": "no such page"}, 404)
            name = "index.html" if url.path in ("/", "/index.html") else url.path.lstrip("/")
            path = (STATIC / name).resolve()
            if STATIC.resolve() not in path.parents or not path.is_file():
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            kinds = {".html": "text/html; charset=utf-8", ".js": "text/javascript",
                     ".css": "text/css", ".png": "image/png", ".woff2": "font/woff2",
                     ".txt": "text/plain; charset=utf-8"}
            self._send(200, path.read_bytes(), kinds.get(path.suffix, "application/octet-stream"))

        def do_POST(self) -> None:
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad request"}, 400)
            if url.path == "/api/choose":
                try:
                    app.runner.choose(int(body["index"]))
                except (KeyError, TypeError, ValueError) as e:
                    return self._json({"error": str(e)}, 400)
                return self._json(app.runner.snapshot())
            if url.path == "/api/act":
                try:
                    app.runner.act(body["action"])
                except (KeyError, TypeError, ValueError) as e:
                    return self._json({"error": str(e)}, 400)
                return self._json(app.runner.snapshot())
            if url.path == "/api/restart":
                app.restart()
                return self._json(app.runner.snapshot())
            self._json({"error": "not found"}, 404)

    return Handler


def serve(port: int = 8765, open_browser: bool = True, saves: SaveManager | None = None,
          seed: int | None = None) -> ThreadingHTTPServer:
    """Start the server (trying the next ports if one is busy). Returns it running."""
    app = App(saves, seed)
    for p in range(port, port + 20) if port else [0]:
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), make_handler(app))
            break
        except OSError:
            continue
    else:
        raise OSError(f"no free port from {port} to {port + 19}")
    server.app = app
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if open_browser:
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    return server


def main() -> None:
    ap = argparse.ArgumentParser(description="Play RankerSim in your web browser.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--saves", help="save folder (default ~/.rankersim/saves)")
    a = ap.parse_args()
    server = serve(a.port, not a.no_browser, SaveManager(a.saves) if a.saves else None, a.seed)
    print(f"RankerSim is running at http://127.0.0.1:{server.server_port}/")
    print("Leave this window open while you play. Press Ctrl+C here to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("Stopped.")
        server.shutdown()
