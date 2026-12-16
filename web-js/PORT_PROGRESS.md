# JavaScript port: progress notes

Goal (from the user): RankerSim as a browser game for itch.io (static files only),
later wrapped as a sideways-phone app. Do layers 1-5; skip 6 (itch packaging) for now.
The Python version in `rankersim/` stays as the reference; the port lives in `web-js/`.

Rules for the port
- Plain JavaScript ES modules, no build step, no dependencies. Tests: `node --test web-js/tests`.
- Same data: `web-js/data/*.json` (config.toml converted to config.json).
- `src/rng.js` matches Python's random.Random exactly; `src/py.js` matches Python
  rounding/formatting. So the same seed and the same choices give the same game:
  `web-js/tests/diff/` compares JS against the Python version.
- Placeholder text only ("[placeholder]"), never story.
- Layout target: phone held sideways (landscape) first, scales up to desktop.
  Reference screenshot style the user sent: left stat column, centre panel,
  right text, a fixed grid of big buttons along the bottom, square icon buttons.

Layers
1. Core rules: rng, py helpers, data loader, resolution, skills, character, actions, forecast
2. Combat: rules, data, battle, tactics, view, run_battle
3. World: state, clock, town, bonds, base, expedition, gear, game loop (async menus)
4. Saves in localStorage + export/import file
5. Screens hooked up (in-page runner replaces the Python web server) + landscape phone layout

Status (update after each step)
- [x] rng.js matches Python (checked vs CPython, 6 seeds)
- [x] py.js round / fixed / g match Python
- [x] Layer 1 done: data, resolution, skills, character, actions, forecast; tests/layer1.test.js passes (node --test tests/*.test.js)
- [x] Layer 2 done: src/combat/{rules,data,battle,tactics,view,run}.js. tests/combat.diff.test.js runs 90 seeded battles in Python and JS (gear builds, all enemies, tactics, menus) and they match line for line.
- [x] Layer 3 done: src/game/{state,clock,town,gear,bonds,expedition,base,saves,game,views}.js. tests/game.diff.test.js plays 16 whole seeded games (scripted player) in Python and JS: every line, menu, screen data and final save match. Extra checks cover rent/eviction, rank trials, bonds and statuses. Note: Python 3.12+ sum() is compensated; JS uses py.sum to match.
- [x] Layer 4 done: src/game/saves.js (localStorage under "rankersim:", memory storage for tests, 10 slots, arc checkpoints, migrations v0-v5, exportSlot/importSlot). tests/saves.test.js, including a save file written by the Python version.
- [x] Layer 5 done: src/ui/runner.js (the in-page game, same snapshot protocol as the Python server) + boot.js; index.html/app.js/screens.js/fx.js/style.css/ui copied and adapted; Files button (download/upload saves); sideways-phone layout (media query: landscape, height <= 540px) with a battle split view; "turn your phone" hint upright. tests/web.diff.test.js compares the runner with the Python server click for click (12 games). play.bat / play.sh serve the folder locally.
- [ ] Layer 6 (NOT started, wait for the go-ahead): itch.io package (zip of index.html, *.js, style.css, ui/, src/, data/).
