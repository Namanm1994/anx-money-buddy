import json

from fincore.agent import run_chat_turn
from fincore.llm.client import LLMError, LLMResponse, ToolCall
from fincore.llm.fake import FakeLLM


def tc(name, args=None, i=1):
    return ToolCall(f"c{i}", name, args or {})


def first_fact_id(messages):
    for m in reversed(messages):
        if m.get("role") == "tool":
            data = json.loads(m["content"])
            return data["income"]["id"]
    raise AssertionError


def test_happy_path_counts(sample_store, settings, scripted):
    llm = scripted([
        LLMResponse(None, [tc("get_cash_flow")]),
        lambda msgs: LLMResponse(f"You earned {{{first_fact_id(msgs)}}}."),
    ])
    res = run_chat_turn(sample_store, llm, "how much did I earn?", settings)
    assert res.status == "ok" and res.answer.startswith("You earned ₹")
    assert res.counts["rounds"] == 1 and res.counts["tool_calls"] == 1 and res.counts["llm_calls"] == 2
    assert res.facts_used and res.steps[0]["tool"] == "get_cash_flow"
    # tool output sent to the LLM has no raw 'value' fields and no source object
    tool_msg = next(m for m in llm.requests[-1]["messages"] if m["role"] == "tool")
    assert '"value"' not in tool_msg["content"] and '"source"' not in tool_msg["content"]


def test_retry_then_ok(sample_store, settings, scripted):
    llm = scripted([
        LLMResponse(None, [tc("get_cash_flow")]),
        LLMResponse("You earned 7,55,320."),
        lambda msgs: LLMResponse(f"You earned {{{first_fact_id(msgs)}}}."),
    ])
    res = run_chat_turn(sample_store, llm, "income?", settings)
    assert res.status == "ok" and res.counts["llm_calls"] == 3
    assert "number rules" in llm.requests[-1]["messages"][-1]["content"]
    assert llm.requests[-1]["tools"] is None


def test_two_failures_fall_back_to_raw_facts(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [tc("get_cash_flow")]), LLMResponse("about 7 lakh"), LLMResponse("still 7 lakh")])
    res = run_chat_turn(sample_store, llm, "income?", settings)
    assert res.status == "fallback" and "total income: ₹" in res.answer


def test_round_cap_forces_answer_without_tools(sample_store, settings, scripted):
    loop = [LLMResponse(None, [tc("list_data_coverage", i=i)]) for i in range(3)]
    llm = scripted(loop + [LLMResponse("Here is a summary.")])
    res = run_chat_turn(sample_store, llm, "summary", settings)
    assert res.status == "ok" and res.counts["rounds"] == 3
    assert llm.requests[-1]["tools"] is None


def test_tool_call_cap(sample_store, settings, scripted):
    many = [tc("list_data_coverage", i=i) for i in range(9)]
    res = run_chat_turn(sample_store, scripted([LLMResponse(None, many)]), "x", settings)
    assert res.status == "cap" and "couldn't finish" in res.answer


def test_llm_call_cap(sample_store, settings, scripted):
    s = settings.model_copy(update={"chat_max_llm_calls": 2, "chat_max_rounds": 5})
    llm = scripted([LLMResponse(None, [tc("list_data_coverage", i=i)]) for i in range(3)])
    res = run_chat_turn(sample_store, llm, "x", s)
    assert res.status == "cap" and res.counts["llm_calls"] == 2


def test_time_cap(sample_store, settings, scripted):
    s = settings.model_copy(update={"chat_max_seconds": 0.5})
    res = run_chat_turn(sample_store, scripted([]), "x", s)
    assert res.status == "cap"


def test_tool_error_is_returned_to_model(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [tc("compare_periods", {"month_a": "1999-01", "month_b": "2026-10"})]),
                    LLMResponse("I don't have data for that month.")])
    res = run_chat_turn(sample_store, llm, "compare", settings)
    assert res.status == "ok" and res.steps[0]["ok"] is False


def test_unknown_tool_rejected(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [tc("ingest_statements")]), LLMResponse("Sorry.")])
    res = run_chat_turn(sample_store, llm, "report", settings)
    assert res.steps[0]["ok"] is False


def test_facts_are_per_turn(sample_store, settings, scripted):
    llm = scripted([LLMResponse("Earlier you had {f1}.")] * 2)
    res = run_chat_turn(sample_store, llm, "and September?", settings)
    assert res.status == "fallback"


def test_llm_error_degrades(sample_store, settings):
    class Down:
        model = "down"

        def chat(self, *a, **k):
            raise LLMError("HTTP 503")
    res = run_chat_turn(sample_store, Down(), "income?", settings)
    assert res.status == "error"


def test_scripted_video_questions_with_fake_brain(sample_store, settings):
    from fincore.eval_questions import QUESTIONS
    for q in QUESTIONS:
        res = run_chat_turn(sample_store, FakeLLM(), q, settings)
        assert res.status == "ok", (q, res.notice)
        assert res.counts["llm_calls"] <= 6 and res.counts["tool_calls"] <= 8 and res.counts["rounds"] <= 3
        assert "{f" not in res.answer


def test_agent_sees_internal_tools(sample_store, settings, scripted):
    llm = scripted([LLMResponse("Hello.")])
    run_chat_turn(sample_store, llm, "how am I doing?", settings)
    names = {t["function"]["name"] for t in llm.requests[0]["tools"]}
    assert {"render_chart", "generate_savings_report", "list_data_coverage"} <= names


def test_render_chart_from_turn_facts(sample_store, settings, scripted):
    def chart(msgs):
        data = json.loads(next(m for m in msgs if m["role"] == "tool")["content"])
        ids = [r["spend"]["id"] for r in data["by_month"]]
        return LLMResponse(None, [tc("render_chart", {"kind": "bar", "fact_ids": ids, "title": "Spend"}, i=2)])
    llm = scripted([LLMResponse(None, [tc("get_cash_flow")]), chart, LLMResponse("Here is your spending.")])
    res = run_chat_turn(sample_store, llm, "chart my spending", settings)
    assert res.status == "ok" and len(res.charts) == 1
    c = res.charts[0]
    assert c["kind"] == "bar" and len(c["data"]) == 6 and c["data"][0]["display"].startswith("₹")
    assert res.counts["tool_calls"] == 2  # charts count under D11


def test_render_chart_rejects_unknown_ids(sample_store, settings, scripted):
    llm = scripted([LLMResponse(None, [tc("render_chart", {"kind": "bar", "fact_ids": ["f999"], "title": "x"})]),
                    LLMResponse("No chart.")])
    res = run_chat_turn(sample_store, llm, "chart", settings)
    assert res.steps[0]["ok"] is False and "unknown fact ids" in res.steps[0]["error"] and res.charts == []


def test_overview_turn(sample_store, settings):
    from fincore.agent import run_overview_turn
    res = run_overview_turn(sample_store, FakeLLM(), settings)
    assert res.status == "ok", res.notice
    assert len(res.charts) <= 2 and len(res.suggestions) == 3
    assert "Suggested questions" not in res.answer
    bullets = [line for line in res.answer.splitlines() if line.startswith("- ")]
    assert len(bullets) == 3  # redesign: three action bullets, most urgent first
    assert "due on" in bullets[0]  # the card due date is the most urgent item in the sample
    assert res.counts["rounds"] <= 3 and res.counts["tool_calls"] <= 8


# ---------------------------------------------------------------- D24: plan folded into the first LLM call
def test_plan_comes_from_first_call_without_extra_calls(sample_store, settings):
    res = run_chat_turn(sample_store, FakeLLM(), "Which subscriptions overlap?", settings)
    assert res.status == "ok" and res.plan.startswith("check coverage")
    assert res.counts["llm_calls"] <= settings.chat_max_llm_calls
    assert "PLAN:" in res.trace[0]["summary"]  # visible in "What the LLM saw"
    assert "PLAN" not in res.answer


def test_plan_with_numbers_is_dropped(sample_store, settings, scripted):
    llm = scripted([LLMResponse("PLAN: spend 5000 less → check", [ToolCall("a", "list_data_coverage", {})]),
                    LLMResponse("Done.")])
    res = run_chat_turn(sample_store, llm, "how am I doing?", settings)
    assert res.plan == "" and res.status == "ok"


def test_plan_counts_toward_caps_and_is_not_repeated(sample_store, settings, scripted):
    llm = scripted([LLMResponse("PLAN: check coverage → answer", [ToolCall("a", "list_data_coverage", {})]),
                    LLMResponse("PLAN: something else\nYou have data.")])
    res = run_chat_turn(sample_store, llm, "what data do I have?", settings)
    assert res.plan == "check coverage → answer" and res.answer == "You have data."
    assert res.counts["llm_calls"] == 2


def test_plan_goes_through_the_guard(sample_store, settings, scripted):
    llm = scripted([LLMResponse("PLAN: look up ABCPV1234K", [ToolCall("a", "list_data_coverage", {})])])
    res = run_chat_turn(sample_store, llm, "how am I doing?", settings, own_names=["Asha Verma"])
    assert res.status == "blocked"  # the plan is part of the next outbound payload and is scanned
