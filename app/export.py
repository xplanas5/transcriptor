"""Exportació de transcripcions i documents estructurats."""
import io
import json
import re
from datetime import datetime


def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _sub_time(seconds: float, sep: str) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _cue_text(seg: dict) -> str:
    return f"{seg['speaker']}: {seg['text']}" if seg.get("speaker") else seg["text"]


def subtitle_cues(segments: list[dict], max_chars: int = 84, max_secs: float = 6.0) -> list[dict]:
    """Parteix els segments llargs en subtítols llegibles fent servir els temps per paraula.
    Els segments corregits a mà es mantenen sencers perquè les paraules ja no coincideixen."""
    cues = []
    for s in segments:
        words = s.get("words") or []
        if s.get("edited") or not words or len(s["text"]) <= max_chars:
            cues.append(s)
            continue
        current = []
        for w in words:
            current.append(w)
            text = "".join(x["word"] for x in current).strip()
            too_long = len(text) >= max_chars or w["end"] - current[0]["start"] >= max_secs
            sentence_end = text.endswith((".", "?", "!", ":", ";")) and len(text) > max_chars / 3
            if too_long or sentence_end:
                cues.append({"start": current[0]["start"], "end": w["end"], "text": text,
                             "speaker": s.get("speaker", "")})
                current = []
        if current:
            cues.append({"start": current[0]["start"], "end": current[-1]["end"],
                         "text": "".join(x["word"] for x in current).strip(), "speaker": s.get("speaker", "")})
    return cues


def to_srt(segments: list[dict]) -> str:
    return "\n".join(
        f"{i}\n{_sub_time(s['start'], ',')} --> {_sub_time(s['end'], ',')}\n{_cue_text(s)}\n"
        for i, s in enumerate(subtitle_cues(segments), 1)
    )


def to_vtt(segments: list[dict]) -> str:
    cues = "\n".join(
        f"{_sub_time(s['start'], '.')} --> {_sub_time(s['end'], '.')}\n{_cue_text(s)}\n"
        for s in subtitle_cues(segments)
    )
    return "WEBVTT\n\n" + cues


def to_txt(segments: list[dict], timestamps: bool) -> str:
    from .structure import plain_text
    return plain_text(segments, timestamps) + "\n"


def job_meta(job: dict, transcript: dict) -> list[str]:
    created = datetime.fromtimestamp(job["created"]).strftime("%d/%m/%Y %H:%M")
    return [
        f"Fitxer: {job['filename']}",
        f"Durada: {fmt_time(transcript['duration'])}  ·  Data: {created}",
        f"Transcripció automàtica amb {transcript['model']} (projecte Aina, BSC)",
    ]


def to_json(job: dict, transcript: dict) -> str:
    return json.dumps({"job": job, "transcript": transcript}, ensure_ascii=False, indent=2)


_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*)")


def _add_inline(paragraph, text: str):
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("*") and part.endswith("*") and len(part) > 1:
            paragraph.add_run(part[1:-1]).italic = True
        else:
            paragraph.add_run(part)


def _markdown_to_docx(doc, markdown: str):
    """Conversor Markdown bàsic (títols, llistes, taules, negreta i cursiva)."""
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                ncols = max(len(r) for r in rows)
                table = doc.add_table(rows=len(rows), cols=ncols)
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, cell in enumerate(row):
                        p = table.cell(r, c).paragraphs[0]
                        _add_inline(p, cell)
                        if r == 0:
                            for run in p.runs:
                                run.bold = True
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)", stripped)
        if heading:
            doc.add_heading(heading.group(2).strip("# "), level=len(heading.group(1)))
        elif re.match(r"^[-*•]\s+", stripped):
            _add_inline(doc.add_paragraph(style="List Bullet"), re.sub(r"^[-*•]\s+", "", stripped))
        elif re.match(r"^\d+[.)]\s+", stripped):
            _add_inline(doc.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", stripped))
        else:
            _add_inline(doc.add_paragraph(), stripped)
        i += 1


def _new_doc(title: str, meta: list[str]):
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    doc.add_heading(title, level=0)
    for line in meta:
        run = doc.add_paragraph().add_run(line)
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    return doc


def _save(doc) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def transcript_docx(title: str, meta: list[str], segments: list[dict], timestamps: bool) -> bytes:
    from docx.shared import RGBColor

    doc = _new_doc(title, meta)
    doc.add_heading("Transcripció", level=1)
    current = None
    for s in segments:
        p = doc.add_paragraph()
        if timestamps:
            run = p.add_run(f"[{fmt_time(s['start'])}] ")
            run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
        speaker = s.get("speaker") or ""
        if speaker and speaker != current:
            p.add_run(f"{speaker}: ").bold = True
        current = speaker or current
        p.add_run(s["text"])
    return _save(doc)


def markdown_docx(title: str, meta: list[str], markdown: str) -> bytes:
    doc = _new_doc(title, meta)
    _markdown_to_docx(doc, markdown)
    return _save(doc)


# --- Acta amb l'estil del CRP Osona (habilitat fes-acta) ----------------------------

CRP_RED = "C8102E"


def _shade(element, fill: str):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    pr = element.get_or_add_tcPr() if hasattr(element, "get_or_add_tcPr") else element.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pr.append(shd)


def _before_tbl_look(tbl_pr, element):
    # L'esquema de Word exigeix que w:tblLook sigui l'últim element de w:tblPr
    from docx.oxml.ns import qn

    look = tbl_pr.find(qn("w:tblLook"))
    if look is not None:
        look.addprevious(element)
    else:
        tbl_pr.append(element)


def _cell_margins(table, twips: int = 100):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    mar = OxmlElement("w:tblCellMar")
    for side in ("top", "left", "bottom", "right"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(twips))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    _before_tbl_look(tbl_pr, mar)


def _table_borders(table, color: str = "BFBFBF"):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:color"), color)
        borders.append(el)
    _before_tbl_look(table._tbl.tblPr, borders)


def _page_number(paragraph):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if kind:
            fld = OxmlElement("w:fldChar")
            fld.set(qn("w:fldCharType"), kind)
        else:
            fld = OxmlElement("w:instrText")
            fld.set(qn("xml:space"), "preserve")
            fld.text = text
        run._r.append(fld)
    return run


def crp_acta_docx(markdown: str, logo_path, with_logo: bool = True) -> bytes:
    """Genera l'acta en Word seguint l'estil del CRP Osona definit a l'habilitat fes-acta."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    red = RGBColor.from_string(CRP_RED if with_logo else "1F3864")
    doc = Document()
    for section in doc.sections:
        section.top_margin = section.bottom_margin = Cm(2.5)
        section.left_margin = section.right_margin = Cm(2.5)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.space_after = Pt(6)
    for name, size in (("Heading 1", 15), ("Heading 2", 13), ("Heading 3", 11.5)):
        st = doc.styles[name]
        st.font.name = "Calibri"
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.italic = False
        st.font.color.rgb = red
        st.paragraph_format.space_before = Pt(14 if name == "Heading 1" else 10)
        st.paragraph_format.space_after = Pt(4)

    # Peu de pàgina: banda gris amb el número de pàgina centrat en vermell
    footer = doc.sections[0].footer.paragraphs[0]
    _shade(footer._p, "E6E6E6")  # abans de l'alineació: w:shd va abans de w:jc
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    num = _page_number(footer)
    num.bold = True
    num.font.color.rgb = red

    if with_logo:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p.add_run().add_picture(str(logo_path), width=Cm(4.5))  # l'alçada es manté proporcional

    lines = markdown.splitlines()
    i, seen_title, seen_subtitle = 0, False, False
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                ncols = max(len(r) for r in rows)
                table = doc.add_table(rows=len(rows), cols=ncols)
                table.alignment = WD_TABLE_ALIGNMENT.CENTER
                _table_borders(table)
                _cell_margins(table)
                for r, row in enumerate(rows):
                    for c in range(ncols):
                        cell = table.cell(r, c)
                        para = cell.paragraphs[0]
                        para.paragraph_format.space_after = Pt(0)
                        _add_inline(para, row[c] if c < len(row) else "")
                        if r == 0:
                            _shade(cell._tc, CRP_RED if with_logo else "1F3864")
                            for run in para.runs:
                                run.bold = True
                                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                doc.add_paragraph()
            continue

        heading = re.match(r"^(#{1,4})\s+(.*)", stripped)
        if heading:
            level, text = len(heading.group(1)), heading.group(2).strip()
            if level == 1 and not seen_title:
                seen_title = True
                run = doc.add_paragraph().add_run(text)
                run.bold = True
                run.font.size = Pt(26)
                run.font.color.rgb = red
            else:
                doc.add_heading(text, level=min(level - 1, 3) or 1)
        elif seen_title and not seen_subtitle and re.fullmatch(r"\*\*[^*]+\*\*", stripped):
            seen_subtitle = True
            run = doc.add_paragraph().add_run(stripped.strip("*"))
            run.font.size = Pt(14)
        elif re.match(r"^\*?Paraules clau", stripped):
            run = doc.add_paragraph().add_run(stripped.strip("*"))
            run.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        elif re.match(r"^[-*•]\s+", stripped):
            _add_inline(doc.add_paragraph(style="List Bullet"), re.sub(r"^[-*•]\s+", "", stripped))
        elif (m := re.match(r"^(\d+)[.)]\s+(.*)", stripped)):
            # Numeració escrita a mà perquè cada llista de conclusions comenci per 1
            para = doc.add_paragraph()
            para.paragraph_format.left_indent = Cm(1.2)
            para.paragraph_format.first_line_indent = Cm(-0.6)
            para.paragraph_format.space_after = Pt(2)
            para.add_run(f"{m.group(1)}.\t")
            _add_inline(para, m.group(2))
        else:
            _add_inline(doc.add_paragraph(), stripped)
        i += 1
    return _save(doc)
