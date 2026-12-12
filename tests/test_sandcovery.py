"""Sandcovery backend against a fake API (httpx.MockTransport) that behaves like the docs/SDK say."""
import json
import re

import httpx
import pytest

from fincore.sample_data import generate
from fincore.sandbox import SandboxParseFailed, SandboxUnavailable, SandcoverySandbox
from fincore.sandbox_worker import parse_payload

TEXT = generate()[0][1].encode()


class FakeSandcovery:
    def __init__(self, reject_egress=False, create_error=None, exec_exit=0):
        self.calls: list[tuple[str, str]] = []
        self.files: dict[str, bytes] = {}
        self.created: list[dict] = []
        self.status: dict[str, str] = {}
        self.reject_egress, self.create_error, self.exec_exit = reject_egress, create_error, exec_exit

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, m = req.url.path, req.method
        self.calls.append((m, path))
        assert req.headers["authorization"] == "Bearer ak_test"
        if m == "POST" and path == "/api/v1/sandboxes":
            assert req.headers.get("idempotency-key")
            body = json.loads(req.content)
            if self.create_error:
                return httpx.Response(self.create_error[0], json={"error": self.create_error[1], "message": "x"})
            if self.reject_egress and "egress" in body:
                return httpx.Response(422, json={"error": "invalid_request", "message": "egress unsupported"})
            self.created.append(body)
            sid = f"sbx_{len(self.created)}"
            self.status[sid] = "running"
            return httpx.Response(201, json={"id": sid, "status": "creating", "provider": "e2b"})
        mm = re.match(r"/api/v1/sandboxes/(sbx_\d+)(/.*)?$", path)
        sid, rest = mm.group(1), mm.group(2) or ""
        if rest == "" and m == "GET":
            return httpx.Response(200, json={"id": sid, "status": self.status[sid]})
        if rest == "" and m == "DELETE":
            self.status[sid] = "destroyed"
            return httpx.Response(200, json={"id": sid, "status": "destroying"})
        if rest == "/files/content":
            p = req.url.params["path"]
            if m == "PUT":
                assert req.headers["content-type"] == "application/octet-stream"
                self.files[p] = req.content
                return httpx.Response(200, json={"path": p, "name": p, "type": "file", "size_bytes": len(req.content), "modified_at": None})
            if m == "DELETE":
                self.files.pop(p, None)
                return httpx.Response(200, json={"path": p, "name": p, "type": "file", "size_bytes": None, "modified_at": None})
        if rest == "/files" and m == "GET":
            d = req.url.params["path"]
            return httpx.Response(200, json={"path": d, "entries": [{"path": p, "type": "file"} for p in self.files if p.startswith(d)]})
        if rest == "/exec":
            body = json.loads(req.content)
            assert body["command"].startswith("sh -c ") and body["timeout_seconds"] >= 1
            if self.exec_exit:
                return httpx.Response(200, json={"exit_code": self.exec_exit, "stdout": "", "stderr": "boom", "duration_ms": 5})
            if "pip install" in body["command"]:
                return httpx.Response(200, json={"exit_code": 0, "stdout": "", "stderr": "", "duration_ms": 5})
            src = re.search(r"< (/workspace/in/\S+?)'?$", body["command"]).group(1)
            kind = src.rsplit(".", 1)[1]
            out = json.dumps(parse_payload(self.files[src], kind))
            return httpx.Response(200, json={"exit_code": 0, "stdout": out, "stderr": "", "duration_ms": 5})
        return httpx.Response(404, json={"error": "not_found", "message": path})


def box(fake, template="tpl_worker"):
    return SandcoverySandbox("ak_test", "https://www.sandcovery.com/api/v1", template_id=template,
                             transport=httpx.MockTransport(fake), ready_timeout_s=5, poll_s=0.01)


def test_template_mode_one_sandbox_per_batch_files_deleted_and_destroyed():
    fake = FakeSandcovery()
    sb = box(fake)
    with sb.batch():
        for _ in range(3):
            st = sb.parse(TEXT, "txt")
            assert st["rows"]
        assert sb.leftover_files() == []
    assert len(fake.created) == 1  # one sandbox for the whole batch
    assert fake.created[0] == {"ttl_seconds": 180, "template_id": "tpl_worker", "egress": {"mode": "deny_all"}}
    assert fake.status["sbx_1"] == "destroyed" and not fake.files
    assert sb.provider == "e2b" and not any("snapshot" in p for _, p in fake.calls)


def test_single_parse_outside_batch_creates_and_destroys():
    fake = FakeSandcovery()
    box(fake).parse(TEXT, "txt")
    assert fake.status == {"sbx_1": "destroyed"}


def test_bootstrap_mode_uploads_bundle_and_installs_deps():
    fake = FakeSandcovery()
    box(fake, template="").parse(TEXT, "txt")
    assert fake.created[0] == {"ttl_seconds": 180, "slug": "sandcovery/2x4:cheapest"}
    assert ("PUT", "/api/v1/sandboxes/sbx_1/files/content") in fake.calls


def test_egress_rejected_retries_once_without():
    fake = FakeSandcovery(reject_egress=True)
    box(fake).parse(TEXT, "txt")
    assert fake.created == [{"ttl_seconds": 180, "template_id": "tpl_worker"}]


@pytest.mark.parametrize("status,code", [(503, "no_provider_available"), (409, "no_provider_credential"),
                                         (402, "spend_limit_reached"), (429, "concurrency_limit_reached")])
def test_api_errors_become_unavailable(status, code):
    with pytest.raises(SandboxUnavailable):
        box(FakeSandcovery(create_error=(status, code))).parse(TEXT, "txt")


def test_worker_crash_is_parse_failure_and_sandbox_still_destroyed():
    fake = FakeSandcovery(exec_exit=137)
    with pytest.raises(SandboxParseFailed) as e:
        box(fake).parse(TEXT, "txt")
    assert e.value.code == "timeout" and fake.status["sbx_1"] == "destroyed" and not fake.files


def test_not_configured():
    with pytest.raises(SandboxUnavailable):
        SandcoverySandbox("", "https://x").parse(TEXT, "txt")


def test_logs_never_contain_statement_content(caplog):
    caplog.set_level("DEBUG")
    box(FakeSandcovery()).parse(TEXT, "txt")
    assert "ASHA" not in caplog.text and "SALARY" not in caplog.text
