"""Qualify each LLM route before it joins the pool (D23): run the scripted questions on the
fictional sample data through the full agent (guard, placeholders, validator, caps) and report
per-question status and call counts. A route passes when every answer comes back "ok".

    python scripts/check_llm_routes.py             # all routes in LLM_ROUTES
    python scripts/check_llm_routes.py --route groq --limit 3

Spends real LLM requests (about 3-4 per question). Keys come from the env vars named in
LLM_ROUTES and are never printed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fincore.agent import run_chat_turn  # noqa: E402
from fincore.config import get_settings  # noqa: E402
from fincore.eval_questions import QUESTIONS  # noqa: E402
from fincore.llm.pool import PooledClient, ProviderPool, parse_routes  # noqa: E402
from fincore.sample_data import SAMPLE_PROFILE, load_sample  # noqa: E402
from fincore.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--route")
    ap.add_argument("--limit", type=int, default=len(QUESTIONS))
    a = ap.parse_args()
    settings = get_settings()
    routes = [r for r in parse_routes(settings.llm_routes) if not a.route or r.name == a.route]
    store = Store(":memory:")
    load_sample(store)
    all_ok = True
    for route in routes:
        pool = ProviderPool([route], settings.llm_timeout_s, switch_at=1.01)
        print(f"\n== {route.name} ({route.model})")
        passed = 0
        for q in QUESTIONS[:a.limit]:
            res = run_chat_turn(store, PooledClient(pool), q, settings, SAMPLE_PROFILE.names, SAMPLE_PROFILE)
            c = res.counts
            print(f"  {res.status:8} llm={c.get('llm_calls')} tools={c.get('tool_calls')} "
                  f"{c.get('seconds')}s  {q}" + (f"  [{res.notice}]" if res.status != "ok" else ""))
            passed += res.status == "ok"
        verdict = passed == min(a.limit, len(QUESTIONS))
        all_ok &= verdict
        print(f"  -> {'PASS' if verdict else 'FAIL'} ({passed}/{min(a.limit, len(QUESTIONS))})")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
