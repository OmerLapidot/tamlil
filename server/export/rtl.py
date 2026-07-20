"""RTL helpers for python-docx: per-script run splitting + bidi paragraph flags.

Rules (see hebrew-document-generator skill): <w:bidi/> on the paragraph,
<w:rtl/> ONLY on Hebrew runs, w:cs font + w:szCs size on every run,
w:b + w:bCs together for bold. Never pre-shape text with python-bidi.
"""
import re

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

_HEB = re.compile(r"[\u0590-\u05FF\uFB1D-\uFB4F]")
FONT = "David"


def _strong(ch):
    if _HEB.match(ch):
        return True
    if ch.isalpha():
        return False
    return None


def split_by_script(text: str) -> list[tuple[str, bool]]:
    default_rtl = next((s for s in (_strong(c) for c in text) if s is not None), True)
    segments, buf, buf_rtl = [], "", None
    for ch in text:
        s = _strong(ch)
        kind = s if s is not None else (buf_rtl if buf_rtl is not None else default_rtl)
        if buf_rtl is None or kind == buf_rtl:
            buf, buf_rtl = buf + ch, kind
        else:
            segments.append((buf, buf_rtl))
            buf, buf_rtl = ch, kind
    if buf:
        segments.append((buf, buf_rtl))
    return segments


def _bidi_paragraph(p):
    pPr = p._p.get_or_add_pPr()
    pPr.append(pPr.makeelement(qn("w:bidi"), {}))
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return p


def _emit_runs(p, text, *, size, bold):
    for segment, is_rtl in split_by_script(text):
        run = p.add_run(segment)
        rPr = run._r.get_or_add_rPr()
        rPr.append(rPr.makeelement(qn("w:rFonts"), {
            qn("w:ascii"): FONT, qn("w:hAnsi"): FONT, qn("w:cs"): FONT}))
        if bold:
            rPr.append(rPr.makeelement(qn("w:b"), {}))
            rPr.append(rPr.makeelement(qn("w:bCs"), {}))
        rPr.append(rPr.makeelement(qn("w:sz"), {qn("w:val"): str(size * 2)}))
        rPr.append(rPr.makeelement(qn("w:szCs"), {qn("w:val"): str(size * 2)}))
        if is_rtl:
            rPr.append(rPr.makeelement(qn("w:rtl"), {}))


def add_rtl_paragraph(doc, text, *, size=12, bold=False, heading_level=None):
    p = doc.add_heading(level=heading_level) if heading_level else doc.add_paragraph()
    _bidi_paragraph(p)
    _emit_runs(p, text, size=size, bold=bold)
    return p


def add_turn_paragraph(doc, prefix, text, *, size=12):
    p = _bidi_paragraph(doc.add_paragraph())
    if prefix:
        _emit_runs(p, prefix, size=size, bold=True)
    _emit_runs(p, text, size=size, bold=False)
    return p
