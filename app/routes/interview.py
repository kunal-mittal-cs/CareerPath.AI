from pathlib import Path
import os

from bson import ObjectId
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, FileResponse, PlainTextResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.database import db
from app.services.interview_generator import generate_interview_questions
from app.services.interview_transcriber import transcribe_audio
from app.services.interview_evaluator import evaluate_interview
from app.utils.timezone import now_utc
from app.services.storage_paths import resolve_storage_path
from app.services.object_storage import put_object, get_object, materialize_object
from app.config import MAX_AUDIO_MB, LOCAL_STORAGE_DIR


router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

attempts = db["attempts"]
users = db["users"]

INTERVIEW_STORAGE = Path(LOCAL_STORAGE_DIR) / "interviews"
MAX_AUDIO_BYTES = MAX_AUDIO_MB * 1024 * 1024

ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/webm;codecs=opus",
    "audio/ogg",
    "audio/mp4",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
}


# ---------------------------------------------------------
# USER AND ATTEMPT HELPERS
# ---------------------------------------------------------

def get_current_user(request: Request):
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None


def get_owned_attempt(attempt_id: str, user: dict):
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


def report_url(attempt_id: str) -> str:
    return f"/report/{attempt_id}"


def question_key(index: int) -> str:
    return str(index)


def has_saved_recording(interview: dict, index: int) -> bool:
    recording = (
        (interview.get("recordings") or {}).get(str(index)) or {}
    )
    return bool(recording.get("storage_path"))


def has_saved_skip(interview: dict, index: int) -> bool:
    skipped = (interview.get("skipped") or {}).get(str(index))
    return bool(skipped)


def build_question_statuses(interview: dict) -> dict:
    """
    Build a status entry for every interview question.

    Existing saved statuses are preserved where possible.
    Recordings take precedence over skip markers.
    """
    questions = interview.get("questions") or []
    recordings = interview.get("recordings") or {}
    skipped = interview.get("skipped") or {}
    existing_statuses = interview.get("question_statuses") or {}

    statuses = {}

    for index in range(len(questions)):
        key = str(index)
        recording = recordings.get(key) or {}
        skip_record = skipped.get(key)
        existing = existing_statuses.get(key) or {}

        if recording.get("storage_path"):
            statuses[key] = {
                "status": "answered",
                "label": "Answer recorded",
            }
        elif skip_record:
            statuses[key] = {
                "status": "skipped",
                "label": "Skipped — No Response",
                "skipped_at": (
                    skip_record.get("skipped_at")
                    if isinstance(skip_record, dict)
                    else None
                ),
            }
        elif existing.get("status"):
            statuses[key] = existing
        else:
            statuses[key] = {
                "status": "not_recorded",
                "label": "No response recorded",
            }

    return statuses


# ---------------------------------------------------------
# INTERVIEW INITIALIZATION
# ---------------------------------------------------------

def ensure_interview(attempt: dict):
    """Generate and save interview questions once per attempt."""

    if attempt.get("interview"):
        return attempt["interview"]

    resume_text = attempt.get("resume", {}).get("text", "")
    jd_text = attempt.get("job_description", {}).get("text", "")

    skill_gaps = (attempt.get("analysis") or {}).get("skill_gaps", [])
    questions = generate_interview_questions(resume_text, jd_text, skill_gaps=skill_gaps)

    interview = {
        "status": "in_progress",
        "created_at": now_utc(),
        "current_question": 0,
        "questions": questions,
        "recordings": {},
        "skipped": {},
        "transcripts": {},
        "question_statuses": {},
        "completed_at": None,
        "evaluation_error": None,
        "score": None,
        "answered_count": 0,
        "skipped_count": 0,
    }

    attempts.update_one(
        {
            "_id": attempt["_id"],
            "user_id": attempt["user_id"],
            "interview": {"$exists": False},
        },
        {
            "$set": {
                "interview": interview,
            }
        },
    )

    refreshed = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": attempt["user_id"],
    })

    return (refreshed or {}).get("interview", interview)


# ---------------------------------------------------------
# COMPLETION PAGE
# ---------------------------------------------------------

def render_completed_page(
    request: Request,
    user: dict,
    attempt: dict,
):
    """Display the completion page before the detailed report."""

    interview = attempt.get("interview") or {}

    return templates.TemplateResponse(
        request=request,
        name="interview/completed.html",
        context={
            "user": user,
            "attempt_id": str(attempt["_id"]),
            "interview_status": interview.get(
                "status", "in_progress"
            ),
            "evaluation_error": interview.get("evaluation_error"),
            "evaluation_method": interview.get("evaluation_method"),
            "interview_score": interview.get("score"),
            "answered_count": interview.get("answered_count", 0),
            "skipped_count": interview.get("skipped_count", 0),
        },
    )


# ---------------------------------------------------------
# RENDER CURRENT INTERVIEW QUESTION
# ---------------------------------------------------------

def interview_page(
    request: Request,
    user: dict,
    attempt: dict,
    error=None,
):
    interview = ensure_interview(attempt)
    status = interview.get("status", "in_progress")

    if status in (
        "completed",
        "evaluating",
        "evaluation_failed",
    ):
        return render_completed_page(
            request,
            user,
            attempt,
        )

    questions = interview.get("questions") or []

    if not questions:
        raise HTTPException(
            status_code=500,
            detail="No interview questions are available.",
        )

    current_index = int(interview.get("current_question", 0))

    if current_index >= len(questions):
        return process_interview(
            str(attempt["_id"]),
            user,
            attempt,
        )

    recording = (
        interview.get("recordings", {}).get(
            str(current_index)
        )
    )

    skipped = (
        interview.get("skipped", {}).get(
            str(current_index)
        )
    )

    return templates.TemplateResponse(
        request=request,
        name="interview/take.html",
        context={
            "user": user,
            "attempt_id": str(attempt["_id"]),
            "question": questions[current_index],
            "question_index": current_index,
            "question_count": len(questions),
            "recording_saved": bool(recording),
            "question_skipped": bool(skipped),
            "error": error,
        },
    )


# ---------------------------------------------------------
# TRANSCRIBE AND EVALUATE THE INTERVIEW
# ---------------------------------------------------------

def process_interview(
    attempt_id: str,
    user: dict,
    attempt: dict,
):
    """
    Transcribe and evaluate recorded answers only.

    Skipped questions are retained in the saved question feedback,
    but are never sent to the evaluator and never receive a score.
    """

    # Always refresh the attempt before processing to avoid using
    # stale skipped/recording data.
    attempt = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    }) or attempt

    interview = attempt.get("interview") or {}
    status = interview.get("status")

    if status in ("completed", "evaluating"):
        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    if status not in ("in_progress", "evaluation_failed"):
        raise HTTPException(
            status_code=409,
            detail="The interview cannot be processed in its current state.",
        )

    questions = interview.get("questions") or []
    recordings = interview.get("recordings") or {}
    skipped = interview.get("skipped") or {}

    if not questions:
        raise HTTPException(
            status_code=500,
            detail="No interview questions are available.",
        )

    # Every question must have a recording or an explicit skip record.
    # Older records are repaired when the user finishes the interview.
    for index in range(len(questions)):
        key = str(index)
        recording = recordings.get(key) or {}
        skip_record = skipped.get(key)

        if recording.get("storage_path") or skip_record:
            continue

        # Repair an unanswered question by saving it as skipped.
        update = attempts.update_one(
            {
                "_id": attempt["_id"],
                "user_id": user["_id"],
                "interview.status": status,
                f"interview.recordings.{index}": {
                    "$exists": False
                },
                f"interview.skipped.{index}": {
                    "$exists": False
                },
            },
            {
                "$set": {
                    f"interview.skipped.{index}": {
                        "status": "skipped",
                        "label": "Skipped — No Response",
                        "skipped_at": now_utc(),
                        "reason": "No recording was saved",
                    },
                    f"interview.question_statuses.{index}": {
                        "status": "skipped",
                        "label": "Skipped — No Response",
                    },
                }
            },
        )

        # Reload in case a concurrent request changed this question.
        attempt = attempts.find_one({
            "_id": attempt["_id"],
            "user_id": user["_id"],
        }) or attempt

        interview = attempt.get("interview") or {}
        recordings = interview.get("recordings") or {}
        skipped = interview.get("skipped") or {}

        if (
            not (recordings.get(key) or {}).get("storage_path")
            and not skipped.get(key)
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Question {index + 1} could not be saved "
                    "as skipped. Please try again."
                ),
            )

    # Refresh the document before claiming processing.
    attempt = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    }) or attempt

    interview = attempt.get("interview") or {}
    status = interview.get("status")

    if status in ("completed", "evaluating"):
        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    recordings = interview.get("recordings") or {}
    skipped = interview.get("skipped") or {}

    claim = attempts.update_one(
        {
            "_id": attempt["_id"],
            "user_id": user["_id"],
            "interview.status": status,
        },
        {
            "$set": {
                "interview.status": "evaluating",
                "interview.evaluation_error": None,
            }
        },
    )

    if claim.modified_count != 1:
        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    answered_questions = []
    answers = []
    answered_indexes = []
    transcripts_by_question = {}
    question_statuses = {}

    try:
        # Transcribe only saved recordings.
        for index, question in enumerate(questions):
            key = str(index)
            recording = recordings.get(key) or {}

            if not recording.get("storage_path"):
                skip_record = skipped.get(key) or {}

                question_statuses[key] = {
                    "status": "skipped",
                    "label": "Skipped — No Response",
                    "skipped_at": (
                        skip_record.get("skipped_at")
                        if isinstance(skip_record, dict)
                        else None
                    ),
                }
                continue

            try: audio_path = materialize_object(recording["storage_path"])
            except Exception:
                audio_path = resolve_storage_path(INTERVIEW_STORAGE.resolve(), recording["storage_path"])
                if not audio_path: raise
            try: transcript = transcribe_audio(str(audio_path))
            finally:
                if str(audio_path).startswith('/tmp/careerpath-'): audio_path.unlink(missing_ok=True)
            transcript = (transcript or "").strip()

            answered_questions.append(question)
            answers.append(transcript)
            answered_indexes.append(index)

            transcript_record = {
                "question": question.get("question", ""),
                "text": transcript,
                "transcribed_at": now_utc(),
            }
            if transcript:
                transcript_key = f'interviews/{user["_id"]}/{attempt["_id"]}/question_{index + 1}.txt'
                put_object(transcript_key, transcript.encode('utf-8'), 'text/plain; charset=utf-8')
                transcript_record["storage_path"] = transcript_key
            transcripts_by_question[key] = transcript_record

            question_statuses[key] = {
                "status": "answered",
                "label": "Answer recorded",
            }

        result = {}
        score = None

        # No recorded answers means no interview score.
        if answered_questions:
            resume_text = (
                attempt.get("resume", {}).get("text", "")
            )
            jd_text = (
                attempt.get("job_description", {}).get(
                    "text", ""
                )
            )

            result = evaluate_interview(
                questions=answered_questions,
                answers=answers,
                resume_text=resume_text,
                jd_text=jd_text,
                skill_gaps=(attempt.get("analysis") or {}).get("skill_gaps", []),
            ) or {}

            raw_score = result.get("score")

            if raw_score is not None:
                score = max(0, min(100, int(raw_score)))

        # Match evaluator feedback back to the original question indexes.
        # The evaluator receives recorded questions only.
        evaluator_feedback = result.get("question_feedback") or []
        feedback_by_index = {}

        for position, original_index in enumerate(answered_indexes):
            if position >= len(evaluator_feedback):
                continue

            feedback = evaluator_feedback[position]

            if isinstance(feedback, dict):
                feedback_by_index[original_index] = dict(feedback)

        # Build report feedback for EVERY question in the interview.
        all_question_feedback = []

        for index, question in enumerate(questions):
            key = str(index)
            question_text = question.get(
                "question", "Interview question"
            )
            category = question.get(
                "category",
                question.get("type", "general"),
            )

            recording = recordings.get(key) or {}
            transcript_info = transcripts_by_question.get(key) or {}

            if question_statuses.get(key, {}).get("status") == "skipped":
                skip_record = skipped.get(key) or {}

                suggested_answer = (
                    question.get("model_answer")
                    or question.get("sample_answer")
                    or question.get("suggested_answer")
                )

                all_question_feedback.append({
                    "question_index": index,
                    "question": question_text,
                    "category": category,
                    "status": "skipped",
                    "score": None,
                    "feedback": "No response — skipped.",
                    "transcript": None,
                    "suggested_answer": suggested_answer,
                    "skipped_at": (
                        skip_record.get("skipped_at")
                        if isinstance(skip_record, dict)
                        else None
                    ),
                })
                continue

            feedback_item = feedback_by_index.get(index, {})
            feedback_item["question_index"] = index
            feedback_item.setdefault("question", question_text)
            feedback_item.setdefault("category", category)
            feedback_item["status"] = "answered"
            feedback_item["transcript"] = (
                transcript_info.get("text") or None
            )

            if not transcript_info.get("text"):
                feedback_item.setdefault(
                    "feedback",
                    "Recording saved, but a transcript was unavailable.",
                )

            # Do not invent a score if the evaluator did not provide one.
            if feedback_item.get("score") is None:
                feedback_item["score"] = None

            suggested_answer = (
                feedback_item.get("suggested_answer")
                or feedback_item.get("model_answer")
                or question.get("model_answer")
                or question.get("sample_answer")
                or question.get("suggested_answer")
            )

            if suggested_answer:
                feedback_item["suggested_answer"] = suggested_answer

            all_question_feedback.append(feedback_item)

        skipped_count = sum(
            1
            for index in range(len(questions))
            if question_statuses.get(str(index), {}).get("status")
            == "skipped"
        )

        # Persist every question status and the complete feedback list.
        update_result = attempts.update_one(
            {
                "_id": attempt["_id"],
                "user_id": user["_id"],
                "interview.status": "evaluating",
            },
            {
                "$set": {
                    "interview.transcripts": transcripts_by_question,
                    "interview.question_statuses": question_statuses,
                    "interview.score": score,
                    "interview.answered_count": len(answered_questions),
                    "interview.skipped_count": skipped_count,
                    "interview.strengths": (
                        result.get("strengths", [])
                        if answered_questions
                        else []
                    ),
                    "interview.weaknesses": (
                        result.get("weaknesses", [])
                        if answered_questions
                        else []
                    ),
                    "interview.recommendations": (
                        result.get("recommendations", [])
                        if answered_questions
                        else []
                    ),
                    "interview.question_feedback": all_question_feedback,
                    "interview.evaluation_method": (
                        result.get(
                            "evaluation_method",
                            "not_evaluated",
                        )
                        if answered_questions
                        else "not_evaluated"
                    ),
                    "interview.status": "completed",
                    "interview.completed_at": now_utc(),
                    "interview.evaluation_error": None,
                }
            },
        )

        if update_result.modified_count != 1:
            raise RuntimeError(
                "Could not save the interview evaluation."
            )

    except Exception as exc:
        # Avoid printing audio, transcript, or other sensitive data.
        print(
            "Interview processing failed:",
            type(exc).__name__,
        )

        attempts.update_one(
            {
                "_id": attempt["_id"],
                "user_id": user["_id"],
                "interview.status": "evaluating",
            },
            {
                "$set": {
                    "interview.status": "evaluation_failed",
                    "interview.evaluation_error": (
                        "Transcription or evaluation failed. "
                        "Please retry the interview evaluation."
                    ),
                }
            },
        )

        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    return RedirectResponse(
        f"/interview/{attempt_id}",
        status_code=303,
    )


# ---------------------------------------------------------
# START / RESUME INTERVIEW
# ---------------------------------------------------------

@router.get("/interview/{attempt_id}")
def start_interview(
    request: Request,
    attempt_id: str,
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            "/login",
            status_code=303,
        )

    attempt = get_owned_attempt(
        attempt_id,
        user,
    )

    if (
        attempt.get("assessment", {}).get("status")
        != "submitted"
    ):
        return RedirectResponse(
            f"/assessment/{attempt_id}",
            status_code=303,
        )

    ensure_interview(attempt)

    attempt = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    })

    if not attempt:
        raise HTTPException(
            status_code=404,
            detail="Attempt not found.",
        )

    interview = attempt.get("interview") or {}

    if interview.get("status") in (
        "completed",
        "evaluating",
        "evaluation_failed",
    ):
        return render_completed_page(
            request,
            user,
            attempt,
        )

    return interview_page(
        request,
        user,
        attempt,
    )


# ---------------------------------------------------------
# SAVE A RECORDING
# ---------------------------------------------------------

@router.post(
    "/interview/{attempt_id}/recording/{question_index}"
)
async def save_recording(
    request: Request,
    attempt_id: str,
    question_index: int,
    audio: UploadFile = File(...),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            "/login",
            status_code=303,
        )

    attempt = get_owned_attempt(
        attempt_id,
        user,
    )

    interview = ensure_interview(attempt)

    if interview.get("status") != "in_progress":
        raise HTTPException(
            status_code=409,
            detail=(
                "This interview is no longer accepting recordings."
            ),
        )

    questions = interview.get("questions") or []
    current_index = int(interview.get("current_question", 0))

    if (
        question_index != current_index
        or question_index < 0
        or question_index >= len(questions)
    ):
        raise HTTPException(
            status_code=400,
            detail="Unexpected question.",
        )

    content_type = (
        audio.content_type or ""
    ).lower().strip()

    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported audio format. Please use "
                "your browser's recording format."
            ),
        )

    audio_bytes = await audio.read(MAX_AUDIO_BYTES + 1)

    if not audio_bytes:
        raise HTTPException(
            status_code=400,
            detail="The recording is empty.",
        )

    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                "Recording is too large. "
                "Please record a shorter answer."
            ),
        )

    extension_by_type = {
        "audio/webm": ".webm",
        "audio/webm;codecs=opus": ".webm",
        "audio/ogg": ".ogg",
        "audio/mp4": ".mp4",
        "audio/mpeg": ".mp3",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
    }

    extension = extension_by_type.get(
        content_type,
        ".webm",
    )

    folder = (
        INTERVIEW_STORAGE
        / str(user["_id"])
        / str(attempt["_id"])
    )

    folder.mkdir(
        parents=True,
        exist_ok=True,
    )

    filename = f"question_{question_index + 1}{extension}"
    destination = folder / filename

    key = str(question_index)

    existing = (
        interview.get("recordings", {}).get(key)
    )

    if existing:
        return interview_page(
            request,
            user,
            attempt,
            error="A recording is already saved for this question.",
        )

    if interview.get("skipped", {}).get(key):
        return interview_page(
            request,
            user,
            attempt,
            error="This question has already been skipped.",
        )

    relative_path = f'interviews/{user["_id"]}/{attempt["_id"]}/{filename}'
    put_object(relative_path, audio_bytes, content_type)
    next_index = question_index + 1

    update_result = attempts.update_one(
        {
            "_id": attempt["_id"],
            "user_id": user["_id"],
            "interview.status": "in_progress",
            "interview.current_question": question_index,
            f"interview.recordings.{question_index}": {
                "$exists": False
            },
            f"interview.skipped.{question_index}": {
                "$exists": False
            },
        },
        {
            "$set": {
                f"interview.recordings.{question_index}": {
                    "storage_path": relative_path,
                    "content_type": content_type,
                    "size_bytes": len(audio_bytes),
                    "saved_at": now_utc(),
                    "time_limit_seconds": int(
                        questions[question_index].get(
                            "time_limit",
                            120,
                        )
                    ),
                },
                f"interview.question_statuses.{question_index}": {
                    "status": "answered",
                    "label": "Answer recorded",
                },
                "interview.current_question": next_index,
            }
        },
    )

    if update_result.modified_count != 1:
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass

        refreshed = attempts.find_one({
            "_id": attempt["_id"],
            "user_id": user["_id"],
        })

        return interview_page(
            request,
            user,
            refreshed or attempt,
            error="The recording could not be saved. Please try again.",
        )

    refreshed = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    })

    if next_index >= len(questions):
        return process_interview(
            attempt_id,
            user,
            refreshed,
        )

    return interview_page(
        request,
        user,
        refreshed,
    )


# ---------------------------------------------------------
# PRIVATE RECORDING PLAYBACK / DOWNLOAD
# ---------------------------------------------------------

@router.get("/interview/{attempt_id}/recording/{question_index}")
def get_recording(request: Request, attempt_id: str, question_index: int):
    """Serve an owned recording inline for playback or as an attachment."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to access this recording.")
    attempt = get_owned_attempt(attempt_id, user)
    interview = attempt.get("interview") or {}
    if question_index < 0 or question_index >= len(interview.get("questions") or []):
        raise HTTPException(status_code=404, detail="Recording not found.")
    recording = (interview.get("recordings") or {}).get(str(question_index)) or {}
    storage_key = recording.get("storage_path", "")
    if not storage_key:
        raise HTTPException(status_code=404, detail="The saved recording is unavailable.")
    try: audio_bytes = get_object(storage_key)
    except Exception:
        legacy_path = resolve_storage_path(INTERVIEW_STORAGE.resolve(), storage_key)
        if not legacy_path: raise HTTPException(status_code=404, detail="The saved recording is unavailable.")
        audio_bytes = legacy_path.read_bytes()

    content_type = str(recording.get("content_type") or "audio/webm").split(";", 1)[0].strip().lower()
    if content_type not in {"audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav"}:
        content_type = "application/octet-stream"
    extension = Path(storage_key).suffix.lower()
    allowed_extensions = {".webm", ".ogg", ".mp4", ".mp3", ".wav"}
    if extension not in allowed_extensions: extension = ".webm"
    filename = f"careerpath-interview-question-{question_index + 1}{extension}"
    disposition = "attachment" if request.query_params.get("download", "").lower() in {"1", "true", "yes"} else "inline"
    from io import BytesIO
    return StreamingResponse(BytesIO(audio_bytes), media_type=content_type, headers={"Content-Disposition": f'{disposition}; filename="{filename}"', "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/interview/{attempt_id}/transcript/{question_index}")
def get_transcript(request: Request, attempt_id: str, question_index: int):
    """Return only the authenticated owner's saved transcript."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to access this transcript.")
    attempt = get_owned_attempt(attempt_id, user)
    interview = attempt.get("interview") or {}
    if question_index < 0 or question_index >= len(interview.get("questions") or []):
        raise HTTPException(status_code=404, detail="Transcript not found.")
    key = str(question_index)
    transcript = (interview.get("transcripts") or {}).get(key) or {}
    if isinstance(transcript, str):
        text = transcript
    else:
        text = transcript.get("text") or ""
        if not text and transcript.get("storage_path"):
            try: text = get_object(transcript["storage_path"]).decode('utf-8')
            except Exception:
                legacy_path = resolve_storage_path(INTERVIEW_STORAGE.resolve(), transcript["storage_path"])
                try: text = legacy_path.read_text(encoding='utf-8') if legacy_path else ""
                except (OSError, UnicodeError): text = ""
    if not text:
        raise HTTPException(status_code=404, detail="No transcript is available for this answer.")
    return PlainTextResponse(text, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


# ---------------------------------------------------------
# SKIP A QUESTION
# ---------------------------------------------------------

@router.post(
    "/interview/{attempt_id}/skip/{question_index}"
)
def skip_question(
    request: Request,
    attempt_id: str,
    question_index: int,
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            "/login",
            status_code=303,
        )

    attempt = get_owned_attempt(
        attempt_id,
        user,
    )

    interview = ensure_interview(attempt)

    if interview.get("status") != "in_progress":
        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    questions = interview.get("questions") or []
    current_index = int(interview.get("current_question", 0))

    if (
        question_index != current_index
        or question_index < 0
        or question_index >= len(questions)
    ):
        raise HTTPException(
            status_code=400,
            detail="Unexpected question.",
        )

    key = str(question_index)

    if interview.get("recordings", {}).get(key):
        return interview_page(
            request,
            user,
            attempt,
            error="This question already has a saved recording.",
        )

    if interview.get("skipped", {}).get(key):
        return interview_page(
            request,
            user,
            attempt,
            error="This question has already been skipped.",
        )

    next_index = question_index + 1
    skipped_record = {
        "status": "skipped",
        "label": "Skipped — No Response",
        "skipped_at": now_utc(),
        "reason": "Skipped by user",
    }

    result = attempts.update_one(
        {
            "_id": attempt["_id"],
            "user_id": user["_id"],
            "interview.status": "in_progress",
            "interview.current_question": question_index,
            f"interview.recordings.{question_index}": {
                "$exists": False
            },
            f"interview.skipped.{question_index}": {
                "$exists": False
            },
        },
        {
            "$set": {
                f"interview.skipped.{question_index}": skipped_record,
                f"interview.question_statuses.{question_index}": {
                    "status": "skipped",
                    "label": "Skipped — No Response",
                },
                "interview.current_question": next_index,
            }
        },
    )

    if result.modified_count != 1:
        refreshed = attempts.find_one({
            "_id": attempt["_id"],
            "user_id": user["_id"],
        })

        return interview_page(
            request,
            user,
            refreshed or attempt,
            error=(
                "This question could not be skipped. "
                "Please try again."
            ),
        )

    refreshed = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    })

    if next_index >= len(questions):
        return process_interview(
            attempt_id,
            user,
            refreshed,
        )

    return interview_page(
        request,
        user,
        refreshed,
    )


# ---------------------------------------------------------
# FINISH INTERVIEW EARLY OR RETRY EVALUATION
# ---------------------------------------------------------

@router.post(
    "/interview/{attempt_id}/finish"
)
def finish_interview(
    request: Request,
    attempt_id: str,
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(
            "/login",
            status_code=303,
        )

    attempt = get_owned_attempt(
        attempt_id,
        user,
    )

    interview = ensure_interview(attempt)
    status = interview.get("status")

    if status in ("completed", "evaluating"):
        return RedirectResponse(
            f"/interview/{attempt_id}",
            status_code=303,
        )

    if status not in ("in_progress", "evaluation_failed"):
        raise HTTPException(
            status_code=409,
            detail=(
                "The interview cannot be processed "
                "in its current state."
            ),
        )

    questions = interview.get("questions") or []
    current_index = int(interview.get("current_question", 0))

    # Reload saved records so that no completed response is overwritten.
    attempt = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    }) or attempt

    interview = attempt.get("interview") or {}
    recordings = interview.get("recordings") or {}
    skipped = interview.get("skipped") or {}

    if status == "in_progress":
        for index in range(len(questions)):
            key = str(index)

            if (recordings.get(key) or {}).get("storage_path"):
                continue

            if skipped.get(key):
                continue

            # Only mark a question skipped when it has neither a recording
            # nor an existing skip record.
            attempts.update_one(
                {
                    "_id": attempt["_id"],
                    "user_id": user["_id"],
                    "interview.status": "in_progress",
                    f"interview.recordings.{index}": {
                        "$exists": False
                    },
                    f"interview.skipped.{index}": {
                        "$exists": False
                    },
                },
                {
                    "$set": {
                        f"interview.skipped.{index}": {
                            "status": "skipped",
                            "label": "Skipped — No Response",
                            "skipped_at": now_utc(),
                            "reason": "Interview finished early",
                        },
                        f"interview.question_statuses.{index}": {
                            "status": "skipped",
                            "label": "Skipped — No Response",
                        },
                    }
                },
            )

    refreshed = attempts.find_one({
        "_id": attempt["_id"],
        "user_id": user["_id"],
    })

    return process_interview(
        attempt_id,
        user,
        refreshed or attempt,
    )