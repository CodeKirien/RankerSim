// Effects: the sleep fade with its little melody, and the sound switch.
"use strict";

const FX = (() => {
  const FADE_MS = 700, HOLD_MS = 2000, BACK_MS = 1000;
  let audio = null;
  let active = false;
  let soundOn = localStorage.getItem("rankersim.sound") !== "off";

  function ctx() {
    if (!audio) {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return null;
      audio = new C();
    }
    if (audio.state === "suspended") audio.resume();
    return audio;
  }

  // A soft music-box lullaby: a falling arpeggio over a low drone, with a gentle echo.
  function lullaby() {
    const a = soundOn && ctx();
    if (!a) return;
    const t0 = a.currentTime + 0.25;
    const out = a.createGain();
    out.gain.value = 0.16;
    const echo = a.createDelay();
    echo.delayTime.value = 0.32;
    const fb = a.createGain();
    fb.gain.value = 0.28;
    const wet = a.createGain();
    wet.gain.value = 0.35;
    out.connect(a.destination);
    out.connect(echo); echo.connect(fb); fb.connect(echo); echo.connect(wet); wet.connect(a.destination);

    const hz = (n) => 440 * Math.pow(2, (n - 69) / 12);
    const note = (midi, at, len, vol = 1, type = "triangle") => {
      const o = a.createOscillator(), g = a.createGain();
      o.type = type;
      o.frequency.value = hz(midi);
      g.gain.setValueAtTime(0, t0 + at);
      g.gain.linearRampToValueAtTime(0.9 * vol, t0 + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.001, t0 + at + len);
      o.connect(g); g.connect(out);
      o.start(t0 + at); o.stop(t0 + at + len + 0.05);
    };
    // E G C' B  G E D C  (a slow, sleepy turn), then a low C to settle.
    const tune = [76, 79, 84, 83, 79, 76, 74, 72];
    tune.forEach((n, i) => note(n, i * 0.28, 1.1, i === 7 ? 1 : 0.8));
    note(60, 0, 2.6, 0.35, "sine");
    note(67, 1.12, 1.6, 0.25, "sine");
    note(48, 2.24, 1.8, 0.4, "sine");
  }

  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // Fade to black, show where the night went, play the tune, then fade back in.
  async function sleep(ev) {
    const el = document.getElementById("fade");
    active = true;
    el.querySelector(".fade-from").textContent = ev.before || "";
    el.querySelector(".fade-to").textContent = ev.after || "";
    el.hidden = false;
    el.classList.remove("show", "lift");
    void el.offsetWidth;
    el.style.setProperty("--fade", `${FADE_MS}ms`);
    el.classList.add("show");
    lullaby();
    let skip = null;
    const skipped = new Promise((r) => { skip = r; });
    el.onclick = () => skip();
    await Promise.race([wait(FADE_MS + HOLD_MS), skipped]);
    el.style.setProperty("--fade", `${BACK_MS}ms`);
    el.classList.add("lift");
    await wait(BACK_MS);
    el.hidden = true;
    el.classList.remove("show", "lift");
    el.onclick = null;
    active = false;
  }

  function setSound(on) {
    soundOn = on;
    localStorage.setItem("rankersim.sound", on ? "on" : "off");
    if (on) ctx();
  }

  return {
    sleep, setSound, lullaby,
    get busy() { return active; },
    get sound() { return soundOn; },
  };
})();
