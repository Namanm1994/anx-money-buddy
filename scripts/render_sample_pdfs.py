"""Render the synthetic statements to PDFs (optionally password-protected) for demos.

    python scripts/render_sample_pdfs.py out_dir [--password SECRET]

Output goes to a git-ignored folder; PDFs are never committed.
"""
import argparse
import io
from pathlib import Path

from fpdf import FPDF
from pypdf import PdfReader, PdfWriter

from fincore.sample_data import generate


def render(text: str, password: str | None) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=7)
    for line in text.splitlines():
        pdf.cell(0, 3.2, line, new_x="LMARGIN", new_y="NEXT")
    raw = bytes(pdf.output())
    if not password:
        return raw
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
    w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--password")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for name, text in generate():
        (a.out / name.replace(".txt", ".pdf")).write_bytes(render(text, a.password))
    print(f"wrote {len(generate())} PDFs to {a.out}")
