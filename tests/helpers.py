import io

import pytest


def make_pdf(text: str, password: str | None = None) -> bytes:
    fpdf = pytest.importorskip("fpdf")
    from pypdf import PdfReader, PdfWriter
    pdf = fpdf.FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=7)
    for line in text.splitlines():
        pdf.cell(0, 3.2, line.replace("₹", "Rs"), new_x="LMARGIN", new_y="NEXT")
    raw = bytes(pdf.output())
    if not password:
        return raw
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
    w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()
