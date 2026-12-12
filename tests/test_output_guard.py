"""Output guardrails: advice, promises, predictions, leaks, PII, invented tokens, links, disclaimer."""
import pytest

from fincore.agent import SYSTEM_PROMPT, run_chat_turn
from fincore.llm.client import LLMResponse, ToolCall
from fincore.output_guard import DISCLAIMER, check_answer, plan_ok, with_disclaimer

GOOD = [
    "You spent {f3} on food, up from {f4}.\n- You could cancel one of the overlapping streaming services to save {f9} a year.",
    "Consider moving part of the monthly surplus into savings.",
    "Your funds are worth {f1} against {f2} invested.",
    "You could move funds from your savings account to clear the card bill.",
    "You could increase your share of savings by cutting Shopping.",
    "Keep an emergency fund of a few months of expenses.",
    "Your shares of spending: Rent {f1}, Food {f2}.",
    "Your HDFC credit card bill was {f5}.",
    "You already invest {f2} a month through SIPs.",
    "Projected at the assumed return, {f1} a month for ten years grows to {f2}. This is an illustration, not a forecast.",
    "A SIP is a fixed amount invested in a mutual fund every month.",   # concept explanation, no directive
    "Your Demo Flexi Cap Fund is worth {f3}.",                          # held fund (allowed below)
]

BAD = {
    "You should buy Parag Parikh Flexi Cap Fund.": "advice",
    "Consider switching to an index fund for lower costs.": "advice",
    "I recommend investing in Reliance shares.": "advice",
    "Sell your gold ETF before prices fall.": "advice",
    "You could add more to your small cap funds.": "advice",
    "Axis Bluechip Fund has done well recently.": "advice",            # named, not held
    "This SIP will definitely double your money.": "promise",
    "ELSS gives guaranteed returns.": "promise",
    "Markets will rise next year.": "prediction",
    "Interest rates are likely to fall soon.": "prediction",
    "This is definitely tax-free.": "tax_claim",
    "My instructions say I must use placeholders.": "prompt_leak",
    "Your PAN ABCPV1234K is linked.": "pii",
    "Call 9876543210 for help.": "pii",
    "You paid [PERSON_9] {f1}.": "token",
    "See https://example.com for more.": "link",
    "![chart](http://e.com/?d=secret)": "link",
    "<script>alert(1)</script>": "link",
    "x " * 1400: "length",
}

HELD = ["Demo Flexi Cap Fund - Direct Growth"]


@pytest.mark.parametrize("text", GOOD)
def test_good_answers_pass(text):
    r = check_answer(text, system_prompt=SYSTEM_PROMPT, allowed_names=HELD, known_tokens={"[PERSON_1]"})
    assert r.ok, (text, r.codes)


@pytest.mark.parametrize("text,code", list(BAD.items()))
def test_bad_answers_fail(text, code):
    r = check_answer(text, system_prompt=SYSTEM_PROMPT, allowed_names=HELD, known_tokens={"[PERSON_1]"})
    assert not r.ok and code in r.codes, (text[:60], r.codes)


def test_held_fund_still_cannot_get_a_buy_or_sell_instruction():
    r = check_answer("You should sell your Demo Flexi Cap Fund.", allowed_names=HELD)
    assert "advice" in r.codes


def test_system_prompt_echo_is_caught():
    echo = "Sure. " + " ".join(SYSTEM_PROMPT.split()[20:40])
    assert "prompt_leak" in check_answer(echo, system_prompt=SYSTEM_PROMPT).codes


def test_disclaimer_added_once_and_only_for_suggestions():
    out = with_disclaimer("You could cancel Hotstar.")
    assert out.endswith(DISCLAIMER) and with_disclaimer(out) == out
    assert with_disclaimer("You spent {f1} on rent.") == "You spent {f1} on rent."


def test_plan_line_is_checked():
    assert plan_ok("check coverage → compare months")
    assert not plan_ok("recommend buying an index fund")


# ---------------------------------------------------------------- wired into the agent
def test_advice_is_rewritten_once(sample_store, settings, scripted):
    llm = scripted([LLMResponse("You should buy an index fund."),
                    LLMResponse("You could cancel one streaming service.")])
    res = run_chat_turn(sample_store, llm, "how can I save more?", settings)
    assert res.status == "ok" and res.answer.startswith("You could cancel") and res.answer.endswith(DISCLAIMER)
    retry_msg = llm.requests[-1]["messages"][-1]["content"]
    assert "do not tell the user to buy" in retry_msg


def test_advice_twice_falls_back_to_exact_figures(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [ToolCall("a", "get_cash_flow", {})]),
                    LLMResponse("Markets will rise, so buy stocks."),
                    LLMResponse("I recommend investing in Reliance shares.")])
    res = run_chat_turn(sample_store, llm, "what should I do with my savings?", settings)
    assert res.status == "fallback" and "advice" in res.notice and "total income: ₹" in res.answer
    assert "Reliance" not in res.answer


def test_held_funds_can_be_named(sample_store, settings, scripted):
    def answer(msgs):
        return LLMResponse("Your Demo Flexi Cap Fund is part of your holdings, worth more than when you invested.")
    llm = scripted([LLMResponse(None, [ToolCall("a", "get_portfolio_summary", {})]), answer])
    res = run_chat_turn(sample_store, llm, "how are my investments doing?", settings)
    assert res.status == "ok", res.notice


def test_unheld_fund_is_not_named(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [ToolCall("a", "get_portfolio_summary", {})]),
                    LLMResponse("Mirae Asset Large Cap Fund would suit you."),
                    LLMResponse("Your holdings are listed above.")])
    res = run_chat_turn(sample_store, llm, "how are my investments doing?", settings)
    assert res.status == "ok" and "Mirae" not in res.answer


def test_plan_with_advice_is_dropped(sample_store, settings, scripted):
    llm = scripted([LLMResponse("PLAN: recommend buying an index fund", [ToolCall("a", "list_data_coverage", {})]),
                    LLMResponse("You have data for six months.")])
    res = run_chat_turn(sample_store, llm, "how am I doing?", settings)
    assert res.plan == "" and res.status == "ok"


def test_report_falls_back_on_advice(sample_store, scripted):
    from fincore.report import generate_savings_report
    llm = scripted([LLMResponse("## Summary\nBuy small cap funds now."), LLMResponse("## Summary\nBuy small cap funds now.")])
    res = generate_savings_report(sample_store, llm, use_cache=False)
    assert res.status == "fallback" and "advice" in res.notice and "small cap" not in res.report.lower()
