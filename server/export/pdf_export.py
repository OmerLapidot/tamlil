import html

from weasyprint import HTML

from export.docx_export import fmt_ts, group_turns

_PAGE = """<!doctype html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<style>
  @page {{ size: A4; margin: 22mm 18mm; }}
  body {{ font-family: "David", "Arial Hebrew", "Noto Sans Hebrew", sans-serif;
         font-size: 12pt; line-height: 1.7; direction: rtl; }}
  h1 {{ font-size: 18pt; }}
  p {{ margin: 0 0 8pt; }}
  .prefix {{ font-weight: bold; }}
</style></head><body><h1>{title}</h1>{body}</body></html>"""


def build_pdf(transcript: dict, title: str,
              include_timestamps: bool, include_speakers: bool) -> bytes:
    paras = []
    for turn in group_turns(transcript["segments"]):
        parts = []
        if include_speakers:
            parts.append(transcript["speakers"].get(turn["speaker"], turn["speaker"]))
        if include_timestamps:
            parts.append(f"[{fmt_ts(turn['start'])}]")
        prefix = (f'<span class="prefix">{html.escape(" ".join(parts))}: </span>'
                  if parts else "")
        paras.append(f"<p>{prefix}{html.escape(turn['text'])}</p>")
    page = _PAGE.format(title=html.escape(title), body="".join(paras))
    return HTML(string=page).write_pdf()
