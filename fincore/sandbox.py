"""Where untrusted files get opened and parsed.

`LocalSandbox` parses in-process (local mode, and hosted until Sandcovery is wired).
`SandcoverySandbox` is the Should-tier interface for hosted uploads: it will send the
file to an isolated Sandcovery runtime and get back only the parsed statement.
It is a scaffold until Naman's Sandcovery API key and API details are in .env.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from fincore.config import Settings
from fincore.extract import bytes_to_text
from fincore.models import Statement, make_file_id
from fincore.parsers import parse_text
from fincore.profile import Profile, candidate_passwords


class SandboxUnavailable(RuntimeError):
    pass


class ParseSandbox(ABC):
    name = "base"

    @abstractmethod
    def parse(self, filename: str, data: bytes, profile: Profile, institution_hint: str | None = None) -> Statement:
        """Bytes in, raw Statement out. Raises the usual parse errors."""


class LocalSandbox(ParseSandbox):
    name = "local"

    def parse(self, filename: str, data: bytes, profile: Profile, institution_hint: str | None = None) -> Statement:
        text = bytes_to_text(data, filename, candidate_passwords(profile, institution_hint))
        return parse_text(text, make_file_id(data))


class SandcoverySandbox(ParseSandbox):
    name = "sandcovery"

    def __init__(self, api_key: str, base_url: str):
        if not api_key or not base_url:
            raise SandboxUnavailable("Sandcovery is not configured (SANDCOVERY_API_KEY / SANDCOVERY_BASE_URL)")
        self.api_key, self.base_url = api_key, base_url

    def parse(self, filename: str, data: bytes, profile: Profile, institution_hint: str | None = None) -> Statement:
        # TODO(Sandcovery): upload `data` to an isolated runtime that runs LocalSandbox().parse
        # and returns the Statement as JSON. Passwords stay local: hosted uploads have no profile.
        raise SandboxUnavailable("Sandcovery parsing is not implemented yet")


def make_sandbox(settings: Settings) -> ParseSandbox:
    if settings.parse_sandbox == "sandcovery":
        return SandcoverySandbox(settings.sandcovery_api_key, settings.sandcovery_base_url)
    return LocalSandbox()
