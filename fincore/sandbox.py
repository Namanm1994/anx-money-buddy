"""Where untrusted statement files are parsed (D20).

Every file is decrypted locally first (passwords never leave the machine), then the
decrypted bytes go to a sandbox that runs the parser registry and returns only rows.

Backends:
- SANDBOX_MODE=remote (default) -> `SandcoverySandbox`: a Sandcovery sandbox per ingest batch
  (specs/sandcovery-integration.md). Needs SANDCOVERY_API_KEY; SANDCOVERY_TEMPLATE_ID for the worker image.
- SANDBOX_MODE=local-subprocess -> `LocalSubprocessSandbox` (approved fallback, D22): runs
  fincore.sandbox_worker in a separate isolated Python process with a timeout.
- SANDBOX_MODE=off -> `InProcessSandbox`: no isolation, development only.
"""
from __future__ import annotations

import json
import logging
import shlex
import subprocess
import sys
import threading
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager, nullcontext

from fincore.config import Settings

log = logging.getLogger(__name__)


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

    def batch(self):
        """Context for several parse() calls that may share one sandbox (Sandcovery); no-op elsewhere."""
        return nullcontext(self)


class SandcoverySandbox(ParseSandbox):
    """Sandcovery (router to E2B, Daytona, Modal, ...): one sandbox per ingest batch, destroyed in `finally`.

    Template mode (SANDCOVERY_TEMPLATE_ID set): the worker image already holds fincore's parser code and
    pdfplumber/pypdf, so the sandbox is created with egress deny_all.
    Bootstrap mode (no template): a generic slug, then the parser bundle is uploaded and its two
    dependencies pip-installed, which needs egress. Smoke tests and fictional data only until the
    template exists; the worker itself still disables sockets before reading the file.
    Never snapshots. Logs ids, provider, timings and error codes only, never bytes or stdout."""
    name = "remote"
    UNAVAILABLE = {"no_provider_credential", "no_provider_available", "spend_limit_reached",
                   "concurrency_limit_reached", "unauthorized", "forbidden", "rate_limited"}

    def __init__(self, api_key: str, base_url: str, template_id: str = "", slug: str = "sandcovery/2x4:cheapest",
                 ttl_s: int = 180, transport=None, exec_timeout_s: int = 30, ready_timeout_s: float = 90.0, poll_s: float = 1.0):
        self.api_key, self.base_url = api_key, (base_url or "").rstrip("/")
        self.template_id, self.slug, self.ttl_s = template_id, slug, ttl_s
        self.exec_timeout_s, self.ready_timeout_s, self.poll_s = exec_timeout_s, ready_timeout_s, poll_s
        self._transport = transport
        self._sbx: str | None = None
        self._depth = 0
        self._n = 0
        self._lock = threading.RLock()
        self.provider = ""
        self.last_sandbox_id = ""

    # ---------------- HTTP ----------------
    def _client(self):
        import httpx
        return httpx.Client(base_url=self.base_url, transport=self._transport, timeout=60.0,
                            headers={"Authorization": f"Bearer {self.api_key}"})

    def _req(self, method: str, url: str, **kw):
        import httpx
        try:
            with self._client() as c:
                r = c.request(method, url, **kw)
        except httpx.HTTPError as exc:
            raise SandboxUnavailable("Could not reach the statement parsing sandbox.") from exc
        if r.status_code >= 400:
            try:
                code = str(r.json().get("error", r.status_code))
            except ValueError:
                code = str(r.status_code)
            log.warning("sandcovery %s %s -> %s %s", method, url.split("?")[0], r.status_code, code)
            raise _ApiError(r.status_code, code)
        return r

    # ---------------- lifecycle ----------------
    @contextmanager
    def batch(self):
        """Reuse one sandbox for every parse() inside the block (one per ingest batch)."""
        with self._lock:
            self._depth += 1
        try:
            yield self
        finally:
            with self._lock:
                self._depth -= 1
                if self._depth == 0:
                    self._destroy()

    def _ensure(self) -> str:
        if not self.api_key or not self.base_url:
            raise SandboxUnavailable("Statement parsing sandbox (Sandcovery) is not configured yet.")
        if self._sbx:
            return self._sbx
        t = time.perf_counter()
        body: dict = {"ttl_seconds": self.ttl_s}
        if self.template_id:
            body |= {"template_id": self.template_id, "egress": {"mode": "deny_all"}}
        else:
            body |= {"slug": self.slug}
        try:
            data = self._create(body)
        except _ApiError as exc:
            if "egress" in body and exc.status in (400, 422) and exc.code not in self.UNAVAILABLE:
                log.warning("sandcovery: provider rejected egress deny_all (%s); retrying without", exc.code)
                body.pop("egress")
                data = self._create(body)
            else:
                raise self._unavailable(exc) from exc
        self._sbx = sid = data["id"]
        self.last_sandbox_id = sid
        self.provider = str(data.get("provider") or "")
        self._wait_running(sid, data.get("status"))
        if not self.template_id:
            self._bootstrap(sid)
        log.info("sandcovery sandbox %s ready on %s in %.1fs", sid, self.provider or "?", time.perf_counter() - t)
        return sid

    def _create(self, body: dict) -> dict:
        return self._req("POST", "/sandboxes", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}).json()

    def _wait_running(self, sid: str, status: str | None) -> None:
        deadline = time.monotonic() + self.ready_timeout_s
        while status != "running":
            if status in ("failed", "destroyed", "destroying"):
                self._destroy()
                raise SandboxUnavailable("The statement parsing sandbox failed to start.")
            if time.monotonic() > deadline:
                self._destroy()
                raise SandboxUnavailable("The statement parsing sandbox took too long to start.")
            time.sleep(self.poll_s)
            status = self._req("GET", f"/sandboxes/{sid}").json().get("status")

    def _bootstrap(self, sid: str) -> None:
        bundle = build_bundle_bytes()
        self._put(sid, "/workspace/bundle.zip", bundle)
        cmd = ("cd /workspace && python3 -c \"import zipfile; zipfile.ZipFile('bundle.zip').extractall('app')\" "
               "&& python3 -m pip install -q --target /workspace/deps -r app/requirements.txt")
        res = self._exec(sid, cmd, timeout=240)
        if res.get("exit_code") != 0:
            self._destroy()
            raise SandboxUnavailable("The statement parsing sandbox could not be prepared.")

    def _destroy(self) -> None:
        sid, self._sbx = self._sbx, None
        if not sid:
            return
        try:
            self._req("DELETE", f"/sandboxes/{sid}")
        except (_ApiError, SandboxUnavailable) as exc:  # TTL still destroys it
            log.warning("sandcovery destroy %s failed: %s", sid, exc)

    def _unavailable(self, exc: "_ApiError") -> SandboxUnavailable:
        msg = {"spend_limit_reached": "The parsing sandbox spend limit is reached.",
               "concurrency_limit_reached": "Too many parsing sandboxes are running; try again in a minute.",
               "unauthorized": "The parsing sandbox key was rejected."}.get(exc.code, "The statement parsing sandbox is unavailable right now.")
        return SandboxUnavailable(msg)

    # ---------------- files / exec ----------------
    def _put(self, sid: str, path: str, data: bytes) -> None:
        self._req("PUT", f"/sandboxes/{sid}/files/content", params={"path": path}, content=data,
                  headers={"Content-Type": "application/octet-stream"})

    def _exec(self, sid: str, command: str, timeout: int | None = None) -> dict:
        body = {"command": f"sh -c {shlex.quote(command)}", "cwd": "/workspace",
                "timeout_seconds": timeout or self.exec_timeout_s}
        if not self.template_id:
            body["env"] = {"PYTHONPATH": "/workspace/app:/workspace/deps"}
        return self._req("POST", f"/sandboxes/{sid}/exec", json=body).json()

    def parse(self, payload: bytes, kind: str) -> dict:
        if kind not in ("pdf", "csv", "txt"):
            raise SandboxParseFailed("unsupported")
        with self.batch(), self._lock:
            try:
                sid = self._ensure()
                self._n += 1
                path = f"/workspace/in/{self._n}.{kind}"
                self._put(sid, path, payload)
                try:
                    res = self._exec(sid, f"python3 -m fincore.sandbox_worker {kind} < {path}")
                finally:
                    try:
                        self._req("DELETE", f"/sandboxes/{sid}/files/content", params={"path": path})
                    except _ApiError as exc:
                        log.warning("sandcovery: could not delete input file (%s)", exc.code)
            except _ApiError as exc:
                raise self._unavailable(exc) from exc
        if res.get("exit_code") != 0:
            raise SandboxParseFailed("timeout" if res.get("exit_code") == 137 else "crashed")
        try:
            result = json.loads(res.get("stdout") or "")
        except ValueError as exc:
            raise SandboxParseFailed("malformed") from exc
        return _unwrap(result if isinstance(result, dict) else {})

    def leftover_files(self) -> list[str] | None:
        """Input files still in the batch's sandbox (test hook); [] when no sandbox is open."""
        if not self._sbx:
            return []
        try:
            entries = self._req("GET", f"/sandboxes/{self._sbx}/files", params={"path": "/workspace/in"}).json()
        except _ApiError as exc:
            if exc.status == 404:
                return []
            raise self._unavailable(exc) from exc
        return [e["path"] for e in entries.get("entries", []) if e.get("type") != "directory"]


class _ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


def build_bundle_bytes() -> bytes:
    """The parser bundle (same contents as scripts/build_sandbox_bundle.py), in memory."""
    import io
    import zipfile
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    files = ["fincore/__init__.py", "fincore/models.py", "fincore/money.py", "fincore/extract.py",
             "fincore/serialize.py", "fincore/sandbox_worker.py"]
    files += [str(p.relative_to(root)).replace("\\", "/") for p in sorted((root / "fincore/parsers").glob("*.py"))]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(root / f, f)
        z.writestr("requirements.txt", "pdfplumber>=0.11\npypdf>=4.0\n")
    return buf.getvalue()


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
    return SandcoverySandbox(settings.sandcovery_api_key, settings.sandcovery_base_url, settings.sandcovery_template_id,
                             settings.sandcovery_slug, settings.sandcovery_ttl_s)
