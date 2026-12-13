"""generate_savings_report (D14): fixed analyses -> savings opportunities computed by
code -> ONE LLM call for the wording -> placeholder validator -> raw-facts fallback.

Shared by the "Analyze" button and the chat. Cached on facts digest + model +
prompt version (F15). Not on the public MCP list: it makes our own LLM call.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal

from fincore.config import PROMPT_VERSION
from fincore.facts import FactSheet
from fincore.guard import GuardBlocked, OutboundGuard
from fincore.llm.client import GuardedLLM, LLMClient, LLMError
from fincore.money import ZERO, pct, q2
from fincore.store import Store
from fincore.tools import (Ctx, coverage_months, compare_periods, find_subscriptions, get_cash_flow,
                           get_spend_summary, list_data_coverage)
from fincore.agent import _compact
from fincore.output_guard import check_answer, with_disclaimer
from fincore.redact import TOKEN_RE
from fincore.validator import raw_facts_fallback, validate

REPORT_SYSTEM = """MODE: REPORT
You write a short savings report for the user from the DATA block.
- Every number must be written only as its placeholder, e.g. {f7}. Never type digits yourself.
- Do no arithmetic. Use only the opportunities and figures given.
- Structure: "## Summary" (two sentences), "## Where you can save" (numbered list, one item per opportunity,
  biggest saving first), "## Next steps" (three bullets).
- Do not recommend specific new funds, stocks or products. You are not a licensed adviser.
- If cash_flow has "overspent", spending was above income: say so with that figure. Never call savings negative."""

FOOD_CUT = Decimal("0.25")
SAVINGS_RATE_TARGET = Decimal("20")


@dataclass
class ReportResult:
    report: str
    status: str  # ok | fallback | blocked | error | empty
    notice: str = ""
    opportunities: list[dict] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    cached: bool = False
    blocked: dict | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _dec(fact: dict) -> Decimal:
    return Decimal(fact["value"])


def build_opportunities(ctx: Ctx, data: dict) -> list[dict]:
    """Deterministic savings ideas. Each carries fact refs, so the UI and the LLM cite exact numbers."""
    f = ctx.facts
    ops: list[dict] = []
    months, complete = coverage_months(ctx.store)
    n_months = max(len(complete or months), 1)

    for o in data["subscriptions"].get("overlaps", []):
        ops.append({"title": f"Overlapping {o['group'].lower()} services", "kind": "subscriptions",
                    "detail": f"{', '.join(o['services'])} overlap; together they cost {{{o['monthly_cost']['id']}}} a month.",
                    "yearly_saving": o["yearly_saving_if_keep_one"], "_sort": _dec(o["yearly_saving_if_keep_one"])})

    fees = next((c for c in data["spend_all"]["categories"] if c["category"] == "Fees & Charges"), None)
    if fees:
        yearly = q2(_dec(fees["amount"]) * 12 / n_months)
        fact = f.money(yearly, "fees and charges, annualised over covered months")
        ops.append({"title": "Avoidable card fees", "kind": "fees",
                    "detail": f"You paid {{{fees['amount']['id']}}} in fees and charges (late fee and GST). "
                              "Paying the full card bill by the due date avoids them.",
                    "yearly_saving": fact, "_sort": yearly})

    food = next((c for c in data["spend_all"]["categories"] if c["category"] == "Food & Dining"), None)
    if food:
        monthly = q2(_dec(food["amount"]) / n_months)
        cut = q2(monthly * FOOD_CUT)
        m_fact = f.money(monthly, "average monthly food & dining")
        y_fact = f.money(cut * 12, "yearly saving from a 25% cut in food & dining")
        ops.append({"title": "Food delivery", "kind": "category",
                    "detail": f"Food & dining averages {{{m_fact['id']}}} a month. Cutting it by a quarter adds up.",
                    "yearly_saving": y_fact, "_sort": cut * 12})

    cmp = data.get("compare")
    if cmp and cmp.get("biggest_increases"):
        top = cmp["biggest_increases"][0]
        if top["category"] not in ("Food & Dining",) or not food:
            ops.append({"title": f"{top['category']} jumped in {cmp['month_b']}", "kind": "trend",
                        "detail": f"{top['category']} rose by {{{top['change']['id']}}} from {cmp['month_a']} to {cmp['month_b']}.",
                        "yearly_saving": None, "_sort": ZERO})
        else:
            ops[-1]["detail"] += f" It rose by {{{top['change']['id']}}} in {cmp['month_b']} alone."

    cf = data["cash_flow"]
    rate = _dec(cf["savings_rate"])
    if rate < SAVINGS_RATE_TARGET:
        target = f.percent(SAVINGS_RATE_TARGET, "common savings-rate benchmark")
        ops.append({"title": "Savings rate below benchmark", "kind": "rate",
                    "detail": f"Your savings rate is {{{cf['savings_rate']['id']}}} against a common benchmark of {{{target['id']}}}.",
                    "yearly_saving": None, "_sort": ZERO})
    else:
        income = _dec(cf["income"])
        surplus = _dec(cf["net_cash_flow"]) - _dec(cf["invested"])
        if income > 0 and surplus > 0:
            idle = q2(surplus / n_months)
            share = f.percent(pct(idle, income / n_months), "uninvested surplus as share of monthly income")
            idle_f = f.money(idle, "average monthly surplus not yet invested")
            ops.append({"title": "Surplus sitting idle", "kind": "surplus",
                        "detail": f"After spending and existing SIPs about {{{idle_f['id']}}} a month ({{{share['id']}}} of income) "
                                  "stays in the savings account. Consider moving part of it to your existing investments.",
                        "yearly_saving": None, "_sort": ZERO})

    ops.sort(key=lambda o: o["_sort"], reverse=True)
    for o in ops:
        o.pop("_sort", None)
    return ops


def collect(store: Store, facts: FactSheet | None = None) -> tuple[FactSheet, dict]:
    facts = facts if facts is not None else FactSheet()
    ctx = Ctx(store, facts)  # narrows to one currency
    store = ctx.store
    months, complete = coverage_months(store)
    data: dict = {"coverage": list_data_coverage(ctx), "cash_flow": get_cash_flow(ctx, "all"),
                  "spend_all": get_spend_summary(ctx, "all"), "subscriptions": find_subscriptions(ctx)}
    pool = complete or months
    if len(pool) >= 2:
        # compare the highest-spend month with the month before it (the "jump")
        totals = {m: Decimal(get_spend_summary(Ctx(store, FactSheet("x")), m)["total_spend"]["value"]) for m in pool[1:]}
        peak = max(totals, key=lambda m: totals[m])
        data["compare"] = compare_periods(ctx, pool[pool.index(peak) - 1], peak)
    data["opportunities"] = build_opportunities(ctx, data)
    return facts, data


def _render_ops(ops: list[dict], facts: FactSheet) -> list[dict]:
    out = []
    for o in ops:
        v = validate(o["detail"], facts)
        out.append({"title": o["title"], "kind": o["kind"], "detail": v.text if v.ok else o["detail"],
                    "yearly_saving": o["yearly_saving"]})
    return out


def generate_savings_report(store: Store, client: LLMClient, own_names: list[str] | None = None,
                            use_cache: bool = True) -> ReportResult:
    if not store.statements():
        return ReportResult("Load statements or the sample data first.", "empty")
    facts, data = collect(store)
    ops_rendered = _render_ops(data["opportunities"], facts)
    try:
        model = getattr(client, "model", "unknown")
    except LLMError:
        model = "unavailable"
    cache_key = f"report:{facts.digest()}:{model}:{PROMPT_VERSION}"
    if use_cache and (hit := store.cache_get(cache_key)):
        cached = json.loads(hit)
        return ReportResult(store.token_map.reveal(cached["report"]), cached["status"], cached.get("notice", ""), ops_rendered,
                            facts.as_list(), [], cached=True)

    payload = {
        "period": data["cash_flow"]["period"],
        "cash_flow": _compact({k: data["cash_flow"][k] for k in
                               ("income", "spend", "saved", "savings_rate", "invested", "liabilities_paid", "overspent")
                               if k in data["cash_flow"]}, 20),
        "opportunities": [{"title": o["title"], "detail": o["detail"],
                           "yearly_saving": _compact(o["yearly_saving"], 20) if o["yearly_saving"] else None}
                          for o in data["opportunities"]],
        "warnings": data["coverage"]["warnings"],
    }
    llm = GuardedLLM(client, OutboundGuard(own_names))
    messages = [{"role": "system", "content": REPORT_SYSTEM},
                {"role": "user", "content": "DATA:" + json.dumps(payload, ensure_ascii=False)}]
    status, notice, text = "fallback", "", ""
    held = [h.scheme for h in store.holdings()]
    known = set(TOKEN_RE.findall(messages[-1]["content"]))

    def checked(content: str):
        v = validate(content, facts)
        og = check_answer(content, system_prompt=REPORT_SYSTEM, allowed_names=held, known_tokens=known,
                          max_chars=6000)
        return v, og

    try:
        resp = llm.chat(messages)
        v, og = checked(resp.content or "")
        if not (v.ok and og.ok):
            messages += [{"role": "assistant", "content": resp.content or ""},
                         {"role": "user", "content": "Rules broken: " + "; ".join((v.errors + og.errors)[:6]) +
                          ". Rewrite using only {fN} placeholders."}]
            v, og = checked(llm.chat(messages).content or "")
        if v.ok and og.ok:
            status, text = "ok", with_disclaimer(v.text)
        elif not og.ok:
            notice = (f"The model's wording broke the advice and safety rules ({', '.join(og.codes)}), "
                      "so the exact figures are shown instead.")
        else:
            notice = "The model's wording failed the number check, so the exact figures are shown instead."
    except GuardBlocked as blocked:
        hit = blocked.hit
        notice = f"Blocked: personal info detected ({hit.label}). Nothing was sent to the model."
        result = ReportResult(_fallback_text(ops_rendered, facts), "blocked", notice, ops_rendered,
                              facts.as_list(), [e.to_dict() for e in llm.trace],
                              blocked={"type": hit.pii_type, "label": hit.label, "source": hit.source})
        return result
    except LLMError as exc:
        status, notice = "error", f"Language model unavailable ({exc}); showing computed figures."
    if status != "ok":
        text = _fallback_text(ops_rendered, facts)
    if status == "ok":
        store.cache_put(cache_key, json.dumps({"report": text, "status": status, "notice": notice}))
    return ReportResult(store.token_map.reveal(text), status, notice, ops_rendered, facts.as_list(),
                        [e.to_dict() for e in llm.trace])


def _fallback_text(ops: list[dict], facts: FactSheet) -> str:
    lines = ["## Where you can save"]
    for i, o in enumerate(ops, 1):
        saving = f" Potential saving: {o['yearly_saving']['display']} a year." if o.get("yearly_saving") else ""
        lines.append(f"{i}. **{o['title']}.** {o['detail']}{saving}")
    lines += ["", "## Key figures", raw_facts_fallback(facts, limit=12)]
    return "\n".join(lines)


def report_payload_for_chat(store: Store, facts: FactSheet) -> dict:
    """Chat path of generate_savings_report (D14/D19): the same fixed analyses and code-computed
    opportunities, written into the turn's fact sheet. The chat's own LLM call does the wording."""
    if not store.statements():
        return {"error": "no statements loaded"}
    _, data = collect(store, facts)
    return {
        "period": data["cash_flow"]["period"],
        "cash_flow": {k: data["cash_flow"][k] for k in ("income", "spend", "saved", "savings_rate", "invested", "overspent")
                      if k in data["cash_flow"]},
        "opportunities": [{"title": o["title"], "detail": o["detail"], "yearly_saving": o["yearly_saving"]}
                          for o in data["opportunities"]],
        "warnings": data["coverage"]["warnings"],
    }
