"""Smoke test for the parsing sandbox (D22). Works against any SANDBOX_MODE.

Checks: 1 parser (synthetic) on 1 PDF: cold call (sandbox start), 5 files in one sandbox (warm < 10 s),
no input files left, sandbox destroyed after the batch (remote), and concurrent batches. Uses only fictional sample data. Exit code 0 = pass.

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
    ap.add_argument("--parallel", type=int, default=3, help="concurrent batches (respect max_concurrent_sandboxes)")
    ap.add_argument("--batch", type=int, default=5, help="files parsed in one sandbox")
    a = ap.parse_args()
    settings = get_settings()
    if a.mode:
        settings = settings.model_copy(update={"sandbox_mode": a.mode})
    sb = make_sandbox(settings)
    payload, expected = sample_pdf()
    print(f"backend: {settings.sandbox_mode} ({type(sb).__name__}); payload {len(payload)} bytes")
    ok = True

    def one(box) -> tuple[float, int]:
        t = time.perf_counter()
        st = statement_from_dict(box.parse(payload, "pdf"), "smoke")
        return time.perf_counter() - t, len(st.transactions)

    try:
        with sb.batch():
            dt, n = one(sb)
            print(f"{'PASS' if n == expected else 'FAIL'}  cold call (incl. sandbox start): {dt * 1000:.0f} ms, "
                  f"{n} rows (expected {expected}){' on ' + sb.provider if getattr(sb, 'provider', '') else ''}")
            ok &= n == expected
            lat = []
            for _ in range(a.batch - 1):
                dt, n = one(sb)
                lat.append(dt)
                ok &= n == expected
            fast = max(lat) < 10.0  # D22 pass bar: under ~10 s per PDF warm
            print(f"{'PASS' if fast and ok else 'FAIL'}  {a.batch} files in one sandbox: warm median "
                  f"{statistics.median(lat) * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms (bar: < 10 s)")
            ok &= fast
            left = sb.leftover_files()
            if left is None:
                print("PASS  file deletion: backend keeps no files")
            else:
                print(f"{'PASS' if not left else 'FAIL'}  file deletion: {len(left)} input file(s) left in the sandbox")
                ok &= not left
        sid = getattr(sb, "last_sandbox_id", "")
        if sid:
            status = sb._req("GET", f"/sandboxes/{sid}").json().get("status")
            gone = status in ("destroyed", "destroying")
            print(f"{'PASS' if gone else 'FAIL'}  sandbox {sid} after batch: {status}")
            ok &= gone

        def batch_of_two(_):
            box = make_sandbox(settings)
            with box.batch():
                return [one(box) for _ in range(2)]

        t0 = time.perf_counter()
        with ThreadPoolExecutor(a.parallel) as ex:
            results = [r for rs in ex.map(batch_of_two, range(a.parallel)) for r in rs]
        wall = time.perf_counter() - t0
        good = all(r[1] == expected for r in results)
        print(f"{'PASS' if good else 'FAIL'}  {a.parallel} concurrent batches x2 files: wall {wall * 1000:.0f} ms, "
              f"max call {max(r[0] for r in results) * 1000:.0f} ms")
        ok &= good
    except SandboxUnavailable as exc:
        print(f"FAIL  sandbox unavailable: {exc}")
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
