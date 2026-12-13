"""Package the code that runs inside the parsing sandbox (D20) into a zip.

    python scripts/build_sandbox_bundle.py dist/sandbox_bundle.zip

Contains only the parser registry, bank parsers and their helpers. No store, no LLM,
no profile/password code. Entry point inside the sandbox:
    python -m fincore.sandbox_worker <pdf|csv|txt>   (decrypted file on stdin, JSON on stdout)
"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ["fincore/__init__.py", "fincore/models.py", "fincore/money.py", "fincore/extract.py",
         "fincore/serialize.py", "fincore/sandbox_worker.py", "fincore/ocr.py"]
REQUIREMENTS = "pdfplumber>=0.11\npypdf[crypto]>=4.0\nrapidocr-onnxruntime>=1.2,<1.3\n"

if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/sandbox_bundle.zip")
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES + [str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "fincore/parsers").glob("*.py")]:
            z.write(ROOT / f, f)
        z.writestr("requirements.txt", REQUIREMENTS)
    print(f"wrote {out}")
