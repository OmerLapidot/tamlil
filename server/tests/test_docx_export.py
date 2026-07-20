import io
import re
import zipfile

from export.docx_export import build_docx
from export.rtl import split_by_script

TR = {
    "version": 1,
    "speakers": {"S0": "דובר 1", "S1": 'עו"ד כהן'},
    "segments": [
        {"id": "a", "start": 0.0, "end": 2.0, "speaker": "S0", "text": "שלום", "confidence": 1.0},
        {"id": "b", "start": 2.0, "end": 4.0, "speaker": "S0", "text": "וברכה", "confidence": 1.0},
        {"id": "c", "start": 4.0, "end": 6.0, "speaker": "S1", "text": "גרסה 2 של API", "confidence": 1.0},
    ],
}


def _doc_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("word/document.xml").decode("utf-8")


def test_split_by_script_separates_hebrew_and_latin():
    parts = split_by_script("גרסה 2 של API בסדר")
    rtl_flags = [rtl for _, rtl in parts]
    assert True in rtl_flags and False in rtl_flags
    joined = "".join(t for t, _ in parts)
    assert joined == "גרסה 2 של API בסדר"


def test_split_by_script_does_not_classify_cjk_or_arabic_as_hebrew():
    for ch in ["中", "ا", "ก", "अ"]:
        parts = split_by_script(f"עברית {ch}")
        assert (ch, True) not in [(t.strip(), rtl) for t, rtl in parts if t.strip() == ch]
        non_hebrew = [rtl for t, rtl in parts if ch in t]
        assert non_hebrew == [False]


def test_docx_groups_turns_and_sets_rtl_flags():
    data = build_docx(TR, "בדיקה", include_timestamps=True, include_speakers=True)
    xml = _doc_xml(data)
    assert xml.count("<w:bidi/>") >= 3          # title + 2 turn paragraphs
    assert "דובר 1 [00:00]:" in re.sub(r"<[^>]+>", "", xml)
    assert "שלום וברכה" in re.sub(r"<[^>]+>", "", xml)   # same-speaker segments merged
    assert "<w:rtl/>" in xml
    # every run that contains Latin text must NOT be flagged rtl
    for run in re.findall(r"<w:r(?: [^>]*)?>.*?</w:r>", xml):
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", run))
        if re.search(r"[A-Za-z]", text):
            assert "<w:rtl/>" not in run, f"Latin run flagged RTL: {text}"
    # section-level <w:bidi/> must respect CT_SectPr element order (before docGrid)
    sect_pr = re.search(r"<w:sectPr.*?</w:sectPr>", xml).group(0)
    assert "<w:bidi/>" in sect_pr and "<w:docGrid" in sect_pr
    assert sect_pr.index("<w:bidi/>") < sect_pr.index("<w:docGrid")


def test_docx_without_speakers_or_timestamps():
    data = build_docx(TR, "בדיקה", include_timestamps=False, include_speakers=False)
    text = re.sub(r"<[^>]+>", "", _doc_xml(data))
    assert "דובר 1" not in text and "[00:00]" not in text and "שלום וברכה" in text
