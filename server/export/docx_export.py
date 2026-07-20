import io

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from export.rtl import FONT, add_rtl_paragraph, add_turn_paragraph


def fmt_ts(sec: float) -> str:
    s = int(sec)
    h, rem = divmod(s, 3600)
    m, ss = divmod(rem, 60)
    return f"{h}:{m:02d}:{ss:02d}" if h else f"{m:02d}:{ss:02d}"


def group_turns(segments: list[dict]) -> list[dict]:
    turns = []
    for seg in segments:
        if turns and turns[-1]["speaker"] == seg["speaker"]:
            turns[-1]["text"] += " " + seg["text"]
            turns[-1]["end"] = seg["end"]
        else:
            turns.append(dict(seg))
    return turns


def build_docx(transcript: dict, title: str,
               include_timestamps: bool, include_speakers: bool) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.name = FONT
    doc.styles["Normal"].font.size = Pt(12)
    for sect in doc.sections:
        sectPr = sect._sectPr
        bidi = sectPr.makeelement(qn("w:bidi"), {})
        anchor = next((el for tag in ("w:rtlGutter", "w:docGrid", "w:printerSettings")
                       for el in sectPr.findall(qn(tag))), None)
        if anchor is not None:
            anchor.addprevious(bidi)
        else:
            sectPr.append(bidi)

    add_rtl_paragraph(doc, title, size=18, bold=True, heading_level=1)

    for turn in group_turns(transcript["segments"]):
        parts = []
        if include_speakers:
            parts.append(transcript["speakers"].get(turn["speaker"], turn["speaker"]))
        if include_timestamps:
            parts.append(f"[{fmt_ts(turn['start'])}]")
        prefix = " ".join(parts) + ": " if parts else ""
        add_turn_paragraph(doc, prefix, turn["text"])

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
