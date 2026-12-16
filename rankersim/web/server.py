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

from ..combat.battle import party_pools
from ..combat.cli import run_battle
from ..combat.view import status_line
from ..game import clock
from ..game.cli import Game, Quit
from ..game.saves import SaveManager

STATIC = Path(__file__).parent / "static"
MAX_PAGES = 300
WAIT_SECONDS = 30


class WebGame(Game):
    """The terminal game with its menus routed to the browser."""

    def __init__(self, runner: "Runner", saves: SaveManager | None, seed: int | None):
        super().__init__(saves, auto=False, seed=seed, read=self._no_read, write=runner.write)
        self.runner = runner
        self.battle = None

    @staticmethod
    def _no_read(prompt: str) -> str:
        raise RuntimeError("the browser version answers through menus only")

    def menu(self, title: str, options: list[str]) -> int:
        return self.runner.ask(title, options)

    def fight(self, battle) -> str:
        self.battle = battle
        try:
            return run_battle(battle, False, self.rng, self._no_read, self.write,
                              menu=self.menu)
        finally:
            self.battle = None


class Runner:
    """One game in a background thread, paused at each menu until a click."""

    def __init__(self, saves: SaveManager | None = None, seed: int | None = None):
        self.cond = threading.Condition()
        self.pages: list[list[str]] = [[]]
        self.prompt: tuple[str, list[str]] | None = None
        self.choice: int | None = None
        self.asked = 0  # how many menus have been shown
        self.finished = False
        self.error: str | None = None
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

    def ask(self, title: str, options: list[str]) -> int:
        with self.cond:
            self.prompt = (title, list(options))
            self.asked += 1
            self.cond.notify_all()
            while self.choice is None:
                self.cond.wait()
            choice, self.choice, self.prompt = self.choice, None, None
            return choice

    # --- called from the web server
    def wait_for(self, asked: int) -> None:
        """Wait until the game shows a menu after the `asked`-th one, or ends."""
        with self.cond:
            self.cond.wait_for(lambda: self.asked > asked or self.finished, WAIT_SECONDS)

    def choose(self, index: int) -> None:
        with self.cond:
            if self.prompt is None:
                raise ValueError("the game isn't waiting for a choice")
            if not 0 <= index < len(self.prompt[1]):
                raise ValueError("no such choice")
            if any(line.strip() for line in self.pages[-1]):
                self.pages.append([])
                del self.pages[:-MAX_PAGES]
            asked = self.asked
            self.choice = index
            self.cond.notify_all()
        self.wait_for(asked)

    def page(self, i: int) -> list[str]:
        with self.cond:
            return list(self.pages[i])

    def snapshot(self) -> dict[str, Any]:
        with self.cond:
            title, options = self.prompt if self.prompt else ("", [])
            return {
                "page": self._trimmed(self.pages[-1]),
                "page_count": len(self.pages),
                "prompt": {"title": title, "options": options},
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


# --- the sidebar ----------------------------------------------------------------------------------
def _pool(cur: float | None, top: float) -> dict[str, int]:
    return {"cur": round(top if cur is None else cur), "max": round(top)}


def sidebar(game: WebGame) -> dict[str, Any] | None:
    s = game.state
    if s is None:
        return None
    me = s.protagonist
    attrs = me.attributes()
    out: dict[str, Any] = {
        "name": me.name,
        "rank": s.rank,
        "money": s.money,
        "when": clock.describe(s),
        "where": game.where(),
        "rent_owed": s.rent.owed,
        "attributes": {k: round(v) for k, v in attrs.items()},
        "attribute_total": round(sum(attrs.values())),
        "party": [],
        "battle": None,
    }
    b = game.battle
    if b is not None:
        current = b.current
        out["party"] = [{
            "name": c.name, "hp": _pool(c.hp, c.max_hp), "mp": _pool(c.mana, c.max_mana),
            "sp": _pool(c.stamina, c.max_stamina), "down": c.down,
            "statuses": sorted(c.statuses), "acting": c is current,
        } for c in b.party]
        out["battle"] = {
            "enemies": [{"name": e.name, "line": status_line(b, e).split(": ", 1)[-1],
                         "out": not e.active} for e in b.enemies],
            "queue": [c.name for c in b.queue_preview(6)],
            "insight": b.insight,
        }
    else:
        for ch in s.party:
            max_hp, max_mana = party_pools(ch, len(s.party))
            out["party"].append({
                "name": ch.name, "hp": _pool(ch.hp, max_hp), "mp": _pool(ch.mana, max_mana),
                "sp": None, "down": ch.down, "statuses": sorted(ch.conditions), "acting": False,
            })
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
                     ".css": "text/css"}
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
