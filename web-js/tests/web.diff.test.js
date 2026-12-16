// Cross-check: the in-page game runner (which replaced the Python web server)
// must give the page exactly what the Python server gave it, click for click:
// menus, pop-up screens, battles with forecasts, the sidebar and the text.
import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { assert } from "./helpers.js";
import { Random } from "../src/rng.js";
import { SaveManager } from "../src/game/saves.js";
import { App, Runner } from "../src/ui/runner.js";

const N = Number(process.env.WEB_DIFF_SEEDS || 12);
const LIMIT = 300;

function weight(o, n, limit) {
  if (n >= limit) {
    if (o === "Quit to title" || o === "Quit") return 100;
    if (["Leave the portal", "Leave the base", "Back to the city", "Back", "Done", "Flee"].includes(o)) return 50;
    return 1;
  }
  if (o === "Quit" || o === "Quit to title") return 0;
  if (["Go to", "Enter", "Go on", "Take the trial", "Anchor", "Commit"].some((p) => o.startsWith(p))) return 8;
  if (o === "Back" || o === "Flee") return 1;
  if (["Sleep", "Items", "Party", "Shop"].includes(o)) return 3;
  return 2;
}

function actFor(kind, data, r) {
  const k = r.randint(0, 9);
  if (k < 3) return { do: "close" };
  if (kind === "inventory") {
    const { bag, members } = data;
    if (!bag.length) return { do: "close" };
    const it = r.choice(bag);
    const m = r.randint(0, members.length - 1);
    if (k < 6 && it.usable) return { do: "use", item: it.id, member: m };
    if (k < 8 && it.equip.length) return { do: "equip", item: it.id, member: m, slot: r.choice(it.equip) };
    return { do: "unequip", member: m, slot: r.choice(["weapon", "offhand", "armor"]) };
  }
  if (kind === "shop") {
    if (k === 9) return { do: "buy", cart: {} };
    if (k < 7) {
      const it = r.choice(data.stock);
      return { do: "buy", cart: { [it.id]: r.randint(1, 3) } };
    }
    if (!data.sellable.length) return { do: "close" };
    const it = r.choice(data.sellable);
    return { do: "sell", cart: { [it.id]: r.randint(1, 2) } };
  }
  if (kind === "party") {
    const comps = data.roster.filter((c) => c.companion);
    if (!comps.length) return { do: "close" };
    const c = r.choice(comps);
    if (k < 6) return { do: "tactic", companion: c.companion, tactic: r.choice(data.tactics) };
    return { do: c.in_party ? "leave" : "join", companion: c.companion };
  }
  return { do: "close" };
}

const savesFor = () => new SaveManager(null, { now: () => "2026-01-01T00:00:00+00:00" });

async function play(seed) {
  const r = new Runner(savesFor(), seed);
  await r.ready;
  const pick = new Random(seed + 104729);
  const snaps = [r.snapshot()], clicks = [];
  let inScreen = 0;
  for (let n = 0; n < LIMIT + 800; n++) {
    const s = snaps[snaps.length - 1];
    if (s.finished) break;
    if (s.screen) {
      inScreen += 1;
      const a = inScreen > 6 ? { do: "close" } : actFor(s.screen.kind, s.screen.data, pick);
      clicks.push(["act", a]);
      await r.act(a);
    } else {
      inScreen = 0;
      const opts = s.prompt.options;
      let w = opts.map((o) => weight(o, n, LIMIT));
      if (w.every((x) => x === 0)) w = opts.map(() => 1);
      const i = pick.choices(opts.map((_, j) => j), w)[0];
      clicks.push(["choose", i]);
      await r.choose(i);
    }
    snaps.push(r.snapshot());
  }
  return { seed, clicks, snaps, pages: r.pages.map((_, i) => r.page(i)) };
}

function firstDiff(a, b, path = "") {
  if (JSON.stringify(a) === JSON.stringify(b)) return null;
  if (a && b && typeof a === "object" && typeof b === "object") {
    for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
      const d = firstDiff(a[k], b[k], `${path}.${k}`);
      if (d) return d;
    }
  }
  return `${path}: python=${JSON.stringify(a)?.slice(0, 400)} js=${JSON.stringify(b)?.slice(0, 400)}`;
}

test("the in-page runner matches the Python server click for click", async (t) => {
  let py;
  try {
    py = JSON.parse(execFileSync("python3", [new URL("./diff/web.py", import.meta.url).pathname, String(N), String(LIMIT)],
      { encoding: "utf8", maxBuffer: 1 << 30 }));
  } catch {
    t.skip("python3 not available");
    return;
  }
  for (const want of py) {
    const got = JSON.parse(JSON.stringify(await play(want.seed)));
    for (let i = 0; i < want.snaps.length; i++) {
      const d = firstDiff(want.snaps[i], got.snaps[i]);
      if (d) assert.fail(`seed ${want.seed}: snapshot ${i} after ${JSON.stringify(want.clicks[i - 1])} ${d}`);
    }
    assert.equal(got.snaps.length, want.snaps.length, `seed ${want.seed}: click count`);
    const d = firstDiff(want.pages, got.pages);
    if (d) assert.fail(`seed ${want.seed}: page history ${d}`);
  }
});

test("the page's requests: state, choose, act, page, restart", async () => {
  const app = new App(savesFor(), 1);
  let s = await app.request("/api/state");
  assert.equal(s.prompt.title, "[Placeholder title]");
  assert.equal(s.sidebar, null);
  assert.deepEqual(await app.request("/api/choose", { index: 99 }), { error: "no such choice" });
  assert.deepEqual(await app.request("/api/act", { action: { do: "close" } }), { error: "the game isn't waiting for a screen" });
  s = await app.request("/api/choose", { index: 0 });
  assert.ok(s.page.join(" ").includes("A portal has opened"));
  assert.equal(s.sidebar.money, 500);
  assert.equal(s.prompt.title, "What will you do?");
  s = await app.request("/api/choose", { index: s.prompt.options.indexOf("Items") });
  assert.equal(s.screen.kind, "inventory");
  assert.deepEqual(s.prompt, { title: "", options: [], style: "screen" });
  s = await app.request("/api/act", { action: { do: "use", item: "nonsense", member: 0 } });
  assert.ok(s.screen.data.notice.bad);
  s = await app.request("/api/act", { action: { do: "close" } });
  assert.equal(s.screen, null);
  const page = await app.request("/api/page?i=0");
  assert.ok(Array.isArray(page.page));
  s = await app.request("/api/choose", { index: s.prompt.options.indexOf("Quit to title") });
  s = await app.request("/api/choose", { index: 2 });  // Quit
  assert.ok(s.finished);
  s = await app.request("/api/restart", {});
  assert.equal(s.prompt.title, "[Placeholder title]");
  assert.ok(!s.finished);
});
