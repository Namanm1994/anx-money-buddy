"""Where untrusted statement files are parsed (D20).

Every file is decrypted locally first (passwords never leave the machine), then the
decrypted bytes go to a sandbox that runs the parser registry and returns only rows.

Backends:
- SANDBOX_MODE=remote (default) -> `SandcoverySandbox`: isolated Sandcovery runtime. Needs
  SANDCOVERY_API_KEY and SANDCOVERY_BASE_URL; the HTTP call is a scaffold until the API details are confirmed.
- SANDBOX_MODE=local-subprocess -> `LocalSubprocessSandbox` (approved fallback, D22): runs
  fincore.sandbox_worker in a separate isolated Python process with a timeout.
- SANDBOX_MODE=off -> `InProcessSandbox`: no isolation, development only.
"""
from __future__ import annotations

import json
import subprocess
import sys
from abc import ABC, abstractmethod

from fincore.config import Settings


class SandboxUnavailable(RuntimeError):
    pass


class SandboxParseFailed(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _unwrap(result: dict) -> dict:
    if "error" in result:
        raise SandboxParseFailed(str(result["error"]))
    if not isinstance(result.get("statement"), dict):
        raise SandboxParseFailed("malformed")
    return result["statement"]


class ParseSandbox(ABC):
    name = "base"

    @abstractmethod
    def parse(self, payload: bytes, kind: str) -> dict:
        """Decrypted bytes in, statement dict out (validated later by serialize.statement_from_dict)."""

    def leftover_files(self) -> list[str] | None:
        """Files this backend left behind after parse() returned; None = backend keeps no files."""
        return None


class SandcoverySandbox(ParseSandbox):
    name = "remote"

    def __init__(self, api_key: str, base_url: str):
        self.api_key, self.base_url = api_key, base_url.rstrip("/")

    def parse(self, payload: bytes, kind: str) -> dict:
        if not self.api_key or not self.base_url:
            raise SandboxUnavailable("Statement parsing sandbox (Sandcovery) is not configured yet.")
        # TODO(Sandcovery, Needs Naman): upload the bundle from scripts/build_sandbox_bundle.py once,
        # then per file: send `payload` + `kind`, run `python -m fincore.sandbox_worker <kind>`, read stdout JSON.
        raise SandboxUnavailable("Sandcovery API integration is pending its API details.")

    def leftover_files(self) -> list[str] | None:
        # TODO(Sandcovery): list the session's workspace and return any uploaded payloads still present.
        raise SandboxUnavailable("Sandcovery API integration is pending its API details.")


class LocalSubprocessSandbox(ParseSandbox):
    """Approved fallback (D22). Separate process, isolated mode (-I), no inherited env secrets, timeout,
    sockets disabled inside the worker, address-space cap on POSIX."""
    name = "local-subprocess"

    def __init__(self, timeout_s: float = 30.0, max_memory_mb: int = 1024):
        self.timeout_s = timeout_s
        self.max_memory_mb = max_memory_mb

    def parse(self, payload: bytes, kind: str) -> dict:
        import os
        from pathlib import Path
        root = str(Path(__file__).resolve().parents[1])
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
               "PYTHONIOENCODING": "utf-8"}
        code = f"import sys; sys.path.insert(0, {root!r}); from fincore.sandbox_worker import main; main()"
        try:
            proc = subprocess.run([sys.executable, "-I", "-c", code, kind, str(self.max_memory_mb)], input=payload, capture_output=True,
                                  timeout=self.timeout_s, env=env, cwd=root)
        except subprocess.TimeoutExpired as exc:
            raise SandboxParseFailed("timeout") from exc
        if proc.returncode != 0:
            raise SandboxParseFailed("crashed")
        try:
            result = json.loads(proc.stdout)
        except ValueError as exc:
            raise SandboxParseFailed("malformed") from exc
        return _unwrap(result if isinstance(result, dict) else {})


class InProcessSandbox(ParseSandbox):
    """SANDBOX_MODE=off: no isolation, development only."""
    name = "off"

    def parse(self, payload: bytes, kind: str) -> dict:
        from fincore.sandbox_worker import parse_payload
        return _unwrap(json.loads(json.dumps(parse_payload(payload, kind))))


def make_sandbox(settings: Settings) -> ParseSandbox:
    if settings.sandbox_mode == "local-subprocess":
        return LocalSubprocessSandbox()
    if settings.sandbox_mode == "off":
        return InProcessSandbox()
    return SandcoverySandbox(settings.sandcovery_api_key, settings.sandcovery_base_url)
