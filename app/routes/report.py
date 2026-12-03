import os
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.database import db
from app.utils.timezone import format_ist

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

attempts = db["attempts"]
users = db["users"]


def get_current_user(request: Request):
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None


def get_owned_attempt(attempt_id: str, user):
    try:
        oid = ObjectId(attempt_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Attempt not found.")

    attempt = attempts.find_one({
        "_id": oid,
        "user_id": user["_id"],
    })

    if not attempt:
        raise HTTPException(status_code=404, detail="Attempt not found.")

    return attempt


def as_percentage(value, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if maximum <= 0:
        return None

    return round(max(0, min(100, number / maximum * 100)), 1)


def build_final_report(assessment, interview):
    assessment_score = None
    interview_score = None
    overall_score = None

    if (
        assessment.get("status") == "submitted"
        and assessment.get("score") is not None
    ):
        assessment_questions = assessment.get("questions") or []
        assessment_maximum = len(assessment_questions) or 10

        assessment_score = as_percentage(
            assessment.get("score"),
            assessment_maximum,
        )

    # Only show an interview score when there is evidence of a recorded
    # response. Never invent a score for skipped or unrecorded answers.
    recorded_count = interview.get("recorded_count")

    if recorded_count is None:
        transcripts = interview.get("transcripts") or {}
        recordings = interview.get("recordings") or {}

        recorded_count = sum(
            1
            for value in transcripts.values()
            if isinstance(value, str) and value.strip()
        )

        # Support older interview data that has recordings but no transcript.
        if recorded_count == 0:
            recorded_count = sum(
                1
                for value in recordings.values()
                if isinstance(value, dict)
                and value.get("storage_path")
            )

    if (
        interview.get("status") == "completed"
        and interview.get("score") is not None
        and recorded_count > 0
    ):
        interview_score = as_percentage(
            interview.get("score"),
            100,
        )

    report_ready = (
        assessment_score is not None
        and interview_score is not None
    )

    if report_ready:
        overall_score = round(
            assessment_score * 0.40 + interview_score * 0.60,
            1,
        )

    return {
        "assessment_percentage": assessment_score,
        "interview_percentage": interview_score,
        "overall_score": overall_score,
        "report_ready": report_ready,
    }


def build_assessment_review(assessment):
    questions = assessment.get("questions") or []
    answers = assessment.get("answers") or {}

    review = []
    correct_count = 0
    incorrect_count = 0
    unanswered_count = 0

    for index, question in enumerate(questions):
        options = question.get("options") or []
        correct_index = question.get("answer_index")
        selected_index = answers.get(str(index))

        try:
            if selected_index is not None:
                selected_index = int(selected_index)
        except (TypeError, ValueError):
            selected_index = None

        valid_selected = (
            isinstance(selected_index, int)
            and not isinstance(selected_index, bool)
            and 0 <= selected_index < len(options)
        )

        valid_correct = (
            isinstance(correct_index, int)
            and not isinstance(correct_index, bool)
            and 0 <= correct_index < len(options)
        )

        if not valid_selected:
            selected_index = None
            unanswered_count += 1
            result = "unanswered"
        elif valid_correct and selected_index == correct_index:
            correct_count += 1
            result = "correct"
        else:
            incorrect_count += 1
            result = "incorrect"

        explanation = (
            question.get("explanation")
            or question.get("answer_explanation")
            or question.get("rationale")
        )

        review.append({
            "number": index + 1,
            "question": question.get(
                "question",
                "Question unavailable",
            ),
            "options": options,
            "selected_index": selected_index,
            "correct_index": correct_index if valid_correct else None,
            "selected_answer": (
                options[selected_index]
                if selected_index is not None
                else None
            ),
            "correct_answer": (
                options[correct_index]
                if valid_correct
                else None
            ),
            "result": result,
            "explanation": explanation,
        })

    total = len(questions)

    return {
        "assessment_review": review,
        "assessment_total": total,
        "assessment_correct_count": correct_count,
        "assessment_incorrect_count": incorrect_count,
        "assessment_unanswered_count": unanswered_count,
    }


def build_interview_review(interview):
    questions = interview.get("questions") or []
    recordings = interview.get("recordings") or {}
    transcripts = interview.get("transcripts") or {}
    skipped = interview.get("skipped") or {}
    question_statuses = interview.get("question_statuses") or {}
    feedback_list = interview.get("question_feedback") or []

    feedback_by_index = {}

    for item in feedback_list:
        if not isinstance(item, dict):
            continue

        index = item.get("question_index")

        if index is None:
            index = item.get("index")

        if index is not None:
            try:
                feedback_by_index[str(int(index))] = item
            except (TypeError, ValueError):
                pass

    review = []
    answered_count = 0
    skipped_count = 0
    unrecorded_count = 0

    for index, question in enumerate(questions):
        key = str(index)

        transcript_record = transcripts.get(key)
        recording = recordings.get(key)
        question_status = question_statuses.get(key)
        feedback = feedback_by_index.get(key, {})

        if isinstance(transcript_record, dict):
            transcript_text = transcript_record.get("text") or ""
            transcript_path = transcript_record.get("storage_path")
        else:
            transcript_text = transcript_record if isinstance(transcript_record, str) else ""
            transcript_path = None

        if not transcript_text and isinstance(recording, dict):
            transcript_text = recording.get("transcript") or ""

        has_transcript = bool(transcript_text.strip())

        has_recording = (
            isinstance(recording, dict)
            and bool(recording.get("storage_path"))
        )

        is_skipped = (
            key in skipped
            or question_status == "skipped"
        )

        if has_transcript or has_recording:
            answered_count += 1
            response_status = (
                "answered"
                if has_transcript
                else "recorded_no_transcript"
            )
        elif is_skipped:
            skipped_count += 1
            response_status = "skipped"
        else:
            unrecorded_count += 1
            response_status = "unrecorded"

        # Prefer feedback fields saved by the evaluator. Do not create
        # scores or feedback that are not present in the stored data.
        feedback_text = (
            feedback.get("feedback")
            or feedback.get("rationale")
            or feedback.get("evaluation")
        )

        suggested_answer = (
            feedback.get("suggested_answer")
            or feedback.get("model_answer")
            or feedback.get("ideal_answer")
        )

        review.append({
            "number": index + 1,
            "question": (
                question.get("question", "Interview question")
                if isinstance(question, dict)
                else str(question)
            ),
            "category": (
                question.get("category", "general")
                if isinstance(question, dict)
                else "general"
            ),
             "transcript": transcript_text if has_transcript else None,
            "audio_url": (
                f"/interview/{interview.get('_attempt_id', '')}/recording/{index}"
                if has_recording else None
            ),
            "transcript_url": (
                f"/interview/{interview.get('_attempt_id', '')}/transcript/{index}"
                if transcript_path else None
            ),
            "response_status": response_status,
            "feedback": feedback_text,
            "score": feedback.get("score"),
            "strengths": feedback.get("strengths") or [],
            "improvements": (
                feedback.get("improvements")
                or feedback.get("weaknesses")
                or []
            ),
            "suggested_answer": suggested_answer,
        })

    return {
        "interview_review": review,
        "interview_answered_count": answered_count,
        "interview_skipped_count": skipped_count,
        "interview_unrecorded_count": unrecorded_count,
    }


@router.get("/report/{attempt_id}")
def final_report(request: Request, attempt_id: str):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/login", status_code=303)

    attempt = get_owned_attempt(attempt_id, user)

    assessment = attempt.get("assessment") or {}
    interview = attempt.get("interview") or {}
    interview["_attempt_id"] = str(attempt["_id"])
    analysis = attempt.get("analysis") or {}

    scores = build_final_report(assessment, interview)
    assessment_details = build_assessment_review(assessment)
    interview_details = build_interview_review(interview)

    evaluation_visible = (
        interview.get("status") == "completed"
        and interview.get("score") is not None
        and scores["interview_percentage"] is not None
    )

    if evaluation_visible:
        interview_strengths = interview.get("strengths") or []
        interview_weaknesses = interview.get("weaknesses") or []
        interview_recommendations = interview.get("recommendations") or []
    else:
        interview_strengths = []
        interview_weaknesses = []
        interview_recommendations = []

    created_at = attempt.get("created_at")

    created_display = (
        format_ist(created_at)
        if created_at
        else "Not available"
    )

    context = {
        "request": request,
        "user": user,
        "attempt": attempt,
        "attempt_id": str(attempt["_id"]),
        "created_display": created_display,
        "analysis": analysis,
        "assessment": assessment,
        "interview": interview,
        "resume_match_score": analysis.get("match_score"),
        "interview_strengths": interview_strengths,
        "interview_weaknesses": interview_weaknesses,
        "interview_recommendations": interview_recommendations,
        "evaluation_visible": evaluation_visible,
        **scores,
        **assessment_details,
        **interview_details,
    }

    return templates.TemplateResponse(
        request=request,
        name="report.html",
        context=context,
    )