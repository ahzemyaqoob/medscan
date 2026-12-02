"""PDF report of a completed case (US-08, UC09, plan step 5.3).

What the PDF contains (and what it never contains)
  clinic name, patient name, case number, upload date, the X-ray as a picture, the doctor's diagnosis and notes,
  the doctor's name and the time of signing, and the AI-use statement (only if the AI really ran, D93).
  It NEVER contains the AI suggestion, its confidence, the heat-map, the urgency or the model version: patients
  must not see unreviewed AI output (D20, D27), and the report is meant to be handed on to a family doctor.

How it is made
  * ReportLab (platypus), A4, the typeface of the web pages (Atkinson Hyperlegible Next, OFL) so that Lithuanian
    letters are printed correctly (D105).
  * Every text from the database is escaped before it goes into a Paragraph (ReportLab reads a small XML-like markup)
    and characters the typeface does not have are replaced by "?", so a doctor's note can neither break the layout
    nor inject markup (SC-09).
  * The file is stored in instance/reports/ under a random name; report.pdf_filename holds the name (D46).
    It is made right after the review is saved (T8). If that fails, the review stays saved and the PDF is made when
    it is first requested (UC12 alternative flow 6a).
"""
import io
import logging
import os
import uuid
from datetime import timezone
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from flask import abort, current_app
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle
from sqlalchemy import update

from ..extensions import db
from ..models import Report

log = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
REGULAR, BOLD = "MedScan-Regular", "MedScan-Bold"
INK = colors.HexColor("#172B36")
MUTED = colors.HexColor("#51646E")
PETROL = colors.HexColor("#0B5C6E")
TINT = colors.HexColor("#E1EFF2")
FILM = colors.HexColor("#0E1B22")
LINE = colors.HexColor("#D6DFE3")

_fonts_ready = False


def _register_fonts():
    """Register the typeface once. The italic styles map to the regular face (no italic file is shipped)."""
    global _fonts_ready
    if _fonts_ready:
        return
    pdfmetrics.registerFont(TTFont(REGULAR, str(FONT_DIR / "AtkinsonHyperlegibleNext-Regular.ttf")))
    pdfmetrics.registerFont(TTFont(BOLD, str(FONT_DIR / "AtkinsonHyperlegibleNext-Bold.ttf")))
    pdfmetrics.registerFontFamily(REGULAR, normal=REGULAR, bold=BOLD, italic=REGULAR, boldItalic=BOLD)
    _fonts_ready = True


def printable(text):
    """Text safe for the PDF: only characters the typeface has ("?" instead of the others), tabs as spaces,
    line breaks kept. A doctor may paste anything into the notes."""
    _register_fonts()
    glyphs = pdfmetrics.getFont(REGULAR).face.charToGlyph
    out = []
    for ch in str(text or ""):
        if ch == "\n":
            out.append(ch)
        elif ch == "\t":
            out.append("    ")
        elif ch == "\r":
            continue
        elif ord(ch) in glyphs and ch.isprintable():
            out.append(ch)
        else:
            out.append("?")
    return "".join(out)


def _para(text, style):
    """A Paragraph from plain text: escaped, line breaks kept (SC-09)."""
    return Paragraph(escape(printable(text)).replace("\n", "<br/>"), style)


def _styles():
    base = dict(fontName=REGULAR, textColor=INK, alignment=TA_LEFT, splitLongWords=1)
    return {
        "clinic": ParagraphStyle("clinic", fontName=BOLD, fontSize=16, leading=20, textColor=PETROL),
        "doc": ParagraphStyle("doc", fontName=REGULAR, fontSize=11, leading=14, textColor=MUTED, alignment=2),
        "label": ParagraphStyle("label", fontName=BOLD, fontSize=8.5, leading=11, textColor=MUTED, spaceBefore=14, spaceAfter=2),
        "diagnosis": ParagraphStyle("diagnosis", fontName=BOLD, fontSize=20, leading=25, textColor=INK),
        "text": ParagraphStyle("text", fontSize=10.5, leading=15, **base),
        "key": ParagraphStyle("key", fontName=BOLD, fontSize=9, leading=12, textColor=MUTED),
        "value": ParagraphStyle("value", fontSize=10.5, leading=13, **base),
        "box": ParagraphStyle("box", fontSize=10, leading=14, **base),
        "caption": ParagraphStyle("caption", fontName=REGULAR, fontSize=8, leading=10, textColor=colors.HexColor("#DCE8EC")),
    }


# ----------------------------------------------------------------------------------------------- the picture
def _thumbnail(path, max_side=1000):
    """The stored X-ray as a grey JPEG of at most 1000 px (a small PDF). None if it cannot be read: the report
    is then made without the picture, because the diagnosis matters more (UC12 6a)."""
    try:
        with Image.open(path) as img:
            img.load()
            if img.mode.startswith("I"):                      # 16-bit X-rays: min-max to 8 bit, like in preprocessing (D6)
                img = img.convert("I")
                lo, hi = img.getextrema()
                scale = 255.0 / max(hi - lo, 1)
                img = img.point(lambda v: v * scale - lo * scale).convert("L")
            else:
                img = img.convert("L")
            img.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
        buf.seek(0)
        return buf, img.size
    except Exception:
        log.warning("report: the X-ray picture could not be read", exc_info=True)
        return None


# ----------------------------------------------------------------------------------------------- the document
class _NumberedCanvas(rl_canvas.Canvas):
    """Footer on every page: the disclaimer, the case number and "Page x of y" (y is known only at the end)."""
    footer_left = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self._footer(total)
            super().showPage()
        super().save()

    def _footer(self, total):
        width, _ = A4
        self.setStrokeColor(LINE)
        self.setLineWidth(0.6)
        self.line(20 * mm, 22 * mm, width - 20 * mm, 22 * mm)
        self.setFillColor(MUTED)
        self.setFont(REGULAR, 8)
        self.drawString(20 * mm, 17.5 * mm, "MedScan is a research prototype and not a certified medical device. "
                                             "The AI never replaces a doctor.")
        self.drawString(20 * mm, 13 * mm, self.footer_left)
        self.drawRightString(width - 20 * mm, 13 * mm, f"Page {self._pageNumber} of {total}")


def _local(value, tz):
    return value.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%Y-%m-%d %H:%M")


def build_pdf(report, image_path=None):
    """The PDF of `report` as bytes. Reads only; writes nothing (the caller stores it)."""
    _register_fonts()
    cfg = current_app.config
    tz = ZoneInfo(cfg["DISPLAY_TIMEZONE"])
    case = report.case
    ai_ran = case.prediction is not None
    st = _styles()
    clinic = cfg["CLINIC_NAME"]
    width, _ = A4
    content_w = width - 40 * mm

    story = []
    # header: clinic left, document title right, a petrol rule below
    head = Table([[_para(clinic, st["clinic"]), _para("Chest X-ray report", st["doc"])]],
                 colWidths=[content_w * 0.62, content_w * 0.38])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LINEBELOW", (0, 0), (-1, 0), 1.4, PETROL),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story += [head, Spacer(1, 12)]

    # facts on the left, the X-ray on the right
    facts = [("Patient", case.patient.full_name), ("Case number", f"#{case.id}"),
             ("X-ray uploaded", _local(case.submitted_at, tz)), ("Report date", _local(report.created_at, tz))]
    fact_table = Table([[_para(k, st["key"]), _para(v, st["value"])] for k, v in facts], colWidths=[30 * mm, 62 * mm])
    fact_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                    ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                                    ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE)]))
    picture = _thumbnail(image_path) if image_path else None
    if picture:
        jpeg, (iw, ih) = picture
        box_w, box_h = 62 * mm, 68 * mm
        scale = min((box_w - 8) / iw, (box_h - 26) / ih)
        from reportlab.platypus import Image as RLImage
        img = RLImage(jpeg, width=iw * scale, height=ih * scale)
        cell = Table([[img], [_para(f"X-ray, case #{case.id}", st["caption"])]], colWidths=[box_w])
        cell.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), FILM), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                  ("TOPPADDING", (0, 0), (0, 0), 8), ("BOTTOMPADDING", (0, 0), (0, 0), 4),
                                  ("TOPPADDING", (0, 1), (0, 1), 0), ("BOTTOMPADDING", (0, 1), (0, 1), 7),
                                  ("LEFTPADDING", (0, 1), (0, 1), 8)]))
    else:
        cell = _para("The X-ray picture is not part of this report.", st["text"])
    top = Table([[fact_table, cell]], colWidths=[content_w - 66 * mm, 66 * mm])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    story.append(top)

    # the result
    story.append(_para("DIAGNOSIS (CONFIRMED BY THE DOCTOR)", st["label"]))
    story.append(_para("Other finding (see notes)" if report.final_class == "Other" else report.final_class, st["diagnosis"]))
    if report.notes:
        story.append(_para("DOCTOR'S NOTES", st["label"]))
        story.append(_para(report.notes, st["text"]))
    story.append(_para("CONFIRMED BY", st["label"]))
    story.append(_para(f"Dr {report.doctor.full_name}, {_local(report.created_at, tz)} ({cfg['DISPLAY_TIMEZONE']})", st["text"]))

    # D93: the statement about AI use must be true
    statement = ("AI-assisted pre-screening was used to sort the X-rays by urgency. The diagnosis was made and "
                 "confirmed by the doctor named above." if ai_ran else "The diagnosis was made by the doctor named above.")
    box = Table([[_para(statement, st["box"])]], colWidths=[content_w])
    box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), TINT), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [Spacer(1, 18), box]

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"MedScan report, case #{case.id}", author=clinic,
                          subject="Chest X-ray report", creator="MedScan")
    frame = Frame(20 * mm, 28 * mm, content_w, A4[1] - 46 * mm, id="body",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)   # no padding: tables align with the text
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    canvas_class = type("Canvas", (_NumberedCanvas,), {"footer_left": f"{clinic} · case #{case.id}"})
    doc.build(story, canvasmaker=canvas_class)
    return buf.getvalue()


# ----------------------------------------------------------------------------------------------- storage
def _write_atomically(path, data):
    """Write to a temporary file first, so a stopped server never leaves a half-written PDF under the real name."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def store_pdf(report):
    """Make the PDF and store it; returns its path. The name is random (D46) and is saved in report.pdf_filename
    with a conditional update, so two requests that make the PDF at the same moment end with one file."""
    folder = current_app.config["REPORT_FOLDER"]
    folder.mkdir(parents=True, exist_ok=True)
    image = None
    if report.case.image_filename:
        candidate = current_app.config["UPLOAD_FOLDER"] / report.case.image_filename
        image = candidate if candidate.is_file() else None
    known = report.pdf_filename                                    # read before the (slow) build, not after it
    name = known or f"{uuid.uuid4().hex}.pdf"
    data = build_pdf(report, image)
    path = folder / name
    _write_atomically(path, data)
    if not known:
        claimed = db.session.execute(
            update(Report).where(Report.id == report.id, Report.pdf_filename.is_(None))
            .values(pdf_filename=name).execution_options(synchronize_session=False)).rowcount
        db.session.commit()
        db.session.refresh(report)
        if claimed != 1:                                       # another request was faster: keep its file
            path.unlink(missing_ok=True)
            path = folder / report.pdf_filename
    return path


def try_store_pdf(report_id):
    """Right after T8: the review is already saved, so a failing PDF must not turn into an error (UC12 6a)."""
    try:
        report = db.session.get(Report, report_id)
        store_pdf(report)
        return True
    except Exception:
        db.session.rollback()
        log.warning("PDF report of report %s could not be made now; it is made when it is first requested", report_id,
                    exc_info=True)
        return False


def download_name(case):
    """The name the browser proposes: no personal data in a file name that may end up in a download folder."""
    return f"medscan-report-case-{case.id}.pdf"


def pdf_path(case):
    """Path of the PDF of a completed case (S2). 404 for a case without a final report. If the file is missing
    or was never made, it is made now. The file name comes from the database (SC-06)."""
    report = case.report
    if case.status != "completed" or report is None:
        abort(404)
    if report.pdf_filename:
        path = current_app.config["REPORT_FOLDER"] / report.pdf_filename
        if path.is_file():
            return path
    try:
        return store_pdf(report)
    except Exception:
        db.session.rollback()
        log.error("PDF report of case %s could not be made", case.id, exc_info=True)
        abort(500)
