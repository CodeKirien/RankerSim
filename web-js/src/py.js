// Small helpers so the JavaScript game rounds and prints numbers exactly the way
// the Python version did.

/** Python's round(): halves go to the even neighbour. */
export function round(x, nd = 0) {
  if (!Number.isFinite(x)) return x;
  if (nd === 0) {
    const f = Math.floor(x), d = x - f;
    if (d > 0.5) return f + 1;
    if (d < 0.5) return f;
    return f % 2 === 0 ? f : f + 1;
  }
  return Number(fixed(x, nd));
}

/** Python's f"{x:.{nd}f}": correctly rounded, exact halves to even. */
export function fixed(x, nd = 0) {
  if (!Number.isFinite(x)) return String(x);
  const neg = x < 0 || Object.is(x, -0);
  const ax = Math.abs(x);
  const exact = ax.toFixed(100);              // the double's exact decimal value
  const dot = exact.indexOf(".");
  const tail = exact.slice(dot + 1 + nd);
  let s;
  if (/^50*$/.test(tail)) {                    // an exact tie: round half to even
    const kept = exact.slice(0, dot + 1 + nd).replace(/\.$/, "");
    const lastDigit = Number(kept.replace(".", "").slice(-1));
    s = lastDigit % 2 === 0 ? kept : ax.toFixed(nd);
  } else {
    s = ax.toFixed(nd);
  }
  if (neg && Number(s) !== 0) s = "-" + s;
  else if (neg && x !== 0) s = "-" + s;
  return s;
}

/** Python's f"{x:g}" (6 significant digits, no trailing zeros). */
export function g(x, prec = 6) {
  if (x === 0) return Object.is(x, -0) ? "-0" : "0";
  if (!Number.isFinite(x)) return x > 0 ? "inf" : x < 0 ? "-inf" : "nan";
  let e = Number(Math.abs(x).toExponential(prec - 1).split("e")[1]);
  if (e < -4 || e >= prec) {
    let [m, ex] = x.toExponential(prec - 1).split("e");
    if (m.includes(".")) m = m.replace(/0+$/, "").replace(/\.$/, "");
    const n = Number(ex);
    return `${m}e${n < 0 ? "-" : "+"}${String(Math.abs(n)).padStart(2, "0")}`;
  }
  let s = fixed(x, Math.max(0, prec - 1 - e));
  if (s.includes(".")) s = s.replace(/0+$/, "").replace(/\.$/, "");
  return s;
}

/** Python's str(float) / str(int) for numbers that came from game math. */
export function str(x) {
  if (Number.isInteger(x) && !Object.is(x, -0)) return String(x);
  return String(x);
}

export const floordiv = (a, b) => Math.floor(a / b);
export const mod = (a, b) => ((a % b) + b) % b;
/** Python 3.12+ sum(): Neumaier-compensated, so it matches the Python game to the last bit. */
export function sum(xs) {
  let f = 0.0, c = 0.0;
  for (const x of xs) {
    const t = f + x;
    if (Math.abs(f) >= Math.abs(x)) c += (f - t) + x;
    else c += (x - t) + f;
    f = t;
  }
  if (c && Number.isFinite(c)) f += c;
  return f;
}
export const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
export const range = (a, b) => {
  if (b === undefined) { b = a; a = 0; }
  const out = [];
  for (let i = a; i < b; i++) out.push(i);
  return out;
};
export const title = (s) => String(s).replace(/[A-Za-z]+('[A-Za-z]+)?/g,
  (w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase());
export const capitalize = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : s);

/** A dict that reads missing keys as 0, like collections.Counter / defaultdict(int). */
export class Counter extends Map {
  constructor(entries) { super(entries instanceof Map ? entries : Object.entries(entries || {})); }
  get(k) { return super.has(k) ? super.get(k) : 0; }
  add(k, n = 1) { this.set(k, this.get(k) + n); return this; }
  toJSON() { return Object.fromEntries(this); }
}

/** Deep copy of plain data (objects, arrays, Maps, Sets). */
export function clone(x) { return structuredClone(x); }
