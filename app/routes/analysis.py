
import logging
import uuid
from pathlib import Path

from bson import ObjectId
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.database import db
from app.services.resume_parser import extract_text
from app.agents.orchestrator import orchestrator
from app.utils.timezone import now_utc
from app.config import LOCAL_STORAGE_DIR, MAX_UPLOAD_MB
from app.services.object_storage import put_object, delete_object

logger = logging.getLogger(__name__)

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
attempts = db["attempts"]

STORAGE_DIR = Path(LOCAL_STORAGE_DIR)
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE = MAX_UPLOAD_MB * 1024 * 1024
MAX_JD_LENGTH = 30000
ALLOWED_EXTENSIONS = {".pdf", ".docx"}


def get_user(request: Request):
    """Return the authenticated user, or None if the session is invalid."""
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return db["users"].find_one({"_id": ObjectId(user_id)})
    except Exception:
        logger.warning("Unable to resolve the current session user.")
        return None


def validate_filename(original_name: str) -> str:
    """Validate an uploaded filename and return its allowed extension."""
    if not original_name or not original_name.strip():
        raise ValueError("Please select a file.")

    extension = Path(original_name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Please upload a PDF or DOCX file.")

    return extension


def save_upload(file_bytes: bytes, original_name: str) -> str:
    """Save an upload using a generated filename, never the user filename."""
    extension = validate_filename(original_name)

    if not file_bytes:
        raise ValueError("The uploaded file is empty.")

    if len(file_bytes) > MAX_FILE_SIZE:
        raise ValueError(f"Each uploaded file must be {MAX_UPLOAD_MB} MB or smaller.")

    filename = f"{uuid.uuid4().hex}{extension}"
    try:
        put_object(f'analysis/{filename}', file_bytes, 'application/pdf' if extension == '.pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    except Exception:
        logger.exception("Unable to save an uploaded file.")
        raise

    return f'analysis/{filename}' 


def render_upload_error(
    request: Request,
    user,
    message: str,
    status_code: int = 400,
):
    """Render the upload page with a safe, user-facing error message."""
    return templates.TemplateResponse(
        request=request,
        name="analysis/upload.html",
        context={
            "user": user,
            "error": message,
        },
        status_code=status_code,
    )


def cleanup_files(paths: list[str]) -> None:
    """Remove objects created by a request that did not complete successfully."""
    for key in paths:
        try: delete_object(key)
        except Exception: logger.exception("Unable to clean up uploaded object %s", key)


@router.get("/analysis", response_class=HTMLResponse)
def analysis_page(request: Request):
    user = get_user(request)

    if not user:
        return RedirectResponse(url="/login", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="analysis/upload.html",
        context={
            "user": user,
            "error": None,
        },
    )


@router.get("/analysis/{attempt_id}/download")
def download_analysis_report(request: Request, attempt_id: str):
    """Download the authenticated user's saved resume analysis as a PDF."""
    user = get_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    try:
        attempt = attempts.find_one({"_id": ObjectId(attempt_id), "user_id": user["_id"]})
    except Exception:
        attempt = None
    if not attempt:
        return RedirectResponse(url="/history", status_code=303)
    from io import BytesIO
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    analysis = attempt.get("analysis", {})
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=17*mm, leftMargin=17*mm, topMargin=17*mm, bottomMargin=17*mm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="CPBrand", parent=styles["Title"], textColor=colors.HexColor("#244b3d"), fontSize=22, spaceAfter=5))
    styles.add(ParagraphStyle(name="CPSection", parent=styles["Heading2"], textColor=colors.HexColor("#315c43"), spaceBefore=12, spaceAfter=6))
    story = [Paragraph("careerpath.ai", styles["CPBrand"]), Paragraph("Resume Analysis Report", styles["Heading2"]),
             Paragraph(escape(str(attempt.get("resume", {}).get("filename", "Resume"))), styles["BodyText"]), Spacer(1, 8),
             Paragraph(f"<b>Evidence match: {int(analysis.get('match_score', analysis.get('score', 0)) or 0)}%</b>", styles["Heading1"]),
             Paragraph(escape(str(analysis.get("overall_recommendation", "Review the findings below."))), styles["BodyText"]),
             Paragraph("Score dimensions", styles["CPSection"])]
    rows = [["Dimension", "Score", "Weight", "Points"]]
    for item in analysis.get("score_dimensions", []):
        rows.append([str(item.get("label", "")), f"{item.get('score',0)}/100", f"{item.get('weight',0)}%", str(item.get("weighted_points",0))])
    if len(rows) == 1: rows.append(["No dimension data", "—", "—", "—"])
    table = Table(rows, colWidths=[75*mm, 25*mm, 25*mm, 35*mm], repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#244b3d")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.35,colors.HexColor("#dce6df")),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f4f8f5")]),("PADDING",(0,0),(-1,-1),7)]))
    story.extend([table, Paragraph("Matched skills", styles["CPSection"]), Paragraph(escape(", ".join(analysis.get("matched_skills", []) or ["No recognised matches."])), styles["BodyText"]),
                  Paragraph("Skills to review", styles["CPSection"]), Paragraph(escape(", ".join(analysis.get("skill_gaps", []) or ["No identified gaps."])), styles["BodyText"]),
                  Paragraph("Recommendations", styles["CPSection"])])
    for item in (analysis.get("recommendations") or [])[:8]:
        story.append(Paragraph("• " + escape(str(item)), styles["BodyText"]))
    story.append(Paragraph("Agent execution", styles["CPSection"]))
    for item in (analysis.get("agent_trace") or [])[:12]:
        story.append(Paragraph(f"<b>{escape(str(item.get('agent','Agent')))}</b> — {escape(str(item.get('detail','')))}", styles["BodyText"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Decision-support estimate only. It is not a hiring probability or guarantee. Verify all extracted evidence against the original documents.", styles["Italic"]))
    doc.build(story)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": "attachment; filename=careerpath-analysis-report.pdf"})


@router.post("/analysis", response_class=HTMLResponse)
async def create_analysis(
    request: Request,
    resume: UploadFile = File(...),
    jd_file: UploadFile | None = File(None),
    jd_text: str = Form(""),
):
    user = get_user(request)

    if not user:
        return RedirectResponse(url="/login", status_code=303)

    saved_paths: list[str] = []
    attempt_saved = False
    workflow_id = None

    try:
        # Validate and read the resume with a size limit.
        if not resume.filename:
            raise ValueError("Please select a resume.")

        validate_filename(resume.filename)

        resume_bytes = await resume.read(MAX_FILE_SIZE + 1)

        if len(resume_bytes) > MAX_FILE_SIZE:
            raise ValueError("The resume must be 5 MB or smaller.")

        resume_name = save_upload(resume_bytes, resume.filename)
        saved_paths.append(resume_name)

        resume_text = extract_text(resume_bytes, resume.filename)
        resume_text = str(resume_text or "").strip()

        if not resume_text:
            raise ValueError(
                "No readable text was found in the resume. "
                "Try a text-based PDF or DOCX file. Scanned PDFs may "
                "require OCR before they can be analysed."
            )

        # Use the uploaded job-description file when supplied;
        # otherwise use the text entered into the form.
        jd_text = (jd_text or "").strip()
        jd_name = None
        jd_original_name = None

        if jd_file is not None and jd_file.filename:
            validate_filename(jd_file.filename)

            jd_bytes = await jd_file.read(MAX_FILE_SIZE + 1)

            if len(jd_bytes) > MAX_FILE_SIZE:
                raise ValueError(
                    "The job-description file must be 5 MB or smaller."
                )

            jd_name = save_upload(jd_bytes, jd_file.filename)
            saved_paths.append(jd_name)

            jd_original_name = jd_file.filename
            jd_text = str(
                extract_text(jd_bytes, jd_file.filename) or ""
            ).strip()

        if not jd_text:
            raise ValueError(
                "Please upload a readable job description or paste its text."
            )

        if len(jd_text) > MAX_JD_LENGTH:
            raise ValueError(
                "The job description is too long. "
                "Maximum length is 30,000 characters."
            )

        # Use the same unified, audited LangGraph pipeline as the workspace matcher.
        # Deterministic scoring remains authoritative; Gemini is an optional reasoning node.
        workflow_id = orchestrator.begin(user["_id"], "resume_analysis", [resume_name, jd_name] if jd_name else [resume_name])
        graph_result = orchestrator.run_match_graph(user["_id"], resume_text, jd_text, workflow_id)
        analysis_result = graph_result["analysis"]

        logger.info(
            "Resume analysis completed: type=%s",
            analysis_result.get("analysis_type", "unknown"),
        )

        attempt = {
            "user_id": user["_id"],
            "created_at": now_utc(),
            "status": "analysis_complete",
            "resume": {
                "filename": resume.filename,
                "storage_name": resume_name,
                "text": resume_text,
            },
            "job_description": {
                "filename": jd_original_name,
                "storage_name": jd_name,
                "text": jd_text,
            },
            "analysis": analysis_result,
            "workflow_id": workflow_id,
        }

        result = attempts.insert_one(attempt)
        attempt["_id"] = result.inserted_id
        attempt_saved = True
        orchestrator.finish(workflow_id, output_ref=str(result.inserted_id))

        return templates.TemplateResponse(
            request=request,
            name="analysis/result.html",
            context={
                "user": user,
                "attempt": attempt,
                "attempt_id": str(result.inserted_id),
            },
        )

    except ValueError as exc:
        logger.info("Resume analysis input rejected: %s", exc)

        if not attempt_saved:
            cleanup_files(saved_paths)
        if workflow_id:
            orchestrator.finish(workflow_id, status="failed")

        return render_upload_error(
            request,
            user,
            str(exc),
            status_code=400,
        )

    except Exception:
        logger.exception("Resume analysis request failed.")

        if not attempt_saved:
            cleanup_files(saved_paths)
        if workflow_id:
            orchestrator.finish(workflow_id, status="failed")

        return render_upload_error(
            request,
            user,
            "Analysis could not be completed. Please check your files "
            "and try again. If the problem continues, check the server log.",
            status_code=500,
        )

    finally:
        await resume.close()

        if jd_file is not None:
            await jd_file.close()
