"""DOCX and PDF export for stored plain-text or rich-text resume versions."""
from __future__ import annotations
from io import BytesIO
from html import escape
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak

from app.services.resume_document import resume_blocks

ALIGN_DOCX = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}
ALIGN_PDF = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY}
SECTION_HEADINGS = {"PROFESSIONAL SUMMARY", "SUMMARY", "PROFILE", "TECHNICAL SKILLS", "SKILLS", "EXPERIENCE", "WORK EXPERIENCE", "PROJECTS", "EDUCATION", "CERTIFICATIONS", "ACHIEVEMENTS", "PUBLICATIONS"}


def _is_heading(block, index):
    text = "".join(run.get("text", "") for run in block.get("runs", [])).strip()
    return block.get("type") == "heading" or text.upper().rstrip(":") in SECTION_HEADINGS or (text.isupper() and len(text) < 48 and index > 1)



def _add_docx_hyperlink(paragraph, text: str, url: str, run_data: dict):
    """Add a real external hyperlink while retaining supported run styling."""
    relationship_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "205B46")
    properties.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(underline)
    if run_data.get("bold"):
        properties.append(OxmlElement("w:b"))
    if run_data.get("italic"):
        properties.append(OxmlElement("w:i"))
    if run_data.get("strike"):
        properties.append(OxmlElement("w:strike"))
    if run_data.get("font-family"):
        fonts = OxmlElement("w:rFonts")
        fonts.set(qn("w:ascii"), run_data["font-family"])
        fonts.set(qn("w:hAnsi"), run_data["font-family"])
        properties.append(fonts)
    size = run_data.get("font-size", "")
    match = re.fullmatch(r"([0-9.]+)(pt|px|em|rem)", size)
    if match:
        value, unit = float(match.group(1)), match.group(2)
        half_points = int(round((value if unit == "pt" else value * .75 if unit == "px" else value * 9) * 2))
        size_element = OxmlElement("w:sz")
        size_element.set(qn("w:val"), str(half_points))
        properties.append(size_element)
    run.append(properties)
    text_element = OxmlElement("w:t")
    text_element.text = text
    if text[:1].isspace() or text[-1:].isspace():
        text_element.set(qn("xml:space"), "preserve")
    run.append(text_element)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def render_docx(content: str, template: str = "clean", page_size: str = "A4", margins: str = "normal") -> bytes:
    word = Document()
    section = word.sections[0]
    section.page_width, section.page_height = (Inches(8.27), Inches(11.69)) if page_size == "A4" else (Inches(8.5), Inches(11))
    margin = {"narrow": .45, "normal": .65, "wide": .85}.get(margins, .65)
    section.top_margin = section.bottom_margin = Inches(margin)
    section.left_margin = section.right_margin = Inches(margin)
    normal = word.styles["Normal"]
    normal.font.name = "Aptos" if template != "classic" else "Calibri"
    normal.font.size = Pt(9 if template != "compact" else 8)
    normal.paragraph_format.space_after = Pt(3)
    blocks = resume_blocks(content)
    for index, block in enumerate(blocks):
        if block.get("type") == "pagebreak":
            paragraph = word.add_paragraph()
            paragraph.paragraph_format.page_break_before = True
            continue
        runs = block.get("runs", [])
        text = "".join(run.get("text", "") for run in runs).strip()
        if not text:
            continue
        is_heading = _is_heading(block, index)
        paragraph = word.add_paragraph(style="List Bullet" if block.get("type") == "li" and block.get("list") != "ol" else "List Number" if block.get("type") == "li" else None)
        paragraph.alignment = ALIGN_DOCX.get(block.get("align", "left"), WD_ALIGN_PARAGRAPH.LEFT)
        paragraph.paragraph_format.keep_together = True
        paragraph.paragraph_format.space_before = Pt(7 if is_heading else 0)
        paragraph.paragraph_format.space_after = Pt(3)
        for run_data in runs:
            text = run_data.get("text", "")
            href = run_data.get("href", "")
            if href.startswith(("http://", "https://", "mailto:", "tel:")):
                _add_docx_hyperlink(paragraph, text, href, run_data)
                continue
            run = paragraph.add_run(text)
            run.bold = bool(run_data.get("bold") or is_heading or (index == 0))
            run.italic = bool(run_data.get("italic"))
            run.underline = bool(run_data.get("underline"))
            if run_data.get("font-family"):
                run.font.name = run_data["font-family"]
            size = run_data.get("font-size", "")
            match = re.fullmatch(r"([0-9.]+)(pt|px|em|rem)", size)
            if match:
                value, unit = float(match.group(1)), match.group(2)
                run.font.size = Pt(value if unit == "pt" else value * .75 if unit == "px" else value * 9)
            color = run_data.get("color")
            if color and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                run.font.color.rgb = RGBColor.from_string(color[1:])
            elif is_heading:
                run.font.color.rgb = RGBColor(32, 86, 64)
            if run_data.get("strike"):
                run.font.strike = True
    out = BytesIO()
    word.save(out)
    return out.getvalue()


def render_pdf(content: str, template: str = "clean", page_size: str = "A4", margins: str = "normal") -> bytes:
    out = BytesIO()
    page = A4 if page_size == "A4" else letter
    margin_mm = {"narrow": 10, "normal": 16, "wide": 22}.get(margins, 16)
    pdf = SimpleDocTemplate(out, pagesize=page, rightMargin=margin_mm*mm, leftMargin=margin_mm*mm, topMargin=margin_mm*mm, bottomMargin=margin_mm*mm)
    styles = getSampleStyleSheet()
    body_size = 8 if template == "compact" else 9
    body = ParagraphStyle("ResumeBody", parent=styles["BodyText"], fontName="Helvetica", fontSize=body_size, leading=body_size*1.35, spaceAfter=3)
    heading = ParagraphStyle("ResumeHeading", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=10, leading=12, textColor=colors.HexColor("#205640"), spaceBefore=8, spaceAfter=3, keepWithNext=True)
    name = ParagraphStyle("ResumeName", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=18, leading=21, alignment=TA_CENTER, textColor=colors.HexColor("#173d30"), spaceAfter=3)
    contact = ParagraphStyle("ResumeContact", parent=body, alignment=TA_CENTER, fontSize=8, spaceAfter=8)
    story = []
    blocks = resume_blocks(content)
    for index, block in enumerate(blocks):
        if block.get("type") == "pagebreak":
            story.append(PageBreak())
            continue
        runs = block.get("runs", [])
        text = "".join(run.get("text", "") for run in runs).strip()
        if not text:
            continue
        is_heading = _is_heading(block, index)
        style = name if index == 0 else contact if index == 1 and ("|" in text or "@" in text or "linkedin" in text.lower() or "github" in text.lower()) else heading if is_heading else body
        markup = []
        for run in runs:
            value = escape(run.get("text", "")).replace("\n", "<br/>")
            if run.get("bold") or is_heading or index == 0: value = f"<b>{value}</b>"
            if run.get("italic"): value = f"<i>{value}</i>"
            if run.get("underline"): value = f"<u>{value}</u>"
            if run.get("strike"): value = f"<strike>{value}</strike>"
            color = run.get("color")
            if color and re.fullmatch(r"#[0-9a-fA-F]{6}", color): value = f'<font color="{color}">{value}</font>'
            href = run.get("href")
            if href and href.startswith(("http://", "https://", "mailto:", "tel:")):
                value = f'<link href="{escape(href, quote=True)}" color="#205640">{value}</link>'
            markup.append(value)
        paragraph_text = "".join(markup)
        if block.get("type") == "li":
            paragraph_text = "&#8226; " + paragraph_text
        paragraph = Paragraph(paragraph_text, ParagraphStyle(f"ResumeBlock{index}", parent=style, alignment=ALIGN_PDF.get(block.get("align", "left"), TA_LEFT)))
        story.append(paragraph)
    pdf.build(story)
    return out.getvalue()
