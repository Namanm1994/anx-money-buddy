import pytest

from fincore.config import Settings
from fincore.sandbox import (FallbackSandbox, ParseSandbox, SandboxParseFailed, SandboxUnavailable,
                             SandcoverySandbox, make_sandbox)


class Down(ParseSandbox):
    name = "remote"
    calls = 0

    def parse(self, payload, kind):
        self.calls += 1
        raise SandboxUnavailable("down")


class Broken(ParseSandbox):
    name = "remote"

    def parse(self, payload, kind):
        raise SandboxParseFailed("parse")


class Ok(ParseSandbox):
    name = "local-subprocess"

    def parse(self, payload, kind):
        return {"ok": True}


def test_falls_back_when_sandcovery_unavailable_and_stays_on_backup():
    primary = Down()
    box = FallbackSandbox(primary, Ok())
    assert box.parse(b"x", "pdf") == {"ok": True} and box.fell_back
    box.parse(b"y", "pdf")
    assert primary.calls == 1  # the rest of the batch goes straight to the backup


def test_parse_errors_are_not_retried_locally():
    with pytest.raises(SandboxParseFailed):
        FallbackSandbox(Broken(), Ok()).parse(b"x", "pdf")


def test_make_sandbox_fallback_is_opt_in():
    assert isinstance(make_sandbox(Settings(sandbox_mode="remote")), SandcoverySandbox)
    box = make_sandbox(Settings(sandbox_mode="remote", sandbox_fallback="local-subprocess"))
    assert isinstance(box, FallbackSandbox) and box.backup.name == "local-subprocess"
