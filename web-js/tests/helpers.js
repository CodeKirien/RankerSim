import assert from "node:assert/strict";

export { assert };

/** pytest.approx: relative 1e-6 by default, or an absolute / relative tolerance. */
export function approx(got, want, { abs = null, rel = null } = {}) {
  const tol = abs !== null ? abs : rel !== null ? rel * Math.abs(want) : Math.max(1e-6 * Math.abs(want), 1e-12);
  assert.ok(Math.abs(got - want) <= tol, `expected ${got} to be about ${want} (±${tol})`);
}
