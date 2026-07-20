from export.pdf_export import build_pdf
from tests.test_docx_export import TR


def test_pdf_renders():
    data = build_pdf(TR, "בדיקה", include_timestamps=True, include_speakers=True)
    assert data[:5] == b"%PDF-"
    assert len(data) > 2000


def test_pdf_without_options():
    data = build_pdf(TR, "בדיקה", include_timestamps=False, include_speakers=False)
    assert data[:5] == b"%PDF-"
