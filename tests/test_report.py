from fincore.llm.client import LLMResponse
from fincore.llm.fake import FakeLLM
from fincore.report import generate_savings_report


def test_report_ok_and_cached(sample_store):
    sample_store.cache_put("noop", "{}")
    r1 = generate_savings_report(sample_store, FakeLLM(), use_cache=True)
    assert r1.status == "ok" and "{f" not in r1.report and r1.opportunities
    assert any(o["kind"] == "subscriptions" for o in r1.opportunities)
    r2 = generate_savings_report(sample_store, FakeLLM())
    assert r2.cached and r2.report == r1.report


def test_report_falls_back_when_model_types_numbers(sample_store, scripted):
    llm = scripted([LLMResponse("You saved 3 lakh."), LLMResponse("You saved about 3 lakh.")])
    r = generate_savings_report(sample_store, llm, use_cache=False)
    assert r.status == "fallback" and "Where you can save" in r.report and r.notice
    assert len(llm.requests) == 2  # one call + one retry


def test_report_blocked_when_pipeline_leaks(sample_store, scripted):
    llm = scripted([])
    r = generate_savings_report(sample_store, llm, own_names=["Food"], use_cache=False)  # "Food" appears in data
    assert r.status == "blocked" and r.blocked["source"] == "pipeline" and llm.requests == []
    assert "Blocked: personal info detected" in r.notice


def test_report_empty_store(store):
    assert generate_savings_report(store, FakeLLM()).status == "empty"
