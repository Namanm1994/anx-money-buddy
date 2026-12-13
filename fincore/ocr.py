"""OCR fallback for statement pages that have no text layer (scans, image-only PDFs).

Privacy rule: statement images never leave this machine. Two local backends:

* rapidocr  - RapidOCR (ONNX, models bundled in the wheel; pinned <1.3 because 1.4 drops
              the spaces inside a text box), runs inside the parsing
              sandbox, no network. `pip install rapidocr-onnxruntime` (extra: ocr).
* ollama    - a local vision model served by Ollama (default qwen3-vl:2b). Runs in the
              host process because the sandbox has no network; the URL must be a
              loopback address, anything else is refused. Never a hosted VLM.
              Measured Dec 13: RapidOCR read a scanned HDFC page exactly (reconciled);
              qwen3-vl:2b dropped digits from Indian-grouped amounts ("1,20,000.00" ->
              "1,200.00"). So auto prefers RapidOCR, and reconciliation flags VLM misreads.

OCR_MODE: auto (rapidocr if installed, else ollama if reachable) | rapidocr | ollama | off.
OCR text then goes through the same bank parsers and reconciliation as text PDFs, and
the statement carries a warning that some pages were read by OCR.
"""
from __future__ import annotations

import base64
import ipaddress
import json
from urllib.parse import urlparse

OCR_MODES = ("auto", "rapidocr", "ollama", "off")
_engine = None

VLM_PROMPT = (
    "Transcribe this bank or credit card statement page into plain text. "
    "Keep the reading order. Write each table row on one line: date, description, then the amounts, "
    "separated by single spaces. Copy every number exactly as printed, including commas, decimals, "
    "Cr/Dr and minus signs. Do not add, summarise, translate or explain anything."
)


class OcrUnavailable(RuntimeError):
    pass


def rapidocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001 - missing wheel or broken onnxruntime
        return False
    return True


def _rapid():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def boxes_to_lines(items: list[tuple[list[list[float]], str]]) -> str:
    """Group OCR boxes [(4 corner points, text)] into text lines, left to right, top to bottom."""
    boxes = []
    for pts, text in items:
        if not text or not text.strip():
            continue
        ys = [p[1] for p in pts]
        xs = [p[0] for p in pts]
        boxes.append((sum(ys) / len(ys), max(ys) - min(ys), min(xs), text.strip()))
    if not boxes:
        return ""
    heights = sorted(h for _, h, _, _ in boxes)
    tol = max(heights[len(heights) // 2] * 0.55, 2.0)
    boxes.sort(key=lambda b: b[0])
    lines: list[list[tuple[float, float, float, str]]] = []
    for b in boxes:
        if lines and abs(b[0] - sum(x[0] for x in lines[-1]) / len(lines[-1])) <= tol:
            lines[-1].append(b)
        else:
            lines.append([b])
    return "\n".join(" ".join(t for *_, t in sorted(line, key=lambda b: b[2])) for line in lines)


def rapidocr_page(png: bytes) -> str:
    result, _ = _rapid()(png)
    return boxes_to_lines([(r[0], r[1]) for r in (result or [])])


def is_loopback_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ollama_page(png: bytes, url: str, model: str, timeout_s: float = 180.0) -> str:
    if not is_loopback_url(url):
        raise OcrUnavailable("OCR_VLM_URL must point at this machine (localhost); hosted VLMs are not allowed")
    import httpx
    # Qwen3-VL ignores think=false and reasons until the token cap; an empty think block as the
    # start of the answer makes it transcribe straight away (~5 s a page on a laptop GPU).
    body = {"model": model, "stream": False, "options": {"temperature": 0, "num_predict": 3000},
            "messages": [{"role": "user", "content": VLM_PROMPT, "images": [base64.b64encode(png).decode()]},
                         {"role": "assistant", "content": "<think>\n\n</think>\n\n"}]}
    try:
        resp = httpx.post(url.rstrip("/") + "/api/chat", json=body, timeout=timeout_s)
        resp.raise_for_status()
        content = str(json.loads(resp.text).get("message", {}).get("content", ""))
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise OcrUnavailable("local vision model did not answer") from exc
    if "</think>" in content:  # the model sometimes repeats its draft before a closing tag
        content = content.rsplit("</think>", 1)[1]
    return content.strip()


def ollama_reachable(url: str, model: str) -> bool:
    if not is_loopback_url(url):
        return False
    import httpx
    try:
        tags = httpx.get(url.rstrip("/") + "/api/tags", timeout=2.0).json()
    except Exception:  # noqa: BLE001
        return False
    names = {m.get("name", "") for m in tags.get("models", [])}
    return model in names or f"{model}:latest" in names
