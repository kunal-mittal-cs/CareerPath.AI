from pathlib import Path

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.database import db
from app.utils.timezone import format_ist
from app.services.object_storage import materialize_object

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

attempts = db["attempts"]
users = db["users"]

STORAGE_ROOT = Path("storage").resolve()


def get_current_user(request: Request):
    """Return the logged-in user, or None if the session is invalid."""
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None


def get_owned_attempt(attempt_id: str, user):
    """Fetch an attempt only if it belongs to the logged-in user."""
    try:
        oid = ObjectId(attempt_id)
    except Exception:
        raise HTTPException(
            status_code=404,
            detail="Attempt not found.",
        )

    attempt = attempts.find_one({
        "_id": oid,
        "user_id": user["_id"],
    })

    if not attempt:
        raise HTTPException(
            status_code=404,
            detail="Attempt not found.",
        )

    return attempt


def count_recorded_responses(interview):
    """
    Count responses with a saved transcript or recording.

    Transcripts are preferred. If no usable transcripts exist, saved
    recording metadata is used as a fallback.
    """
    recorded_count = interview.get("recorded_count")

    if recorded_count is not None:
        try:
            return max(0, int(recorded_count))
        except (TypeError, ValueError):
            pass

    transcripts = interview.get("transcripts") or {}

    transcript_count = sum(
        1
        for value in transcripts.values()
        if isinstance(value, str) and value.strip()
    )

    if transcript_count > 0:
        return transcript_count

    recordings = interview.get("recordings") or {}

    recording_count = sum(
        1
        for value in recordings.values()
        if isinstance(value, dict)
        and value.get("storage_path")
    )

    return recording_count


def prepare_attempt(attempt):
    """Prepare an attempt document for display in history.html."""
    attempt["id"] = str(attempt["_id"])

    created_at = attempt.get("created_at")

    attempt["created_display"] = (
        format_ist(created_at)
        if created_at
        else "Date unavailable"
    )

    assessment = attempt.get("assessment") or {}
    interview = attempt.get("interview") or {}

    assessment_status = assessment.get("status", "not_started")
    interview_status = interview.get("status", "not_started")

    attempt["assessment_status"] = assessment_status
    attempt["interview_status"] = interview_status

    # Assessment is complete only when it has been submitted and scored.
    assessment_done = (
        assessment_status == "submitted"
        and assessment.get("score") is not None
    )

    # Interview is score-ready only when completed, scored, and at least
    # one response was recorded.
    recorded_count = count_recorded_responses(interview)

    interview_done = (
        interview_status == "completed"
        and interview.get("score") is not None
        and recorded_count > 0
    )

    attempt["recorded_interview_count"] = recorded_count
    attempt["report_ready"] = assessment_done and interview_done

    # Determine the next useful action for an unfinished attempt.
    if interview_status == "completed":
        attempt["next_step_url"] = None
        attempt["next_step_label"] = None

    elif assessment_status == "submitted":
        attempt["next_step_url"] = (
            f"/interview/{attempt['id']}"
        )
        attempt["next_step_label"] = "Continue interview"

    elif assessment_status == "in_progress":
        attempt["next_step_url"] = (
            f"/assessment/{attempt['id']}"
        )
        attempt["next_step_label"] = "Continue assessment"

    else:
        attempt["next_step_url"] = (
            f"/assessment/{attempt['id']}"
        )
        attempt["next_step_label"] = "Start assessment"

    return attempt


def resume_file_path(attempt):
    """Resolve a saved resume path safely inside the storage directory."""
    resume = attempt.get("resume") or {}
    storage_name = resume.get("storage_name")

    if not storage_name:
        raise HTTPException(
            status_code=404,
            detail="Resume file not found.",
        )

    try:
        return materialize_object(storage_name)
    except Exception:
        raise HTTPException(status_code=404, detail="Resume file not found.")


def get_resume_filename(attempt, path):
    """Return the original filename when available."""
    resume = attempt.get("resume") or {}
    filename = resume.get("filename")

    if isinstance(filename, str) and filename.strip():
        # Avoid passing directory components as the download filename.
        return Path(filename).name

    return path.name


def get_resume_media_type(path):
    """Determine the response media type for supported resume files."""
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        return "application/pdf"

    if suffix == ".docx":
        return (
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        )

    return "application/octet-stream"


@router.get("/history")
def history_page(request: Request):
    """Display the logged-in user's saved career attempts."""
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            url="/login",
            status_code=303,
        )

    records = list(
        attempts.find({
            "user_id": user["_id"],
        }).sort("created_at", -1)
    )

    records = [
        prepare_attempt(record)
        for record in records
    ]

    return templates.TemplateResponse(
        request=request,
        name="history.html",
        context={
            "request": request,
            "user": user,
            "attempts": records,
        },
    )


@router.get("/attempt/{attempt_id}/resume")
def view_resume(request: Request, attempt_id: str):
    """Open a saved resume in the browser when supported."""
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            url="/login",
            status_code=303,
        )

    attempt = get_owned_attempt(attempt_id, user)
    path = resume_file_path(attempt)
    filename = get_resume_filename(attempt, path)
    media_type = get_resume_media_type(path)

    return FileResponse(
        path=str(path),
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline",
    )


@router.get("/attempt/{attempt_id}/resume/download")
def download_resume(request: Request, attempt_id: str):
    """Download a saved resume."""
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            url="/login",
            status_code=303,
        )

    attempt = get_owned_attempt(attempt_id, user)
    path = resume_file_path(attempt)
    filename = get_resume_filename(attempt, path)

    return FileResponse(
        path=str(path),
        media_type="application/octet-stream",
        filename=filename,
        content_disposition_type="attachment",
    )


@router.get("/attempt/{attempt_id}/analysis")
def view_resume_analysis(request: Request, attempt_id: str):
    """Display the saved resume analysis for a particular attempt."""
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            url="/login",
            status_code=303,
        )

    attempt = get_owned_attempt(attempt_id, user)

    return templates.TemplateResponse(
        request=request,
        name="analysis/result.html",
        context={
            "request": request,
            "user": user,
            "attempt": attempt,
            "attempt_id": str(attempt["_id"]),
            "history_view": True,
        },
    )