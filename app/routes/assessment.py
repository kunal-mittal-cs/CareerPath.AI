
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.database import db
from app.services.assessment_generator import generate_assessment_questions
from app.utils.timezone import now_utc

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
attempts = db["attempts"]

DURATION_SECONDS = 10 * 60
LATE_SUBMISSION_GRACE_SECONDS = 5


def get_user(request: Request):
    """Return the signed-in user, or None."""
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return db["users"].find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None


def get_owned_attempt(attempt_id: str, user):
    """Only allow the owner of an analysis attempt to access it."""
    try:
        return attempts.find_one({
            "_id": ObjectId(attempt_id),
            "user_id": user["_id"],
        })
    except Exception:
        return None


def as_utc(value):
    """Normalise datetimes read from MongoDB to timezone-aware UTC."""
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def public_questions(questions):
    """
    Strip correct answers and explanations before sending questions
    to the browser.
    """
    result = []

    for question in questions or []:
        result.append({
            "question": question.get("question", ""),
            "options": question.get("options", []),
        })

    return result


def score_assessment(questions, answers):
    """Score valid saved answers. The score is from 0 to 10."""
    score = 0

    for index, question in enumerate(questions):
        selected = answers.get(str(index))

        if (
            isinstance(selected, int)
            and not isinstance(selected, bool)
            and selected == question.get("answer_index")
        ):
            score += 1

    return score


def render_assessment(request: Request, user, attempt, error=None):
    assessment = attempt.get("assessment") or {}
    deadline = as_utc(assessment.get("deadline_at"))
    now = as_utc(now_utc())

    seconds_left = 0
    if deadline:
        seconds_left = max(
            0,
            int((deadline - now).total_seconds()),
        )

    return templates.TemplateResponse(
        request=request,
        name="assessment/take.html",
        context={
            "user": user,
            "attempt_id": str(attempt["_id"]),
            "questions": public_questions(assessment.get("questions", [])),
            "saved_answers": assessment.get("answers", {}),
            "seconds_left": seconds_left,
            "error": error,
            "assessment_role": assessment.get("role", "Job-specific role"),
            "generation_method": assessment.get(
                "generation_method", "role_fallback"
            ),
        },
    )


def render_submitted(request: Request, user, attempt):
    assessment = attempt.get("assessment") or {}

    return templates.TemplateResponse(
        request=request,
        name="assessment/submitted.html",
        context={
            "user": user,
            "attempt_id": str(attempt["_id"]),
            "assessment": assessment,
            "score": assessment.get("score", 0),
            "total": len(assessment.get("questions", [])),
        },
    )


def build_assessment(attempt: dict) -> dict:
    """
    Generate the assessment once for an analysis attempt.

    Correct answers stay in the stored question objects and are never
    included in public_questions().
    """
    job_description = (
        (attempt.get("job_description") or {}).get("text") or ""
    )
    resume_text = (
        (attempt.get("resume") or {}).get("text") or ""
    )

    questions, metadata, generation_method = generate_assessment_questions(
        job_description=job_description,
        resume_text=resume_text,
        skill_gaps=(attempt.get("analysis") or {}).get("skill_gaps", []),
    )

    started_at = as_utc(now_utc())

    return {
        "started_at": started_at,
        "deadline_at": started_at + timedelta(seconds=DURATION_SECONDS),
        "submitted_at": None,
        "questions": questions,
        "answers": {},
        "score": None,
        "status": "in_progress",
        "role": metadata.get("role", "Job-specific role"),
        "seniority": metadata.get("seniority", "unknown"),
        "role_summary": metadata.get("role_summary", ""),
        "required_skills": metadata.get("required_skills", []),
        "focus_gaps": metadata.get("focus_gaps", []),
        "generation_method": generation_method,
    }


@router.get("/assessment/{attempt_id}", response_class=HTMLResponse)
def assessment_page(request: Request, attempt_id: str):
    user = get_user(request)

    if not user:
        return RedirectResponse("/login", status_code=303)

    attempt = get_owned_attempt(attempt_id, user)

    if not attempt:
        return RedirectResponse("/dashboard", status_code=303)

    assessment = attempt.get("assessment")

    # Generate only when this attempt has no assessment yet.
    if assessment is None:
        generated_assessment = build_assessment(attempt)

        # The conditional update prevents a refresh or concurrent request
        # from overwriting an assessment already saved by another request.
        attempts.update_one(
            {
                "_id": attempt["_id"],
                "user_id": user["_id"],
                "assessment": None,
            },
            {"$set": {"assessment": generated_assessment}},
        )

        # Re-read the stored version, which may have been created by
        # another concurrent request.
        attempt = get_owned_attempt(attempt_id, user)

        if not attempt:
            return RedirectResponse("/dashboard", status_code=303)

        assessment = attempt.get("assessment")

        # Handle legacy documents where the field is missing instead of null.
        if assessment is None:
            generated_assessment = build_assessment(attempt)
            attempts.update_one(
                {
                    "_id": attempt["_id"],
                    "user_id": user["_id"],
                    "assessment": {"$exists": False},
                },
                {"$set": {"assessment": generated_assessment}},
            )
            attempt = get_owned_attempt(attempt_id, user)
            assessment = (attempt or {}).get("assessment")

        if not assessment:
            return HTMLResponse(
                "Could not initialise the assessment. Please try again.",
                status_code=500,
            )

    if assessment.get("status") == "submitted":
        return render_submitted(request, user, attempt)

    deadline = as_utc(assessment.get("deadline_at"))
    now = as_utc(now_utc())

    # Auto-submit saved answers when the deadline has passed.
    if deadline and now > deadline + timedelta(
        seconds=LATE_SUBMISSION_GRACE_SECONDS
    ):
        score = score_assessment(
            assessment.get("questions", []),
            assessment.get("answers", {}),
        )

        attempts.update_one(
            {
                "_id": attempt["_id"],
                "user_id": user["_id"],
                "assessment.status": "in_progress",
            },
            {
                "$set": {
                    "assessment.status": "submitted",
                    "assessment.score": score,
                    "assessment.submitted_at": now,
                }
            },
        )

        attempt = get_owned_attempt(attempt_id, user)
        if not attempt:
            return RedirectResponse("/dashboard", status_code=303)

        return render_submitted(request, user, attempt)

    return render_assessment(request, user, attempt)


@router.post("/assessment/{attempt_id}/submit", response_class=HTMLResponse)
async def submit_assessment(request: Request, attempt_id: str):
    user = get_user(request)

    if not user:
        return RedirectResponse("/login", status_code=303)

    attempt = get_owned_attempt(attempt_id, user)

    if not attempt:
        return RedirectResponse("/dashboard", status_code=303)

    assessment = attempt.get("assessment")

    if not assessment:
        return RedirectResponse(
            f"/assessment/{attempt_id}",
            status_code=303,
        )

    if assessment.get("status") == "submitted":
        return render_submitted(request, user, attempt)

    questions = assessment.get("questions", [])
    if not questions:
        return HTMLResponse(
            "This assessment has no questions. Please start a new attempt.",
            status_code=400,
        )

    form = await request.form()
    answers = {}

    # Accept only answer fields belonging to this assessment.
    for index, question in enumerate(questions):
        field_name = f"answer_{index}"
        raw_value = form.get(field_name)

        if raw_value is None or raw_value == "":
            continue

        try:
            selected_index = int(raw_value)
        except (TypeError, ValueError):
            continue

        if 0 <= selected_index < len(question.get("options", [])):
            answers[str(index)] = selected_index

    now = as_utc(now_utc())
    deadline = as_utc(assessment.get("deadline_at"))

    # If the deadline has passed beyond the grace period, discard
    # submitted form answers and score only answers already saved.
    if deadline and now > deadline + timedelta(
        seconds=LATE_SUBMISSION_GRACE_SECONDS
    ):
        answers = assessment.get("answers", {})

    score = score_assessment(questions, answers)

    result = attempts.update_one(
        {
            "_id": attempt["_id"],
            "user_id": user["_id"],
            "assessment.status": "in_progress",
        },
        {
            "$set": {
                "assessment.answers": answers,
                "assessment.score": score,
                "assessment.submitted_at": now,
                "assessment.status": "submitted",
            }
        },
    )

    # Re-read the attempt in case another request submitted it first.
    attempt = get_owned_attempt(attempt_id, user)

    if not attempt:
        return RedirectResponse("/dashboard", status_code=303)

    assessment = attempt.get("assessment") or {}

    if assessment.get("status") != "submitted":
        return HTMLResponse(
            "The assessment could not be submitted. Please reload and try again.",
            status_code=409,
        )

    return render_submitted(request, user, attempt)
