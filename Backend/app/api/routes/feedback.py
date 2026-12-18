from app.services.feedback_visibility import (
    ai_feedback_allowed_for_attempt,
    approve_feedback, approved_final,
    redact_feedback,
    teacher_grade_for_answer,
    student_feedback_is_available,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from uuid import UUID
import asyncio
import json
import logging
import time
from datetime import datetime, timezone

from app.database import get_db, SessionLocal
from app.models.ai_feedback import AIFeedback
from app.models.student_answer import StudentAnswer
from app.models.feedback_job import FeedbackJob
from app.models.user import User
from app.services.grading_access import grading_module
from app.crud.ai_feedback import (
    get_feedback_by_answer,
    check_and_mark_timeout,
    reset_feedback_for_retry
)
from app.services.ai_feedback import AIFeedbackService
from app.core.auth import (
    require_roles,
    StudentIdentity,
    get_current_student,
    get_current_student_for_module,
    get_current_student_for_module_from_query_token,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/worker/queue-stats")
def get_worker_queue_stats():
    """
    Diagnostics: job counts by status, plus (over the last 24h) average/max
    queue wait and generation time and a breakdown of failures by sanitized
    error_category. Queue wait and generation time are measured separately
    so worker delays, model latency, and parsing/auth/rate-limit failures
    can be told apart before touching MAX_WORKERS.
    """
    from app.services.feedback_worker import get_queue_stats
    return get_queue_stats()


@router.get("/stream/{module_id}")
async def stream_feedback_progress(
    module_id: UUID,
    request: Request,
    attempt: int = Query(1, description="Attempt number", ge=1),
    student_id: str = Depends(get_current_student_for_module_from_query_token),
):
    """
    SSE endpoint for real-time feedback generation progress.
    Pushes events as feedback completes instead of requiring polling.

    Events:
    - progress: {ready, total, percentage} — when a new feedback completes
    - complete: {ready, total} — when all feedback is done
    - heartbeat: {} — keep-alive every 15s

    Max duration: 6 minutes (matches frontend timeout).
    """

    async def event_generator():
        MAX_DURATION = 6 * 60  # 6 minutes
        POLL_DB_INTERVAL = 2.0  # seconds between DB checks (light on DB for 500 students)
        HEARTBEAT_INTERVAL = 15  # seconds between heartbeats
        start_time = time.time()
        last_heartbeat = start_time
        last_state = None

        try:
            while True:
                # Check if client disconnected
                if await request.is_disconnected():
                    break

                # Check max duration
                elapsed = time.time() - start_time
                if elapsed >= MAX_DURATION:
                    yield f"event: timeout\ndata: {json.dumps({'message': 'Stream timeout after 6 minutes'})}\n\n"
                    break

                # Use the same job-aware state as polling. A saved fallback is
                # not ready, and an active retry must not terminate the stream.
                from starlette.concurrency import run_in_threadpool
                from app.api.routes.student import get_feedback_status

                def read_status():
                    with SessionLocal() as db:
                        return get_feedback_status(module_id, student_id, attempt, db)

                status = await run_in_threadpool(read_status)
                event_data = {
                    **status,
                    "ready": status["feedback_ready"],
                    "total": status["total_questions"],
                    "failed": status.get("feedback_failed", 0),
                    "percentage": status.get("progress_percentage", 0),
                    "pending_jobs": status["feedback_pending"],
                }
                state = json.dumps(event_data, sort_keys=True)
                if state != last_state:
                    last_state = state
                    yield f"event: progress\ndata: {json.dumps(event_data)}\n\n"

                if status["all_complete"]:
                    yield f"event: complete\ndata: {json.dumps(event_data)}\n\n"
                    break

                # Heartbeat to keep connection alive
                now = time.time()
                if now - last_heartbeat >= HEARTBEAT_INTERVAL:
                    last_heartbeat = now
                    yield f"event: heartbeat\ndata: {json.dumps({'elapsed': int(elapsed)})}\n\n"

                await asyncio.sleep(POLL_DB_INTERVAL)

        except asyncio.CancelledError:
            logger.info(f"[SSE] Stream cancelled for module {module_id}")
        except Exception as e:
            logger.error(f"[SSE] Error in stream for module {module_id}: {e}")
            yield f"event: error\ndata: {json.dumps({'message': str(e)[:200]})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


@router.get("/{feedback_id}")
def get_ai_feedback_by_id(
    feedback_id: UUID,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Get AI feedback by ID.
    Returns the feedback details including feedback text, score, question_id, and metadata.
    Used by the feedback critiques page to display feedback details.
    """
    feedback = db.query(AIFeedback).filter(AIFeedback.id == feedback_id).first()

    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")

    # Matches the same released-gate used everywhere else feedback reaches a
    # student (get_question_feedback, get_module_feedback) — a feedback_critiques
    # entry can only exist for feedback a student already saw, i.e. already
    # released, so this doesn't block that legitimate use.
    if not feedback.released:
        raise HTTPException(status_code=403, detail="Feedback not yet released")

    # Get the associated answer to include question_id
    answer = db.query(StudentAnswer).filter(StudentAnswer.id == feedback.answer_id).first()

    if not answer:
        raise HTTPException(status_code=404, detail="Associated answer not found")

    if answer.student_id != identity.student_id:
        raise HTTPException(status_code=404, detail="Feedback not found")

    if not student_feedback_is_available(db, answer.module_id, identity.student_id):
        raise HTTPException(status_code=403, detail="Feedback is available after your final submission")

    # Build response with all necessary fields
    data = feedback.feedback_data or {}

    from app.crud.module import get_module_by_id
    module = get_module_by_id(db, str(answer.module_id))

    return redact_feedback({
        "teacher_approved": approved_final(module, answer.attempt, feedback),
        "teacher_grade": teacher_grade_for_answer(db, feedback.answer_id),
        "id": str(feedback.id),
        "answer_id": str(feedback.answer_id),
        "question_id": str(answer.question_id),
        "feedback_text": data.get("explanation", "") or data.get("feedback", ""),
        "is_correct": feedback.is_correct,
        "score": feedback.score,
        "correctness_score": feedback.score,
        "points_earned": feedback.points_earned,
        "points_possible": feedback.points_possible,
        "criterion_scores": feedback.criterion_scores,
        "explanation": data.get("explanation", ""),
        "improvement_hint": data.get("improvement_hint"),
        "concept_explanation": data.get("concept_explanation"),
        "strengths": data.get("strengths"),
        "weaknesses": data.get("weaknesses"),
        "selected_option": data.get("selected_option"),
        "correct_option": data.get("correct_option"),
        "available_options": data.get("available_options"),
        "grading_details": data.get("grading_details"),
        "selected_options": data.get("selected_options"),
        "sub_results": data.get("sub_results"),
        "has_course_materials": data.get("used_rag", False),
        "generated_at": feedback.generated_at.isoformat() if feedback.generated_at else None,

        # Status tracking (NEW)
        "generation_status": feedback.generation_status,
        "generation_progress": feedback.generation_progress,
        "error_message": feedback.error_message,
        "error_type": feedback.error_type,
        "can_retry": feedback.can_retry,
        "retry_count": feedback.retry_count,
        "started_at": feedback.started_at.isoformat() if feedback.started_at else None,
        "completed_at": feedback.completed_at.isoformat() if feedback.completed_at else None,
        "generation_duration": feedback.generation_duration
    }, module)


@router.get("/status/answer/{answer_id}")
def get_feedback_status_by_answer(
    answer_id: UUID,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Poll feedback generation status by answer ID.
    Frontend can call this endpoint every 2-3 seconds to check progress.

    Returns:
        Feedback status with progress percentage and error info if failed
    """
    # Check if feedback exists
    feedback = get_feedback_by_answer(db, answer_id)

    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found - generation may not have started")

    owning_answer = db.query(StudentAnswer).filter(StudentAnswer.id == feedback.answer_id).first()
    if not owning_answer or owning_answer.student_id != identity.student_id:
        raise HTTPException(status_code=404, detail="Feedback not found - generation may not have started")

    # Check for timeout
    check_and_mark_timeout(db, answer_id)

    # Refresh to get latest status
    db.refresh(feedback)

    # Get associated answer for question_id
    answer = db.query(StudentAnswer).filter(StudentAnswer.id == feedback.answer_id).first()

    # Released and in-window, but the teacher's content policy still decides
    # which layers this poll may echo back.
    visible = (
        feedback.generation_status == 'completed'
        and feedback.feedback_data
        and feedback.released
        and student_feedback_is_available(db, owning_answer.module_id, identity.student_id)
    )
    if visible:
        from app.crud.module import get_module_by_id
        module = get_module_by_id(db, str(owning_answer.module_id))
        feedback_payload = redact_feedback({
            "teacher_approved": approved_final(module, owning_answer.attempt, feedback),
            "teacher_grade": teacher_grade_for_answer(db, feedback.answer_id),
            "points_possible": feedback.points_possible,
            "explanation": feedback.feedback_data.get("explanation"),
            "score": feedback.score,
            "is_correct": feedback.is_correct,
        }, module)
    else:
        feedback_payload = None

    return {
        "status": feedback.generation_status,
        "progress": feedback.generation_progress,
        "error_message": feedback.error_message,
        "error_type": feedback.error_type,
        "can_retry": feedback.can_retry,
        "retry_count": feedback.retry_count,
        "max_retries": feedback.max_retries,
        "started_at": feedback.started_at.isoformat() if feedback.started_at else None,
        "completed_at": feedback.completed_at.isoformat() if feedback.completed_at else None,
        "generation_duration": feedback.generation_duration,
        "answer_id": str(feedback.answer_id),
        "question_id": str(answer.question_id) if answer else None,

        # Included only once released — generation can complete
        # (status='completed') while still gated pending teacher review/release
        # ("manual" grading mode), and this poll must not leak the score early.
        "feedback": feedback_payload
    }


@router.post("/retry/answer/{answer_id}")
def retry_feedback_generation(
    answer_id: UUID,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Retry failed feedback generation for a single answer.

    Use this endpoint when:
    - generation_status is 'failed' or 'timeout'
    - can_retry is True
    - User clicks retry button

    Returns:
        New feedback status after retry is queued
    """
    feedback = get_feedback_by_answer(db, answer_id)

    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")

    owning_answer = db.query(StudentAnswer).filter(StudentAnswer.id == feedback.answer_id).first()
    if not owning_answer or owning_answer.student_id != identity.student_id:
        raise HTTPException(status_code=404, detail="Feedback not found")

    # Check if retry is allowed
    if not feedback.can_retry:
        logger.warning(f"❌ Retry blocked for answer {answer_id}: Maximum retries ({feedback.max_retries}) exceeded")
        raise HTTPException(
            status_code=400,
            detail=f"Maximum retries ({feedback.max_retries}) exceeded. Cannot retry."
        )

    # A 'completed' record can still be a fallback (the AI call failed but
    # generate_instant_feedback caught it internally and saved canned text as
    # a successful result) — that's just as retry-worthy as failed/timeout.
    is_stuck_fallback = (
        feedback.generation_status == 'completed'
        and bool(feedback.feedback_data)
        and feedback.feedback_data.get('fallback') is True
    )

    if feedback.generation_status not in ['failed', 'timeout'] and not is_stuck_fallback:
        logger.warning(f"❌ Retry blocked for answer {answer_id}: Invalid status '{feedback.generation_status}'")
        raise HTTPException(
            status_code=400,
            detail=f"Can only retry failed or timeout statuses. Current status: {feedback.generation_status}"
        )

    # Reset for retry
    logger.info(f"🔄 Initiating retry for answer {answer_id} (previous status: {feedback.generation_status})")
    feedback = reset_feedback_for_retry(db, answer_id)

    if not feedback:
        logger.error(f"❌ Failed to reset feedback for answer {answer_id}")
        raise HTTPException(status_code=500, detail="Failed to reset feedback for retry")

    # Get answer and question info
    answer = db.query(StudentAnswer).filter(StudentAnswer.id == answer_id).first()
    if not answer:
        logger.error(f"❌ Answer {answer_id} not found for retry")
        raise HTTPException(status_code=404, detail="Student answer not found")

    # Get module to check if this attempt should have AI feedback
    from app.crud.module import get_module_by_id
    module = get_module_by_id(db, str(answer.module_id))
    if not module:
        logger.error(f"❌ Module not found for answer {answer_id}")
        raise HTTPException(status_code=404, detail="Module not found")

    # Get max attempts from module settings (default to 2)
    max_attempts = 2
    if module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    # IMPORTANT: Only allow retry for attempts that should have AI feedback.
    # The final attempt is for teacher manual grading unless the teacher set
    # final_attempt_mode="learn".
    if not ai_feedback_allowed_for_attempt(module, answer.attempt, max_attempts):
        logger.warning(f"❌ Retry blocked for answer {answer_id}: Attempt {answer.attempt} is the final attempt reserved for teacher grading (max_attempts={max_attempts})")
        raise HTTPException(
            status_code=400,
            detail=f"Cannot retry AI feedback for attempt {answer.attempt}. This is the final attempt reserved for teacher manual grading. AI feedback is only available for attempts 1-{max_attempts - 1}."
        )

    logger.info(f"📊 Retry attempt {feedback.retry_count}/{feedback.max_retries} for answer {answer_id}")

    # Trigger re-generation
    feedback_service = AIFeedbackService()
    try:
        result = feedback_service.generate_instant_feedback(
            db=db,
            student_answer=answer,
            question_id=str(answer.question_id),
            module_id=str(answer.module_id)
        )

        logger.info(f"✅ Retry successfully queued for answer {answer_id}")

        return {
            "success": True,
            "message": f"Retry initiated (attempt {feedback.retry_count}/{feedback.max_retries})",
            "status": result.get("generation_status", "pending"),
            "answer_id": str(answer_id),
            "retry_count": feedback.retry_count,
            "max_retries": feedback.max_retries,
            "poll_url": f"/api/feedback/status/answer/{answer_id}"
        }

    except Exception as e:
        logger.error(f"Failed to retry feedback generation: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retry feedback generation: {str(e)}"
        )


@router.post("/retry/module/{module_id}")
def retry_all_failed_feedback(
    module_id: UUID,
    attempt: int = Query(1, description="Attempt number", ge=1),
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Retry feedback generation for ALL failed questions in a module/attempt.
    This works exactly like the initial submission - it regenerates feedback
    for all failed/timeout questions in parallel.

    Use this endpoint when:
    - One or more questions have failed/timeout feedback
    - User clicks "Regenerate All Feedback" button
    - You want to retry ALL failed questions at once (not one-by-one)

    Args:
        module_id: Module UUID
        student_id: Student ID
        attempt: Attempt number

    Returns:
        Status of the bulk retry operation with answer IDs being retried
    """
    from app.models.student_answer import StudentAnswer

    logger.info(f"Bulk retry requested for module {module_id}, student {student_id}, attempt {attempt}")

    # Get module to validate
    from app.crud.module import get_module_by_id
    module = get_module_by_id(db, str(module_id))
    if not module:
        logger.error(f"❌ Module not found: {module_id}")
        raise HTTPException(status_code=404, detail="Module not found")

    # Get max attempts from module settings (default to 2)
    max_attempts = 2
    if module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    # Validate attempt number
    if not ai_feedback_allowed_for_attempt(module, attempt, max_attempts):
        logger.warning(f"❌ Bulk retry blocked: Attempt {attempt} is final attempt (max={max_attempts})")
        raise HTTPException(
            status_code=400,
            detail=f"Cannot retry AI feedback for attempt {attempt}. This is the final attempt reserved for teacher manual grading."
        )

    # Get all answers for this module/student/attempt
    answers = db.query(StudentAnswer).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.attempt == attempt
    ).all()

    logger.info(f"Found {len(answers) if answers else 0} total answers for this attempt")
    if not answers:
        logger.warning(f"⚠️ No answers found for student {student_id}, module {module_id}, attempt {attempt}")
        raise HTTPException(status_code=404, detail="No answers found for this attempt")

    # Filter answers that have failed/timeout feedback or no feedback at all
    # IMPORTANT: Also handle old feedback records from before status tracking was added
    # This is a TEMPORARY feature to fix previously failed feedback
    failed_answer_ids = []

    # Batch-fetch ALL feedback in one query (not N+1)
    answer_ids = [answer.id for answer in answers]
    all_feedback = db.query(AIFeedback).filter(
        AIFeedback.answer_id.in_(answer_ids)
    ).all()
    feedback_by_answer = {fb.answer_id: fb for fb in all_feedback}

    logger.info(f"Checking {len(answers)} answers for failed/incomplete feedback...")
    for idx, answer in enumerate(answers, 1):
        feedback = feedback_by_answer.get(answer.id)
        logger.debug(f"[{idx}/{len(answers)}] Answer {answer.id}: feedback_exists={feedback is not None}, status={feedback.generation_status if feedback else 'N/A'}")

        # Include if:
        # 1. No feedback exists at all (initial generation crashed before creating record)
        # 2. Feedback exists but generation_status is NULL (old record from before status tracking)
        # 3. Feedback exists but feedback_data is NULL or empty (generation never completed)
        # 4. Feedback exists with status='completed' BUT data is missing (data inconsistency)
        # 5. Feedback exists and is in failed/timeout status with can_retry=True

        if not feedback:
            logger.info(f"📝 Including answer {answer.id} - no feedback exists, creating pending record")
            # Create pending feedback record so background task can work properly
            from app.crud.ai_feedback import create_pending_feedback
            from app.services.ai_feedback import GENERATION_TIMEOUT_SECONDS
            create_pending_feedback(db=db, answer_id=answer.id, timeout_seconds=GENERATION_TIMEOUT_SECONDS)
            failed_answer_ids.append(str(answer.id))

        elif feedback.generation_status is None:
            # Old feedback record without status tracking - treat as failed
            logger.info(f"Including answer {answer.id} - old record without generation_status (NULL)")
            # Reset retry count and mark for retry
            feedback.generation_status = 'failed'
            feedback.can_retry = True
            feedback.retry_count = 0
            feedback.max_retries = 3
            failed_answer_ids.append(str(answer.id))

        elif feedback.generation_status not in ['pending', 'generating']:
            # Check if feedback data is actually usable (not NULL, not empty, has content)
            is_data_missing = False

            if feedback.feedback_data is None:
                # Case 1: feedback_data is NULL
                is_data_missing = True
                logger.info(f"🔧 Including answer {answer.id} - feedback_data is NULL")
            elif not feedback.feedback_data:
                # Case 2: feedback_data is empty dict {}
                is_data_missing = True
                logger.info(f"🔧 Including answer {answer.id} - feedback_data is empty dict")
            elif not feedback.feedback_data.get("explanation") and not feedback.feedback_data.get("feedback"):
                # Case 3: feedback_data exists but missing essential fields
                is_data_missing = True
                logger.info(f"🔧 Including answer {answer.id} - feedback_data missing explanation/feedback fields")
            elif feedback.score is None and feedback.is_correct is None:
                # Case 4: Status says 'completed' but score/correctness never set (data inconsistency)
                is_data_missing = True
                logger.info(f"🔧 Including answer {answer.id} - score and is_correct are NULL (data inconsistency)")
            elif feedback.feedback_data.get("fallback") is True:
                # Case 5: 'completed' but it's canned fallback text — the OpenAI call
                # failed and was caught internally, so it never got marked failed/timeout.
                is_data_missing = True
                logger.info(f"🔧 Including answer {answer.id} - feedback_data is a stuck fallback (not real AI feedback)")

            if is_data_missing:
                # Mark as failed and retry
                feedback.generation_status = 'failed'
                feedback.can_retry = True
                if feedback.retry_count is None:
                    feedback.retry_count = 0
                if feedback.max_retries is None:
                    feedback.max_retries = 3
                failed_answer_ids.append(str(answer.id))

        if feedback and feedback.generation_status in ['failed', 'timeout']:
            if feedback.can_retry:
                logger.info(f"🔄 Including answer {answer.id} - status: {feedback.generation_status}, can_retry: {feedback.can_retry}")
                # Reset for retry
                reset_feedback_for_retry(db, answer.id)
                # Only add if not already added
                if str(answer.id) not in failed_answer_ids:
                    failed_answer_ids.append(str(answer.id))
            else:
                logger.warning(f"⚠️ Skipping answer {answer.id} - max retries exceeded (retry_count: {feedback.retry_count}/{feedback.max_retries})")

        if feedback and str(answer.id) not in failed_answer_ids:
            logger.debug(f"⏭️  Skipping answer {answer.id} - status: {feedback.generation_status}, has_data: {feedback.feedback_data is not None}")

    if not failed_answer_ids:
        logger.warning(f"⚠️ ============ NO FAILED FEEDBACK FOUND ============")
        logger.warning(f"⚠️ Checked {len(answers)} answers, found 0 needing retry")
        logger.warning(f"⚠️ This might mean all feedback is complete OR the detection logic missed something")
        return {
            "success": True,
            "message": "No failed feedback found to retry. All feedback is already completed or pending.",
            "answers_retried": 0,
            "answer_ids": []
        }

    # Single commit for all status resets
    db.commit()

    logger.info(f"Retrying {len(failed_answer_ids)} failed questions via job queue")

    # Batch-enqueue retry jobs (single commit instead of N commits)
    from app.services.feedback_worker import create_feedback_jobs_batch
    create_feedback_jobs_batch(
        db=db,
        answer_ids=failed_answer_ids,
        student_id=student_id,
        module_id=str(module_id),
        attempt=attempt,
        priority=1,
    )

    return {
        "success": True,
        "message": f"Enqueued {len(failed_answer_ids)} feedback retries. The worker will process them shortly.",
        "answers_retried": len(failed_answer_ids),
        "answer_ids": failed_answer_ids,
        "total_answers": len(answers),
        "retry_count": len(failed_answer_ids),
        "poll_url": f"/api/student/modules/{module_id}/feedback-status?student_id={student_id}&attempt={attempt}"
    }


# ── "Manual" grading mode: view and release feedback ───────────────────────────

@router.get("/teacher/module/{module_id}/unreleased")
def get_unreleased_feedback(
    module_id: UUID,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Teacher endpoint: list all AI feedback not yet released to students.
    Used when ai_grading_mode is 'manual'.
    """
    grading_module(db, module_id, current_user)
    rows = (
        db.query(AIFeedback, StudentAnswer)
        .join(StudentAnswer, AIFeedback.answer_id == StudentAnswer.id)
        .filter(
            StudentAnswer.module_id == module_id,
            AIFeedback.released == False,
            AIFeedback.requires_teacher_review == True,
            AIFeedback.generation_status == "completed",
        )
        .order_by(AIFeedback.generated_at.desc())
        .all()
    )

    result = []
    for feedback, answer in rows:
        data = feedback.feedback_data or {}
        result.append({
            "feedback_id": str(feedback.id),
            "answer_id": str(feedback.answer_id),
            "student_id": answer.student_id,
            "question_id": str(answer.question_id),
            "attempt": answer.attempt,
            "score": feedback.score,
            "is_correct": feedback.is_correct,
            "points_earned": feedback.points_earned,
            "points_possible": feedback.points_possible,
            "explanation": data.get("explanation", ""),
            "generated_at": feedback.generated_at.isoformat() if feedback.generated_at else None,
        })

    return {"unreleased_count": len(result), "feedback": result}


@router.get("/teacher/module/{module_id}/student-preview")
def preview_student_feedback(
    module_id: UUID,
    student_id: str,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db),
):
    """Use the student's exact release, answer-key and visibility rules."""
    from app.api.routes.student import student_feedback_rows

    grading_module(db, module_id, current_user)
    return student_feedback_rows(module_id, student_id, db)


@router.get("/teacher/module/{module_id}/released")
def get_module_feedback_for_teacher(
    module_id: UUID,
    student_id: str = Query(None, description="Optional: filter to a single student"),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Teacher endpoint: released grades and feedback for a module, keyed by answer_id.
    Unlike /api/student/modules/{module_id}/feedback, this isn't scoped to a
    single student's session token — it's for teacher-side views (roster,
    grading, student detail) that need to look up any student's feedback
    using the teacher's own login, not a student join-session token.
    Pass student_id to scope to one student; omit it for the whole roster.
    """
    from app.models.teacher_grade import TeacherGrade

    module = grading_module(db, module_id, current_user)
    query = db.query(AIFeedback, StudentAnswer).join(
        StudentAnswer, AIFeedback.answer_id == StudentAnswer.id
    ).filter(
        StudentAnswer.module_id == module_id,
        StudentAnswer.is_mastery == False,
        AIFeedback.released == True
    )
    if student_id:
        query = query.filter(StudentAnswer.student_id == student_id)
    feedback_rows = query.order_by(AIFeedback.generated_at.desc()).all()

    grades_query = db.query(TeacherGrade).filter(TeacherGrade.module_id == module_id)
    if student_id:
        grades_query = grades_query.filter(TeacherGrade.student_id == student_id)
    teacher_grades_by_answer = {tg.answer_id: tg for tg in grades_query.all()}

    result = []
    for feedback, answer in feedback_rows:
        teacher_grade = teacher_grades_by_answer.get(feedback.answer_id)
        data = feedback.feedback_data or {}
        result.append({
            "id": str(feedback.id),
            "answer_id": str(feedback.answer_id),
            "student_id": answer.student_id,
            "question_id": str(answer.question_id),
            "attempt": answer.attempt,
            "is_correct": feedback.is_correct,
            "score": feedback.score,
            "correctness_score": feedback.score,
            "explanation": data.get("explanation", ""),
            "improvement_hint": data.get("improvement_hint"),
            "concept_explanation": data.get("concept_explanation"),
            "strengths": data.get("strengths"),
            "weaknesses": data.get("weaknesses"),
            "criterion_scores": feedback.criterion_scores,
            "points_earned": feedback.points_earned,
            "points_possible": feedback.points_possible,
            "generated_at": feedback.generated_at.isoformat() if feedback.generated_at else None,
            "generation_status": feedback.generation_status,
            "released": feedback.released,
            "teacher_approved": approved_final(module, answer.attempt, feedback),
            "fallback": bool(data.get("fallback")),
            "teacher_grade": {
                "points_awarded": teacher_grade.points_awarded,
                "feedback_text": teacher_grade.feedback_text,
                "graded_at": teacher_grade.graded_at.isoformat() if teacher_grade.graded_at else None
            } if teacher_grade else None,
            "is_teacher_graded": teacher_grade is not None,
        })

    # A manual grade can exist without any released AI evaluation.
    missing = teacher_grades_by_answer.keys() - {fb.answer_id for fb, _ in feedback_rows}
    if missing:
        from app.models.question import Question

        rows = db.query(StudentAnswer, Question.points).join(
            Question, StudentAnswer.question_id == Question.id
        ).outerjoin(AIFeedback, AIFeedback.answer_id == StudentAnswer.id).filter(
            AIFeedback.id.is_(None),
            StudentAnswer.id.in_(missing),
            StudentAnswer.module_id == module_id,
            StudentAnswer.is_mastery.is_(False),
        )
        if student_id:
            rows = rows.filter(StudentAnswer.student_id == student_id)
        for answer, possible in rows:
            grade = teacher_grades_by_answer[answer.id]
            result.append({
                "answer_id": str(answer.id),
                "student_id": answer.student_id,
                "question_id": str(answer.question_id),
                "attempt": answer.attempt,
                "points_possible": possible,
                "released": True,
                "is_teacher_graded": True,
                "teacher_grade": {
                    "points_awarded": grade.points_awarded,
                    "feedback_text": grade.feedback_text,
                    "graded_at": grade.graded_at.isoformat() if grade.graded_at else None,
                },
            })

    return result


@router.post("/teacher/release/{feedback_id}")
def release_feedback_to_student(
    feedback_id: UUID,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Teacher endpoint: release a single AI feedback item to the student.
    """
    feedback = db.query(AIFeedback).filter(AIFeedback.id == feedback_id).first()
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")

    answer = db.get(StudentAnswer, feedback.answer_id)
    if not answer:
        raise HTTPException(status_code=404, detail="Answer not found")
    grading_module(db, answer.module_id, current_user)
    if (not feedback.requires_teacher_review or feedback.generation_status != "completed"
            or (feedback.feedback_data or {}).get("fallback")):
        raise HTTPException(status_code=400, detail="No draft ready for review")
    approve_feedback(feedback)
    db.commit()

    return {"success": True, "feedback_id": str(feedback_id), "released": True}


@router.post("/teacher/release/module/{module_id}")
def release_all_feedback_for_module(
    module_id: UUID,
    student_id: str = Query(None, description="Optionally release for one student only"),
    attempt: int = Query(None, description="Optionally release for one attempt only"),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Teacher endpoint: bulk-release all unreleased AI feedback for a module.
    Optionally scoped to a specific student and/or attempt.
    """
    grading_module(db, module_id, current_user)
    query = (
        db.query(AIFeedback)
        .join(StudentAnswer, AIFeedback.answer_id == StudentAnswer.id)
        .filter(
            StudentAnswer.module_id == module_id,
            AIFeedback.released == False,
            AIFeedback.requires_teacher_review == True,
            AIFeedback.generation_status == "completed",
        )
    )
    if student_id:
        query = query.filter(StudentAnswer.student_id == student_id)
    if attempt is not None:
        query = query.filter(StudentAnswer.attempt == attempt)

    rows = [fb for fb in query.all() if not (fb.feedback_data or {}).get("fallback")]
    for feedback in rows:
        approve_feedback(feedback)

    db.commit()

    return {
        "success": True,
        "released_count": len(rows),
        "module_id": str(module_id),
    }
