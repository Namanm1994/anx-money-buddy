"""The parser's memory cap must never crash the parser (macOS refuses RLIMIT_AS)."""
import pytest

resource = pytest.importorskip("resource")  # Unix only: Windows has no resource module

from fincore import sandbox_worker


def test_macos_skips_the_cap(monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox_worker.sys, "platform", "darwin")
    monkeypatch.setattr(resource, "setrlimit", lambda *a: calls.append(a))
    assert sandbox_worker.limit_memory(2048) is False and calls == []


def test_refused_cap_does_not_raise(monkeypatch):
    def refuse(*_a):
        raise ValueError("current limit exceeds maximum limit")
    monkeypatch.setattr(sandbox_worker.sys, "platform", "linux")
    monkeypatch.setattr(resource, "setrlimit", refuse)
    assert sandbox_worker.limit_memory(2048) is False


def test_linux_sets_the_cap(monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox_worker.sys, "platform", "linux")
    monkeypatch.setattr(resource, "setrlimit", lambda *a: calls.append(a))
    assert sandbox_worker.limit_memory(2048) is True
    assert calls == [(resource.RLIMIT_AS, (2048 * 1024 * 1024, 2048 * 1024 * 1024))]
