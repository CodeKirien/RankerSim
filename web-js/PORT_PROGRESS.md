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
- [ ] Layer 2: combat (next: read rankersim/combat/rules.py, data.py, battle.py, tactics.py, view.py, cli.py)
