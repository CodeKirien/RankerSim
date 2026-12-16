// Loads the game's data files once, before anything else runs. In the browser
// they're fetched next to the page; under Node (tests) they're read from disk.

const FILES = ["config", "actions", "biomes", "companions", "enemies", "items", "loot", "moves",
  "party", "portals", "recipes", "shop", "skills", "trials"];

const store = {};

async function loadAll() {
  if (typeof window === "undefined") {
    const fs = await import("node:fs");
    const base = new URL("../data/", import.meta.url);
    for (const f of FILES) store[f] = JSON.parse(fs.readFileSync(new URL(`${f}.json`, base), "utf8"));
  } else {
    const base = new URL("../data/", import.meta.url);
    await Promise.all(FILES.map(async (f) => {
      const res = await fetch(new URL(`${f}.json`, base));
      store[f] = await res.json();
    }));
  }
}

await loadAll();

/** The raw contents of data/<name>.json. Treat as read-only. */
export function data(name) {
  if (!(name in store)) throw new Error(`no data file ${name}`);
  return store[name];
}

/** The tuning config (data/config.json, converted from the Python config.toml). */
export function defaultConfig() {
  return store.config;
}
