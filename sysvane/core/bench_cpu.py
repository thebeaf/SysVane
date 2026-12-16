"""CPU benchmark: fixed workloads timed on one core, then on every logical core at once.

This module must stay free of Qt imports: worker processes import it on Windows (spawn).
Scores are relative: 1000 points per sub-test = one core of the 2.1 GHz Xeon cloud VM the
benchmark was calibrated on. A modern desktop core typically lands around 1800-2600.
"""
from __future__ import annotations

import hashlib
import os
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

# units/second measured on the reference core -> 1000 points
REFERENCE = {"integer": 770.0, "float": 390.0, "hash": 1275.0, "compress": 230.0}
SUBTESTS = [
    ("integer", "Integer (prime sieve)", "sieves/s"),
    ("float", "Floating point (fractal)", "frames/s"),
    ("hash", "Hashing (SHA-256)", "MB/s"),
    ("compress", "Compression (zlib)", "MB/s"),
]

_HASH_BUF = os.urandom(1 << 20)                                   # 1 MiB
_ZIP_BUF = (b"SysVane benchmark " * 2000 + os.urandom(16384)) * 4  # ~208 KiB, partly compressible


def _integer_unit() -> float:
    n = 30000
    sieve = bytearray([1]) * (n + 1)
    sieve[0] = sieve[1] = 0
    i = 2
    while i * i <= n:
        if sieve[i]:
            sieve[i * i:: i] = bytes(len(range(i * i, n + 1, i)))
        i += 1
    # pure-python loop as well, so interpreter speed counts
    total = 0
    for k in range(2, 20000):
        if sieve[k]:
            total = (total * 31 + k) % 1000003
        else:
            total ^= k & 0xFF
    return 1.0


def _float_unit() -> float:
    w, h, it = 48, 32, 60
    count = 0
    for y in range(h):
        ci = (y / h) * 2.4 - 1.2
        for x in range(w):
            cr = (x / w) * 3.2 - 2.2
            zr = zi = 0.0
            n = 0
            while n < it and zr * zr + zi * zi < 4.0:
                zr, zi = zr * zr - zi * zi + cr, 2.0 * zr * zi + ci
                n += 1
            count += n
    return 1.0


def _hash_unit() -> float:
    hashlib.sha256(_HASH_BUF).digest()
    return len(_HASH_BUF) / 1e6


def _zip_unit() -> float:
    zlib.compress(_ZIP_BUF, 6)
    return len(_ZIP_BUF) / 1e6


_UNITS = {"integer": _integer_unit, "float": _float_unit, "hash": _hash_unit, "compress": _zip_unit}


def run_subtest(name: str, seconds: float) -> float:
    """Run one workload repeatedly for `seconds`; return units (or MB) per second."""
    fn = _UNITS[name]
    fn()                                   # warm up
    done = 0.0
    t0 = time.perf_counter()
    end = t0 + seconds
    while True:
        done += fn()
        now = time.perf_counter()
        if now >= end:
            return done / (now - t0)


def _worker(seconds_each: float, start_at: float) -> dict[str, float]:
    """Runs in a child process: wait for the common start time, then every subtest."""
    delay = start_at - time.time()
    if delay > 0:
        time.sleep(delay)
    return {name: run_subtest(name, seconds_each) for name, _l, _u in SUBTESTS}


def points(name: str, rate: float) -> int:
    return round(rate / REFERENCE[name] * 1000)


def _geomean(values: list[float]) -> float:
    vals = [max(v, 1e-9) for v in values]
    prod = 1.0
    for v in vals:
        prod *= v
    return prod ** (1 / len(vals))


@dataclass
class CpuResult:
    single: int
    multi: int
    threads: int
    single_rates: dict[str, float] = field(default_factory=dict)
    multi_rates: dict[str, float] = field(default_factory=dict)

    @property
    def scaling(self) -> float:
        return self.multi / self.single if self.single else 0.0


def run_cpu_benchmark(seconds_each: float = 2.5, threads: int | None = None,
                      progress: Callable[[dict], None] | None = None) -> CpuResult:
    report = progress or (lambda _d: None)
    threads = threads or os.cpu_count() or 1
    n = len(SUBTESTS)
    single_rates: dict[str, float] = {}
    for i, (name, title, unit) in enumerate(SUBTESTS):
        report({"phase": "single", "test": name, "fraction": i / (2 * n), "text": f"Single-core: {title}"})
        rate = run_subtest(name, seconds_each)
        single_rates[name] = rate
        report({"phase": "single", "test": name, "rate": rate, "points": points(name, rate),
                "fraction": (i + 1) / (2 * n)})
    single = round(_geomean([points(k, v) for k, v in single_rates.items()]))

    report({"phase": "multi", "fraction": 0.5, "text": f"Starting {threads} worker processes…"})
    spawn_allowance = 2.0 + threads * 0.15          # Windows starts processes slowly
    start_at = time.time() + spawn_allowance
    with ProcessPoolExecutor(max_workers=threads) as pool:
        futures = [pool.submit(_worker, seconds_each, start_at) for _ in range(threads)]
        total = spawn_allowance + seconds_each * n
        t0 = time.time()
        while not all(f.done() for f in futures):
            el = time.time() - t0
            frac = 0.5 + 0.5 * min(el / total, 0.99)
            if el < spawn_allowance:
                text = f"Starting {threads} worker processes…"
            else:
                idx = min(int((el - spawn_allowance) // seconds_each), n - 1)
                text = f"All cores ({threads} threads): {SUBTESTS[idx][1]}"
            report({"phase": "multi", "fraction": frac, "text": text})
            time.sleep(0.2)
        results = [f.result() for f in futures]
    multi_rates = {name: sum(r[name] for r in results) for name, _l, _u in SUBTESTS}
    multi = round(_geomean([points(k, v) for k, v in multi_rates.items()]))
    report({"phase": "done", "fraction": 1.0, "text": "Done"})
    return CpuResult(single, multi, threads, single_rates, multi_rates)
