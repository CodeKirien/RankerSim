// Starts the game inside the page and hands it to app.js. The game data loads
// first (src/data.js); saves live in this browser's localStorage.
import { LocalStorage, MemoryStorage, SaveManager } from "../game/saves.js";
import { App } from "./runner.js";

function storage() {
  try {
    const probe = "rankersim:probe";
    localStorage.setItem(probe, "1");
    localStorage.removeItem(probe);
    return new LocalStorage("rankersim:");
  } catch {
    return new MemoryStorage();  // private browsing with storage blocked: saves last until the tab closes
  }
}

try {
  window.gameReady(new App(new SaveManager(storage())));
} catch (e) {
  console.error(e);
  window.gameFailed(e);
}
