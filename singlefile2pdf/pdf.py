"""Rendering del PDF A4 con reportlab."""

from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

from .classifier import Selection
from .extractor import Block, ExtractedImage

PAGE_W, PAGE_H = A4
MARGIN = 2 * cm
CONTENT_W = PAGE_W - 2 * MARGIN

TITLE_STYLE = ParagraphStyle(
    "CoverTitle", fontName="Helvetica-Bold", fontSize=19, leading=24,
    textColor=colors.HexColor("#1a1a2e"), spaceAfter=10,
)
COVER_META_STYLE = ParagraphStyle(
    "CoverMeta", fontName="Helvetica", fontSize=11, leading=16,
    textColor=colors.HexColor("#333333"), spaceAfter=4,
)
COVER_URL_STYLE = ParagraphStyle(
    "CoverUrl", fontName="Helvetica-Oblique", fontSize=9, leading=13,
    textColor=colors.HexColor("#666666"), spaceAfter=4,
)
H1_STYLE = ParagraphStyle(
    "H1", fontName="Helvetica-Bold", fontSize=15, leading=19,
    spaceBefore=16, spaceAfter=8, textColor=colors.HexColor("#1a1a2e"),
)
H2_STYLE = ParagraphStyle(
    "H2", fontName="Helvetica-Bold", fontSize=13, leading=17,
    spaceBefore=14, spaceAfter=6, textColor=colors.HexColor("#1a1a2e"),
)
H3_STYLE = ParagraphStyle(
    "H3", fontName="Helvetica-BoldOblique", fontSize=11.5, leading=15,
    spaceBefore=12, spaceAfter=5,
)
H4_STYLE = ParagraphStyle(
    "H4", fontName="Helvetica-Oblique", fontSize=11, leading=14,
    spaceBefore=10, spaceAfter=4,
)
BODY_STYLE = ParagraphStyle(
    "Body", fontName="Helvetica", fontSize=10.5, leading=15,
    alignment=TA_JUSTIFY, spaceAfter=8,
)
FORMULA_STYLE = ParagraphStyle(
    "Formula", fontName="Helvetica", fontSize=10.5, leading=15,
    alignment=TA_CENTER, spaceBefore=6, spaceAfter=6,
)
CAPTION_STYLE = ParagraphStyle(
    "Caption", fontName="Helvetica-Oblique", fontSize=9, leading=12,
    alignment=TA_CENTER, textColor=colors.HexColor("#555555"),
    spaceBefore=2, spaceAfter=10,
)
BIB_STYLE = ParagraphStyle(
    "Bib", fontName="Helvetica", fontSize=9.5, leading=13.5,
    alignment=TA_LEFT, spaceAfter=4, leftIndent=14, firstLineIndent=-14,
)

ALIGNMENTS = {"center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY, "left": TA_LEFT}

MAX_INLINE_IMG_PT = 160
MAX_DISPLAY_SCALE = 1.5


def _safe_image_file(image: ExtractedImage, cache_dir: str) -> str:
    path = os.path.join(cache_dir, image.slug)
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(image.data)
    return path


def _img_xml(image: ExtractedImage, path: str, avail_w: float, role: str) -> str:
    scale = 1.0
    if image.width > avail_w:
        scale = avail_w / image.width
    elif role == "display" and image.width < 220:
        scale = min(MAX_DISPLAY_SCALE, avail_w / image.width, 220 / image.width)
    w = image.width * scale
    h = image.height * scale
    if role == "inline" and w > MAX_INLINE_IMG_PT:
        f = MAX_INLINE_IMG_PT / w
        w, h = w * f, h * f
    return f'<img src="{path}" width="{w:.1f}" height="{h:.1f}" valign="middle"/>'


def _segments_to_markup(block: Block, cache_dir: str, avail_w: float) -> str:
    parts: list[str] = []
    for seg in block.segments:
        if seg.kind == "text":
            parts.append(seg.text)
        elif seg.image is not None:
            path = _safe_image_file(seg.image, cache_dir)
            parts.append(_img_xml(seg.image, path, avail_w, "inline"))
    return "".join(parts).strip()


def _display_image_flowable(image: ExtractedImage, cache_dir: str, avail_w: float) -> Image:
    path = _safe_image_file(image, cache_dir)
    scale = 1.0
    if image.width > avail_w:
        scale = avail_w / image.width
    elif image.width < 320:
        scale = min(MAX_DISPLAY_SCALE, avail_w / image.width, 320 / image.width)
    return Image(path, width=image.width * scale, height=image.height * scale)


def _heading_style(level: int) -> ParagraphStyle:
    return {1: H1_STYLE, 2: H2_STYLE, 3: H3_STYLE}.get(level, H4_STYLE)


def _block_to_flowables(
    block: Block, cache_dir: str, avail_w: float
) -> list:
    if block.kind == "heading":
        return [Paragraph(_escape_markup(block.text), _heading_style(block.level))]

    if block.kind == "display_formula":
        flows: list = []
        for seg in block.segments:
            if seg.kind == "image" and seg.image is not None:
                flows.append(_display_image_flowable(seg.image, cache_dir, avail_w))
            elif seg.kind == "text" and seg.text.strip():
                flows.append(Paragraph(seg.text, FORMULA_STYLE))
        return [KeepTogether(flows)] if len(flows) > 1 else flows

    if block.kind == "figure":
        flows = []
        for seg in block.segments:
            if seg.kind == "image" and seg.image is not None:
                flows.append(_display_image_flowable(seg.image, cache_dir, avail_w))
            elif seg.kind == "text" and seg.text.strip():
                flows.append(Paragraph(seg.text, CAPTION_STYLE))
        return [KeepTogether(flows)] if len(flows) > 1 else flows

    align = ALIGNMENTS.get(block.align, TA_JUSTIFY if block.kind == "paragraph" else TA_LEFT)
    style = ParagraphStyle(
        f"body_{block.bid}", parent=BODY_STYLE, alignment=align,
        leftIndent=10 if block.kind == "list_item" else 0,
    )
    markup = _segments_to_markup(block, cache_dir, avail_w * 0.95)
    if not markup:
        return []
    return [Paragraph(markup, style)]


def _escape_markup(text: str) -> str:
    text = re.sub(r"<(?!/?(b|i|u|super|sub|br)\b)[^>]*>", "", text)
    return text


def _cover_page(meta: dict[str, str], selection: Selection) -> list:
    flows: list = [Spacer(1, 4 * cm)]
    flows.append(Paragraph(_escape_markup(selection.title or meta.get("title", "Documento")), TITLE_STYLE))
    flows.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#cccccc"), spaceAfter=14))

    if selection.authors:
        flows.append(Paragraph(f"<b>Autore/i:</b> {_escape_markup(selection.authors)}", COVER_META_STYLE))
    if selection.date:
        flows.append(Paragraph(f"<b>Data:</b> {_escape_markup(selection.date)}", COVER_META_STYLE))
    if selection.source:
        flows.append(Paragraph(f"<b>Fonte:</b> {_escape_markup(selection.source)}", COVER_META_STYLE))
    url = meta.get("url", "")
    if url:
        flows.append(Paragraph(f"<b>URL:</b> {_escape_markup(url)}", COVER_URL_STYLE))
    flows.append(Spacer(1, 1.5 * cm))
    flows.append(Paragraph(
        f"Estratto con singlefile2pdf il {datetime.now().strftime('%d/%m/%Y alle %H:%M')}",
        COVER_URL_STYLE,
    ))
    flows.append(PageBreak())
    return flows


def render_pdf(
    meta: dict[str, str],
    blocks: list[Block],
    selection: Selection,
    out_path: str,
) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="sf2pdf_") as cache_dir:
        doc = SimpleDocTemplate(
            out_path,
            pagesize=A4,
            leftMargin=MARGIN, rightMargin=MARGIN,
            topMargin=MARGIN, bottomMargin=MARGIN,
            title=selection.title or meta.get("title", ""),
            author=selection.authors or "",
        )

        by_id = {b.bid: b for b in blocks}
        flows: list = _cover_page(meta, selection)

        bib_ids = [b for b in selection.bibliography if b in by_id]
        keep_ids = [b for b in selection.keep if b in by_id and b not in bib_ids]

        for bid in keep_ids:
            flows.extend(_block_to_flowables(by_id[bid], cache_dir, CONTENT_W))

        if bib_ids:
            flows.append(Spacer(1, 12))
            flows.append(Paragraph("Bibliografia", H1_STYLE))
            for bid in bib_ids:
                markup = _segments_to_markup(by_id[bid], cache_dir, CONTENT_W)
                if markup:
                    flows.append(Paragraph(markup, BIB_STYLE))

        if not flows[:-1]:
            flows.append(Paragraph("Nessun contenuto selezionato.", BODY_STYLE))

        doc.build(flows)

    return out_path
