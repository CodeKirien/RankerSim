// A random-number generator that matches Python's random.Random exactly (the
// Mersenne Twister, MT19937), so a seed gives the same game in both versions.

const N = 624, M = 397;

export class Random {
  constructor(seed) {
    this.mt = new Uint32Array(N);
    this.mti = N + 1;
    if (seed === undefined || seed === null) {
      const buf = new Uint32Array(4);
      (globalThis.crypto || require("crypto").webcrypto).getRandomValues(buf);
      this.seedArray(Array.from(buf));
    } else {
      this.seed(seed);
    }
  }

  seed(n) {
    n = Math.abs(Math.trunc(n));
    const key = [];
    while (n > 0) { key.push(n % 0x100000000); n = Math.floor(n / 0x100000000); }
    if (!key.length) key.push(0);
    this.seedArray(key);
  }

  initGenrand(s) {
    const mt = this.mt;
    mt[0] = s >>> 0;
    for (let i = 1; i < N; i++) {
      const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
      mt[i] = (Math.imul(1812433253, prev) + i) >>> 0;
    }
    this.mti = N;
  }

  seedArray(key) {
    const mt = this.mt;
    this.initGenrand(19650218);
    let i = 1, j = 0;
    for (let k = Math.max(N, key.length); k > 0; k--) {
      const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
      mt[i] = ((mt[i] ^ Math.imul(prev, 1664525)) + key[j] + j) >>> 0;
      i++; j++;
      if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
      if (j >= key.length) j = 0;
    }
    for (let k = N - 1; k > 0; k--) {
      const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
      mt[i] = ((mt[i] ^ Math.imul(prev, 1566083941)) - i) >>> 0;
      i++;
      if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
    }
    mt[0] = 0x80000000;
    this.mti = N;
  }

  uint32() {
    const mt = this.mt;
    if (this.mti >= N) {
      let kk = 0, y;
      for (; kk < N - M; kk++) {
        y = (mt[kk] & 0x80000000) | (mt[kk + 1] & 0x7fffffff);
        mt[kk] = mt[kk + M] ^ (y >>> 1) ^ (y & 1 ? 0x9908b0df : 0);
      }
      for (; kk < N - 1; kk++) {
        y = (mt[kk] & 0x80000000) | (mt[kk + 1] & 0x7fffffff);
        mt[kk] = mt[kk + (M - N)] ^ (y >>> 1) ^ (y & 1 ? 0x9908b0df : 0);
      }
      y = (mt[N - 1] & 0x80000000) | (mt[0] & 0x7fffffff);
      mt[N - 1] = mt[M - 1] ^ (y >>> 1) ^ (y & 1 ? 0x9908b0df : 0);
      this.mti = 0;
    }
    let y = mt[this.mti++];
    y ^= y >>> 11;
    y ^= (y << 7) & 0x9d2c5680;
    y ^= (y << 15) & 0xefc60000;
    y ^= y >>> 18;
    return y >>> 0;
  }

  /** A float in [0, 1), like Python's random(). */
  random() {
    const a = this.uint32() >>> 5, b = this.uint32() >>> 6;
    return (a * 67108864 + b) / 9007199254740992;
  }

  getrandbits(k) {
    if (k <= 0) return 0;
    if (k > 32) throw new Error("getrandbits above 32 bits is not supported");
    return this.uint32() >>> (32 - k);
  }

  randbelow(n) {
    if (n <= 0) return 0;
    const k = Math.floor(Math.log2(n)) + 1;  // n.bit_length()
    let r = this.getrandbits(k);
    while (r >= n) r = this.getrandbits(k);
    return r;
  }

  randint(a, b) { return a + this.randbelow(b - a + 1); }

  uniform(a, b) { return a + (b - a) * this.random(); }

  choice(seq) {
    if (!seq.length) throw new Error("cannot choose from an empty sequence");
    return seq[this.randbelow(seq.length)];
  }

  /** Python's choices(population, weights, k=1). */
  choices(population, weights = null, k = 1) {
    const n = population.length;
    const out = [];
    if (!weights) {
      for (let i = 0; i < k; i++) out.push(population[Math.floor(this.random() * n)]);
      return out;
    }
    const cum = [];
    let t = 0;
    for (const w of weights) { t += w; cum.push(t); }
    const total = cum[cum.length - 1] + 0.0;
    for (let i = 0; i < k; i++) {
      const x = this.random() * total;
      let lo = 0, hi = n - 1;  // bisect_right(cum, x, 0, n - 1)
      while (lo < hi) { const mid = (lo + hi) >> 1; if (x < cum[mid]) hi = mid; else lo = mid + 1; }
      out.push(population[lo]);
    }
    return out;
  }

  shuffle(arr) {
    for (let i = arr.length - 1; i > 0; i--) {
      const j = this.randbelow(i + 1);
      [arr[i], arr[j]] = [arr[j], arr[i]];
    }
    return arr;
  }
}
