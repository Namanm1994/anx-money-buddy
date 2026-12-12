"""Deterministic stand-in for a real model (LLM_PROVIDER=fake).

Lets the whole app, the demo and the tests run before an API key exists (P4/P5
parked). It behaves like a well-behaved tool-calling model: round 1 checks data
coverage, round 2 calls the tools the question needs, then it answers using only
{fN} placeholders. It never types a digit, so it always passes the validator.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fincore.llm.client import LLMResponse, ToolCall

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]


def _ph(fact: Any) -> str:
    return "{" + fact["id"] + "}" if isinstance(fact, dict) and "id" in fact else "?"


def _tool_results(messages: list[dict]) -> dict[str, Any]:
    names = {}
    for m in messages:
        for tc in m.get("tool_calls") or []:
            names[tc["id"]] = tc["function"]["name"]
    out: dict[str, Any] = {}
    for m in messages:
        if m.get("role") == "tool":
            try:
                out[names.get(m.get("tool_call_id"), "?")] = json.loads(m.get("content") or "{}")
            except ValueError:
                pass
    return out


def _question(messages: list[dict]) -> str:
    users = [m for m in messages if m.get("role") == "user"]
    return (users[0].get("content") or "") if users else ""


def _months_in_question(q: str, coverage: dict) -> list[str]:
    available = [(m["display"], m.get("value")) for m in coverage.get("months", [])]
    found = []
    for idx, name in enumerate(MONTHS):
        if re.search(rf"\b{name}\b|\b{name[:3]}\b", q):
            for display, _ in available:
                if display.lower().startswith(name):
                    found.append(display)
    return found


def _display_to_ym(display: str) -> str:
    name, year = display.split()
    return f"{year}-{MONTHS.index(name.lower()) + 1:02d}"


def _plan(q: str, coverage: dict) -> list[tuple[str, dict]]:
    months = [m["display"] for m in coverage.get("months", [])]
    named = _months_in_question(q, coverage)
    if "check-up" in q:
        return [("get_money_checkup", {})]
    if "overview" in q:
        return [("get_cash_flow", {"period": "all"}), ("get_spend_summary", {"period": "all"})]
    if any(w in q for w in ("save more", "analyse", "analyze", "savings report", "how can i save")):
        return [("generate_savings_report", {})]
    if any(w in q for w in ("subscription", "overlap", "recurring", "streaming")):
        return [("find_subscriptions", {})]
    if any(w in q for w in ("jump", "increase", "compare", " vs ", "versus", "went up", "why did")) and months:
        b = named[-1] if named else months[-1]
        idx = months.index(b)
        a = named[0] if len(named) >= 2 else (months[idx - 1] if idx > 0 else b)
        return [("compare_periods", {"month_a": _display_to_ym(a), "month_b": _display_to_ym(b)})]
    if any(w in q for w in ("portfolio", "holding", "mutual fund", "invested in")):
        return [("get_portfolio_summary", {})]
    if any(w in q for w in ("project", "if i invest", "grow", "sip of")):
        nums = re.findall(r"\d[\d,]*", q)
        amount = int(nums[0].replace(",", "")) if nums else 10000
        years = int(nums[1]) if len(nums) > 1 else 10
        return [("project_savings", {"monthly_amount": amount, "years": years})]
    if any(w in q for w in ("transaction", "show me", "list")):
        cat = None
        for c in ("food", "shopping", "groceries", "transport", "rent", "subscriptions", "fees"):
            if c in q:
                cat = {"food": "Food & Dining", "fees": "Fees & Charges"}.get(c, c.title())
        args: dict[str, Any] = {"limit": 10}
        if cat:
            args["category"] = cat
        if named:
            args["month"] = _display_to_ym(named[-1])
        return [("get_transactions", args)]
    if any(w in q for w in ("income", "cash flow", "savings rate", "earn")):
        return [("get_cash_flow", {"period": "all"})]
    # "where am I leaking money?" and anything general
    period = _display_to_ym(named[-1]) if named else "all"
    return [("get_cash_flow", {"period": period}), ("get_spend_summary", {"period": period}), ("find_subscriptions", {})]


# ------------------------------------------------------------------ answer writers
def _answer_compare(r: dict) -> str:
    lines = [f"Spending went from {_ph(r['total_a'])} in {r['month_a']} to {_ph(r['total_b'])} in {r['month_b']}, "
             f"a change of {_ph(r['total_change'])} ({_ph(r['total_change_pct'])})."]
    if r.get("biggest_increases"):
        lines.append("\nBiggest increases:")
        for row in r["biggest_increases"]:
            extra = f" ({_ph(row['change_pct'])})" if "change_pct" in row else ""
            lines.append(f"- {row['category']}: up {_ph(row['change'])}{extra}, from {_ph(row['month_a'])} to {_ph(row['month_b'])}")
    if r.get("biggest_decreases"):
        lines.append("\nBiggest decreases:")
        for row in r["biggest_decreases"]:
            lines.append(f"- {row['category']}: {_ph(row['change'])}")
    if r.get("new_merchants"):
        lines.append("\nNew this month: " + ", ".join(f"{m['merchant']} ({_ph(m['amount'])})" for m in r["new_merchants"]))
    return "\n".join(lines)


def _answer_subs(r: dict) -> str:
    lines = [f"Your recurring payments cost {_ph(r['total_monthly'])} a month ({_ph(r['total_yearly'])} a year):"]
    for s in r.get("subscriptions", [])[:8]:
        flag = " (overlaps)" if s.get("in_overlap") else ""
        lines.append(f"- {s['name']} ({s['frequency']}): {_ph(s['monthly_cost'])} per month{flag}")
    for o in r.get("overlaps", []):
        lines.append(f"\n{o['group']} overlap: {', '.join(o['services'])} together cost {_ph(o['monthly_cost'])} a month. "
                     f"Keeping just one would save {_ph(o['yearly_saving_if_keep_one'])} a year.")
    return "\n".join(lines)


def _answer_flow(r: dict) -> str:
    return (f"Over this period you earned {_ph(r['income'])}, spent {_ph(r['spend'])} and saved {_ph(r['saved'])}, "
            f"a savings rate of {_ph(r['savings_rate'])}. You also invested {_ph(r['invested'])}. "
            f"Card bills of {_ph(r['liabilities_paid'])} are not counted as spending, because the card purchases already are.")


def _answer_spend(r: dict) -> str:
    cats = r.get("categories", [])[:4]
    if not cats:
        return "There is no spending in that period."
    parts = [f"{c['category']} {_ph(c['amount'])} ({_ph(c['share'])})" for c in cats]
    return "Where the money went: " + "; ".join(parts) + "."


def _answer_portfolio(r: dict) -> str:
    if not r.get("loaded"):
        return "No investment holdings are loaded yet."
    alloc = ", ".join(f"{a['asset_class']} {_ph(a['share'])}" for a in r.get("allocation", []))
    return (f"Your funds are worth {_ph(r['current_value'])} against {_ph(r['invested'])} invested, "
            f"a gain of {_ph(r['gain'])} ({_ph(r['gain_pct'])}). Allocation: {alloc}. "
            f"From your bank statements you invest about {_ph(r['monthly_sip_average'])} a month.")


def _answer_project(r: dict) -> str:
    verdict = "fits within" if r.get("affordable") else "is more than"
    return (f"Investing {_ph(r['monthly_amount'])} a month for {_ph(r['years'])} years at an assumed "
            f"{_ph(r['assumed_annual_return'])} a year grows to about {_ph(r['projected_value'])} "
            f"({_ph(r['total_invested'])} put in, {_ph(r['projected_gain'])} growth). That {verdict} your average "
            f"monthly surplus of {_ph(r['average_monthly_surplus'])} ({_ph(r['share_of_surplus'])} of it). "
            "Returns are an assumption, not a forecast.")


def _answer_txns(r: dict) -> str:
    lines = [f"{_ph(r['matched'])} matching transactions, totalling {_ph(r['total'])}. The largest:"]
    for t in r.get("transactions", [])[:6]:
        lines.append(f"- {t.get('merchant') or t['category']}: {_ph(t['amount'])}")
    return "\n".join(lines)


WRITERS = {
    "get_cash_flow": _answer_flow, "get_spend_summary": _answer_spend,
    "compare_periods": _answer_compare, "find_subscriptions": _answer_subs, "get_portfolio_summary": _answer_portfolio,
    "project_savings": _answer_project, "get_transactions": _answer_txns,
}


def _answer_report_tool(r: dict) -> str:
    cf = r.get("cash_flow", {})
    lines = [f"You saved {_ph(cf.get('saved'))} of {_ph(cf.get('income'))} earned ({_ph(cf.get('savings_rate'))}). "
             "The biggest opportunities:"]
    for o in r.get("opportunities", [])[:4]:
        saving = f": about {_ph(o['yearly_saving'])} a year" if o.get("yearly_saving") else ""
        lines.append(f"- {o['title']}{saving}")
    return "\n".join(lines)


WRITERS["generate_savings_report"] = _answer_report_tool


def _answer_checkup(r: dict) -> str:
    """Three action bullets, most urgent first (Dec 12 redesign)."""
    bullets: list[str] = []
    for c in r.get("card_dues", []):
        if "due_date" in c:
            minimum = f", not just the minimum of {_ph(c['min_due'])}" if "min_due" in c else ""
            bullets.append(f"- Your {c['account_id']} bill of {_ph(c['total_due'])} is due on {_ph(c['due_date'])}: "
                           f"pay the full amount{minimum}, to avoid interest.")
    fees = r.get("fees", {})
    if fees.get("items"):
        bullets.append(f"- You paid {_ph(fees['total'])} in fees and interest, about {_ph(fees['yearly_pace'])} a year "
                       "at this pace: turn on autopay for the full card bill to stop late fees.")
    subs = r.get("subscriptions", {})
    for o in subs.get("overlaps", [])[:1]:
        bullets.append(f"- You pay for overlapping {o['group'].lower()} services: keeping just one saves about "
                       f"{_ph(o['yearly_saving'])} a year.")
    for pr in subs.get("price_rises", [])[:1]:
        bullets.append(f"- {pr['name']} went up from {_ph(pr['from'])} to {_ph(pr['to'])}: check you still use it.")
    for ch in r.get("changes", [])[:1]:
        if ch["direction"] == "up":
            bullets.append(f"- {ch['category']} is {_ph(ch['change'])} above your usual month: set a monthly limit.")
    cushion = r.get("cushion")
    if cushion:
        bullets.append(f"- Your savings cover {_ph(cushion['months'])} of spending; aim for six months.")
    return "\n".join(bullets[:3]) if bullets else "Everything looks in order this month."


WRITERS["get_money_checkup"] = _answer_checkup


def _chart_calls(results: dict) -> list[ToolCall]:
    calls: list[tuple[str, dict]] = []
    if "get_cash_flow" in results and results["get_cash_flow"].get("by_month"):
        rows = results["get_cash_flow"]["by_month"]
        calls.append(("render_chart", {"kind": "bar", "title": "Spending by month",
                                       "fact_ids": [r["spend"]["id"] for r in rows],
                                       "labels": [r["month"]["display"] for r in rows]}))
    if "get_spend_summary" in results and results["get_spend_summary"].get("categories"):
        cats = results["get_spend_summary"]["categories"][:6]
        calls.append(("render_chart", {"kind": "hbar", "title": "Top spending categories",
                                       "fact_ids": [c["amount"]["id"] for c in cats],
                                       "labels": [c["category"] for c in cats]}))
    if "compare_periods" in results:
        r = results["compare_periods"]
        rows = (r.get("biggest_increases") or []) + (r.get("biggest_decreases") or [])
        if rows:
            calls.append(("render_chart", {"kind": "hbar", "title": f"Change from {r['month_a']} to {r['month_b']}",
                                           "fact_ids": [x["change"]["id"] for x in rows],
                                           "labels": [x["category"] for x in rows]}))
    if "find_subscriptions" in results and results["find_subscriptions"].get("subscriptions"):
        subs = results["find_subscriptions"]["subscriptions"][:8]
        calls.append(("render_chart", {"kind": "hbar", "title": "Recurring payments per month",
                                       "fact_ids": [x["monthly_cost"]["id"] for x in subs],
                                       "labels": [x["name"] for x in subs]}))
    return [ToolCall(f"chart_{i}", n, a) for i, (n, a) in enumerate(calls[:2])]


def _report(payload: dict) -> str:
    cf = payload.get("cash_flow", {})
    lines = ["## Summary",
             f"You earned {_ph(cf.get('income'))}, spent {_ph(cf.get('spend'))} and saved {_ph(cf.get('saved'))} "
             f"over the period covered, a savings rate of {_ph(cf.get('savings_rate'))}.", "", "## Where you can save"]
    for i, o in enumerate(payload.get("opportunities", []), start=1):
        saving = f" Potential saving: {_ph(o['yearly_saving'])} a year." if o.get("yearly_saving") else ""
        lines.append(f"{i}. **{o['title']}.** {o['detail']}{saving}")
    lines += ["", "## Next steps", "- Review the overlapping subscriptions and cancel the ones you use least.",
              "- Set a monthly cap for the categories that grew fastest.",
              "- Move part of the monthly surplus into your existing investments on salary day."]
    return "\n".join(lines)


_CATEGORY_HINTS = [("Fees & Charges", ("SURCHARGE", "FEE", "CHARGE", "PENALTY")),
                   ("Food & Dining", ("CAFE", "RESTAURANT", "KITCHEN", "BAKERY", "DHABA")),
                   ("Groceries", ("MART", "GROCER", "SUPERMARKET", "KIRANA")),
                   ("Health", ("PHARMA", "CLINIC", "HOSPITAL", "MEDICAL")),
                   ("Transport", ("METRO", "CAB", "TAXI", "PARKING"))]


def _plan_line(q: str) -> str:
    """D24: the fake brain's one-line plan (words only, no numbers)."""
    if "check-up" in q:
        step = "run the money check-up → pick the three most urgent actions"
    elif "overview" in q:
        step = "summarise cash flow and spending → chart the months"
    elif "subscription" in q or "overlap" in q:
        step = "find recurring payments → group overlaps"
    elif "jump" in q or "compare" in q:
        step = "compare that month with the one before → drill into the biggest mover"
    elif "leak" in q or "save" in q:
        step = "check fees, subscriptions and the biggest categories → rank savings"
    else:
        step = "pick the tool that answers it → explain"
    return f"check coverage → {step}"


def _guess_category(name: str) -> str:
    up = name.upper()
    return next((cat for cat, words in _CATEGORY_HINTS if any(w in up for w in words)), "unknown")


class FakeLLM:
    model = "fake-demo-brain"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, timeout: float | None = None) -> LLMResponse:
        system = messages[0].get("content", "") if messages else ""
        if "MODE: CATEGORIZE" in system:
            names = json.loads(messages[-1]["content"].split("\n", 1)[1])
            return LLMResponse(content=json.dumps({n: _guess_category(n) for n in names}))
        if "MODE: REPORT" in system:
            payload = json.loads(messages[-1]["content"].split("DATA:", 1)[1])
            return LLMResponse(content=_report(payload))
        q = _question(messages).lower()
        results = _tool_results(messages)
        n_calls = sum(len(m.get("tool_calls") or []) for m in messages)
        if tools and "list_data_coverage" not in results and n_calls == 0:
            return LLMResponse("PLAN: " + _plan_line(q), [ToolCall("call_1", "list_data_coverage", {})])
        if tools and len(results) == 1 and "list_data_coverage" in results:
            plan = _plan(q, results["list_data_coverage"])
            return LLMResponse(None, [ToolCall(f"call_{i + 2}", name, args) for i, (name, args) in enumerate(plan)])
        tool_names = {t["function"]["name"] for t in tools or []}
        if tools and "render_chart" in tool_names and "render_chart" not in results:
            charts = _chart_calls(results)
            if charts:
                return LLMResponse(None, charts)
        parts = []
        for name, writer in WRITERS.items():
            if name in results and "error" not in results[name]:
                try:
                    parts.append(writer(results[name]))
                except (KeyError, TypeError):
                    continue
        cov = results.get("list_data_coverage", {})
        if cov.get("warnings") and "check-up" not in q:
            parts.append("Note: " + " ".join(cov["warnings"]))
        if not parts:
            return LLMResponse("I could not find data for that. Try asking about a month that has statements.")
        if "overview" in q or "check-up" in q:
            parts.append("Suggested questions:\n- Where am I leaking money?\n- Which subscriptions overlap?\n"
                         "- Why did spending jump in October?")
        return LLMResponse("\n\n".join(parts))
