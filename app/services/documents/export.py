from __future__ import annotations

from pathlib import Path

from docx import Document as DocxDocument
from docx.shared import Pt
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import safe_join
from app.db.models import Document
from app.schemas.document import DocumentContent, GeneratedExperience
from app.schemas.profile import ProfileData
from app.services.documents.grounding import content_to_text

log = get_logger(__name__)


def _contact_line(data: ProfileData) -> str:
    parts = [data.email, data.phone, data.location, data.linkedin, data.github, data.portfolio]
    return " | ".join(part for part in parts if part)


def _experience_heading(item: GeneratedExperience) -> str:
    dates = " - ".join(part for part in (item.start_date, item.end_date) if part)
    return " | ".join(part for part in (item.title, item.employer, dates) if part)


def _output_dir(job_id: int | None) -> Path:
    settings = get_settings()
    folder = "master" if job_id is None else f"job-{int(job_id)}"
    path = settings.documents_dir / folder
    path.mkdir(parents=True, exist_ok=True)
    return path


def _base_name(document: Document) -> str:
    safe_kind = "".join(ch for ch in document.kind if ch.isalnum() or ch in "-_") or "document"
    return f"{safe_kind}-v{int(document.version)}"


def export_docx(document: Document, content: DocumentContent, data: ProfileData) -> Path:
    docx = DocxDocument()
    style = docx.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    if document.kind == "cv":
        if data.full_name:
            docx.add_heading(data.full_name, level=0)
        if data.headline:
            docx.add_paragraph(data.headline)
        contact = _contact_line(data)
        if contact:
            docx.add_paragraph(contact)
        if content.summary:
            docx.add_heading("Professional Summary", level=1)
            docx.add_paragraph(content.summary)
        if content.skills:
            docx.add_heading("Skills", level=1)
            docx.add_paragraph(", ".join(content.skills))
        if content.experience:
            docx.add_heading("Experience", level=1)
            for item in content.experience:
                heading = docx.add_paragraph()
                run = heading.add_run(_experience_heading(item))
                run.bold = True
                for bullet in item.bullets:
                    docx.add_paragraph(bullet, style="List Bullet")
        if content.education:
            docx.add_heading("Education", level=1)
            for line in content.education:
                docx.add_paragraph(line)
        if content.certifications:
            docx.add_heading("Certifications", level=1)
            for line in content.certifications:
                docx.add_paragraph(line)
    elif document.kind == "cover_letter":
        docx.add_paragraph(f"{data.full_name}\n{_contact_line(data)}".strip())
        docx.add_paragraph("")
        for paragraph in content.cover_letter.split("\n\n"):
            if paragraph.strip():
                docx.add_paragraph(paragraph.strip())
    else:
        docx.add_heading("Application Answers", level=1)
        for answer in content.answers:
            docx.add_heading(answer.question, level=2)
            docx.add_paragraph(answer.answer or "[Needs your input before submission]")
            if answer.needs_confirmation:
                docx.add_paragraph("Needs confirmation from the candidate.")

    folder = _output_dir(document.job_id)
    path = safe_join(folder, f"{_base_name(document)}.docx")
    docx.save(path)
    return path


def export_pdf(document: Document, content: DocumentContent, data: ProfileData) -> Path:
    folder = _output_dir(document.job_id)
    path = safe_join(folder, f"{_base_name(document)}.pdf")
    styles = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=styles["BodyText"], fontSize=9.5, leading=13)
    bullet_style = ParagraphStyle("Bullet", parent=body, leftIndent=10)
    story = []

    if document.kind == "cv":
        if data.full_name:
            story.append(Paragraph(data.full_name, styles["Title"]))
        if data.headline:
            story.append(Paragraph(data.headline, body))
        contact = _contact_line(data)
        if contact:
            story.append(Paragraph(contact, body))
        story.append(Spacer(1, 6))
        if content.summary:
            story.append(Paragraph("Professional Summary", styles["Heading2"]))
            story.append(Paragraph(content.summary, body))
        if content.skills:
            story.append(Paragraph("Skills", styles["Heading2"]))
            story.append(Paragraph(", ".join(content.skills), body))
        if content.experience:
            story.append(Paragraph("Experience", styles["Heading2"]))
            for item in content.experience:
                story.append(Paragraph(f"<b>{_experience_heading(item)}</b>", body))
                if item.bullets:
                    story.append(
                        ListFlowable(
                            [ListItem(Paragraph(bullet, bullet_style), leftIndent=12) for bullet in item.bullets],
                            bulletType="bullet",
                            start="circle",
                        )
                    )
        if content.education:
            story.append(Paragraph("Education", styles["Heading2"]))
            for line in content.education:
                story.append(Paragraph(line, body))
        if content.certifications:
            story.append(Paragraph("Certifications", styles["Heading2"]))
            for line in content.certifications:
                story.append(Paragraph(line, body))
    elif document.kind == "cover_letter":
        if data.full_name:
            story.append(Paragraph(data.full_name, styles["Title"]))
        contact = _contact_line(data)
        if contact:
            story.append(Paragraph(contact, body))
        story.append(Spacer(1, 10))
        for paragraph in content.cover_letter.split("\n\n"):
            if paragraph.strip():
                story.append(Paragraph(paragraph.strip().replace("\n", "<br/>"), body))
                story.append(Spacer(1, 6))
    else:
        story.append(Paragraph("Application Answers", styles["Title"]))
        for answer in content.answers:
            story.append(Paragraph(f"<b>{answer.question}</b>", body))
            story.append(Paragraph(answer.answer or "[Needs your input before submission]", body))
            story.append(Spacer(1, 6))

    SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm
    ).build(story)
    return path


def export_document(document: Document, content: DocumentContent, data: ProfileData) -> tuple[str | None, str | None]:
    settings = get_settings()
    docx_path: Path | None = None
    pdf_path: Path | None = None
    try:
        docx_path = export_docx(document, content, data)
    except Exception as exc:  # noqa: BLE001
        log.warning("DOCX export failed for document %s: %s", document.id, exc)
    try:
        pdf_path = export_pdf(document, content, data)
    except Exception as exc:  # noqa: BLE001
        log.warning("PDF export failed for document %s: %s", document.id, exc)
    document.file_docx = (
        str(docx_path.relative_to(settings.data_dir)) if docx_path else document.file_docx
    )
    document.file_pdf = str(pdf_path.relative_to(settings.data_dir)) if pdf_path else document.file_pdf
    return document.file_docx, document.file_pdf


def plain_text(document: Document, content: DocumentContent) -> str:
    return content_to_text(content)
