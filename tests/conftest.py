import pytest

from fincore.config import Settings
from fincore.sample_data import load_sample
from fincore.store import Store


@pytest.fixture
def store():
    s = Store()
    yield s
    s.close()


@pytest.fixture(scope="session")
def _sample_store():
    s = Store()
    load_sample(s)
    return s


@pytest.fixture
def sample_store(_sample_store):
    """Shared, read-only sample store (tools never write)."""
    return _sample_store


@pytest.fixture
def settings():
    return Settings(_env_file=None, llm_provider="fake")


class ScriptedLLM:
    """Returns queued LLMResponses in order; records every request."""
    model = "scripted"

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def chat(self, messages, tools=None, timeout=None):
        self.requests.append({"messages": messages, "tools": tools})
        if not self.responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        r = self.responses.pop(0)
        return r(messages) if callable(r) else r


@pytest.fixture
def scripted():
    return ScriptedLLM
