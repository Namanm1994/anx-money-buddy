"""Smoke test for the parsing sandbox (D22). Works against any SANDBOX_MODE.

Checks: 1 parser (synthetic) on 1 PDF, cold and warm latency, 5 parallel calls, and that the
backend left no files behind. Uses only fictional sample data. Exit code 0 = pass.

    python scripts/sandbox_smoke.py                      # uses SANDBOX_MODE from .env
    python scripts/sandbox_smoke.py --mode local-subprocess
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fincore.config import get_settings  # noqa: E402
from fincore.sample_data import generate  # noqa: E402
from fincore.sandbox import SandboxUnavailable, make_sandbox  # noqa: E402
from fincore.serialize import statement_from_dict  # noqa: E402


def sample_pdf() -> tuple[bytes, int]:
    from scripts.render_sample_pdfs import render
    _, text = generate()[0]
    expected = sum(1 for line in text.splitlines() if line.startswith("TXN |") and "| DATE |" not in line)
    return render(text, None), expected


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["remote", "local-subprocess", "off"])
    ap.add_argument("--parallel", type=int, default=5)
    a = ap.parse_args()
    settings = get_settings()
    if a.mode:
        settings = settings.model_copy(update={"sandbox_mode": a.mode})
    sb = make_sandbox(settings)
    payload, expected = sample_pdf()
    print(f"backend: {settings.sandbox_mode} ({type(sb).__name__}); payload {len(payload)} bytes")
    ok = True

    def one() -> tuple[float, int]:
        t = time.perf_counter()
        st = statement_from_dict(sb.parse(payload, "pdf"), "smoke")
        return time.perf_counter() - t, len(st.transactions)

    try:
        dt, n = one()
    except SandboxUnavailable as exc:
        print(f"FAIL  sandbox unavailable: {exc}")
        return 2
    print(f"{'PASS' if n == expected else 'FAIL'}  cold call: {dt * 1000:.0f} ms, {n} rows (expected {expected})")
    ok &= n == expected
    dt, n = one()
    fast = dt < 10.0  # D22 pass bar: under ~10 s per PDF warm
    print(f"{'PASS' if n == expected and fast else 'FAIL'}  warm call: {dt * 1000:.0f} ms (bar: < 10 s)")
    ok &= n == expected and fast

    t0 = time.perf_counter()
    with ThreadPoolExecutor(a.parallel) as ex:
        results = list(ex.map(lambda _: one(), range(a.parallel)))
    wall = time.perf_counter() - t0
    lat = [r[0] for r in results]
    good = all(r[1] == expected for r in results)
    print(f"{'PASS' if good else 'FAIL'}  {a.parallel} parallel: wall {wall * 1000:.0f} ms, "
          f"median {statistics.median(lat) * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    ok &= good

    try:
        left = sb.leftover_files()
    except SandboxUnavailable as exc:
        print(f"FAIL  file deletion check: {exc}")
        return 2
    if left is None:
        print("PASS  file deletion: backend keeps no files")
    else:
        print(f"{'PASS' if not left else 'FAIL'}  file deletion: {len(left)} file(s) left behind")
        ok &= not left
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
