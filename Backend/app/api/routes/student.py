from app.core.latency import event
from app.services.feedback_visibility import (
    ai_feedback_allowed_for_attempt,
    approved_final,
    content_policy,
    get_max_attempts,
    requires_teacher_review,
    redact_feedback,
    teacher_grade_for_answer,
    redact_feedback_list,
    student_feedback_is_available,
)
from app.services.answer_key_visibility import answer_key_entries, immediate_answer_keys
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from uuid import UUID
from typing import List, Optional
import logging
import uuid as uuid_lib

from app.core.auth import get_current_active_user

from app.schemas.student_answer import StudentAnswerCreate, StudentAnswerOut, StudentAnswerUpdate
from app.schemas.module import ModuleOut
from app.schemas.document import DocumentOut
from app.schemas.question import QuestionStudentOut, sanitize_question_for_student
from app.schemas.ai_feedback import AIFeedbackResponse
from app.crud.student_answer import (
    create_student_answer,
    get_student_answer,
    get_student_answer_by_id,
    get_student_answers_by_document,
    update_student_answer,
    delete_student_answer,
    get_student_progress,
    has_completed_attempt
)
from app.crud.module import get_module_by_access_code, get_module_by_id
from app.models.module import Module
from app.crud.document import get_documents_by_module, get_documents_by_module_for_students
from app.database import get_db
from app.services.feedback_worker import create_feedback_job, create_feedback_jobs_batch
from app.core.auth import StudentIdentity, get_current_student, get_current_student_for_module, get_current_student_id

router = APIRouter()
logger = logging.getLogger(__name__)


# 🔍 Join module with access code
@router.post("/join-module")
def join_module_with_code(
    access_code: str = Query(..., description="Module access code"),
    student_id: str = Query(None, description="Student Banner ID"),
    module_id: str = Query(None, description="Module ID (optional)"),
    db: Session = Depends(get_db)
):
    """
    Allow students to join a module using access code.
    Creates an enrollment record if student_id is provided, and issues a
    signed, module-scoped session token — every other student route derives
    identity from this token rather than trusting a client-supplied
    student_id (the access code is shared by the whole class, not a secret
    per student, so anyone who knew a classmate's banner ID could otherwise
    read or submit as them).
    """
    from app.models.student_enrollment import StudentEnrollment
    from app.core.auth import create_student_token
    from datetime import datetime, timezone

    # Try exact match first
    module = get_module_by_access_code(db, access_code.strip())
    if not module:
        # Try uppercase match
        module = get_module_by_access_code(db, access_code.strip().upper())
        if not module:
            # Try case-insensitive search
            module = db.query(Module).filter(Module.access_code.ilike(access_code.strip())).first()
            if not module:
                logger.debug(f"No module found with access code: '{access_code}'")
                raise HTTPException(status_code=404, detail="Invalid access code")

    logger.debug(f"Found module: '{module.name}'")

    if not module.is_active:
        raise HTTPException(status_code=400, detail="Module is not active")

    if not student_id:
        raise HTTPException(status_code=400, detail="student_id is required to join")

    # Create enrollment record if not already enrolled
    existing_enrollment = db.query(StudentEnrollment).filter(
        StudentEnrollment.student_id == student_id,
        StudentEnrollment.module_id == module.id
    ).first()

    if not existing_enrollment:
        enrollment = StudentEnrollment(
            student_id=student_id,
            module_id=module.id,
            access_code_used=access_code.strip().upper(),
            enrolled_at=datetime.now(timezone.utc)
        )
        db.add(enrollment)
        db.commit()
        db.refresh(enrollment)
        logger.debug(f"Created enrollment for student {student_id}")
    else:
        logger.debug(f"Student {student_id} already enrolled")

    token = create_student_token(student_id, module.id)

    return {
        "token": token,
        "module": ModuleOut.model_validate(module),
    }

# 📄 Get all documents in a module (for assignments)
@router.get("/modules/{module_id}/documents", response_model=List[DocumentOut])
def get_module_documents(
    module_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Get all non-testbank documents in a module (supporting materials only)
    """
    module = get_module_by_id(db, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
    
    # Get documents but exclude test banks for student safety
    documents = get_documents_by_module_for_students(db, module_id)
    return documents

# ❓ Get all questions for a module (the assignment)
@router.get("/modules/{module_id}/questions", response_model=List[QuestionStudentOut])
def get_module_questions(
    module_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Get all ACTIVE questions for a module (this is the assignment).
    Student-safe view only: no correct_answer/correct_option_id, and
    extended_config has its answer-revealing fields stripped (see
    sanitize_question_for_student) — hiding answers in the UI doesn't help
    if the API response still contains them.

    No "include all" escape hatch here on purpose — nothing in the frontend
    calls this with anything but the active-only view, and a bare query flag
    bypassing the status filter had no auth check on it at all. A teacher
    view that needs inactive/draft questions belongs on a teacher-authenticated
    endpoint, not a flag on the student route.
    """
    from app.crud.question import get_questions_by_status
    from app.models.question import QuestionStatus

    module = get_module_by_id(db, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    questions = get_questions_by_status(db, module_id, QuestionStatus.ACTIVE)
    return [sanitize_question_for_student(q) for q in questions]

# ❓ Get all questions for a document (assignment)
@router.get("/documents/{document_id}/questions", response_model=List[QuestionStudentOut])
def get_assignment_questions(
    document_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Get all ACTIVE questions for a specific document/assignment.
    Student-safe view only — see sanitize_question_for_student.
    """
    from app.crud.document import get_document_by_id
    from app.models.question import Question, QuestionStatus

    document = get_document_by_id(db, str(document_id))
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    questions = db.query(Question).filter(
        Question.document_id == document_id,
        Question.status == QuestionStatus.ACTIVE
    ).order_by(Question.question_order.nulls_last(), Question.id).all()

    return [sanitize_question_for_student(q) for q in questions]

# ✅ Submit answer for a question with instant AI feedback
@router.post("/submit-answer")
def submit_student_answer(
    answer_data: StudentAnswerCreate,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Submit student answer for a question. AI feedback is enqueued and delivered async.

    The answer save and its FeedbackJob (when one is needed) commit together
    in a single transaction: either both land, or neither does. Without
    that, a crash/error between the two commits would leave an answer
    durably saved with no job ever created for it, and nothing would ever
    grade it without a manual bulk-retry.
    """
    from app.crud.question import get_question_by_id

    # answer_data.student_id/module_id still exist in the request body for
    # backward compatibility, but must never be trusted on their own — verify
    # they match the signed session before doing anything with them.
    if answer_data.student_id != identity.student_id or str(answer_data.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session does not match this submission")

    # Check if answer already exists for this attempt
    existing_answer = get_student_answer(
        db, answer_data.student_id, answer_data.question_id, answer_data.attempt
    )

    if existing_answer:
        # Update existing answer — deferred commit, see final db.commit() below
        update_data = StudentAnswerUpdate(answer=answer_data.answer)
        created_answer = update_student_answer(db, existing_answer.id, update_data, commit=False)
    else:
        # Create new answer — deferred commit, see final db.commit() below
        created_answer = create_student_answer(db, answer_data, commit=False)

    # Get module settings to determine max attempts
    question = get_question_by_id(db, str(answer_data.question_id))
    if not question:
        # No job will be created — commit the answer save now.
        db.commit()
        db.refresh(created_answer)
        return {
            "success": True,
            "answer": created_answer,
            "feedback": None,
            "message": "Answer submitted but question not found"
        }

    # SECURITY: Check if question is active before accepting answer
    from app.models.question import QuestionStatus
    if question.status != QuestionStatus.ACTIVE:
        raise HTTPException(
            status_code=403,
            detail="This question is not yet available. Please contact your teacher."
        )

    module_id = str(question.module_id)
    module = get_module_by_id(db, module_id)

    # Get max attempts from module settings (default to 2)
    max_attempts = 2
    if module and module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    # Every attempt before the last gets AI feedback. Whether the last one does
    # is the teacher's call (final_attempt_mode): "submit_only" reserves it for
    # teacher grading, "learn" grades it like any other attempt.
    should_generate_feedback = ai_feedback_allowed_for_attempt(
        module, answer_data.attempt, max_attempts
    )

    if should_generate_feedback:
        # Build progressive feedback context from previous attempts (fast DB read only)
        previous_feedback_context = None
        if answer_data.attempt > 1:
            from app.models.student_answer import StudentAnswer
            from app.crud.ai_feedback import get_feedback_by_answer

            prev_answers = db.query(StudentAnswer).filter(
                StudentAnswer.student_id == answer_data.student_id,
                StudentAnswer.question_id == answer_data.question_id,
                StudentAnswer.attempt < answer_data.attempt
            ).order_by(StudentAnswer.attempt).all()

            if prev_answers:
                previous_feedback_context = []
                for prev in prev_answers:
                    fb = get_feedback_by_answer(db, prev.id)
                    if fb and fb.generation_status == 'completed' and fb.feedback_data:
                        previous_feedback_context.append({
                            "attempt": prev.attempt,
                            "ai_feedback": fb.feedback_data.get("explanation", ""),
                            "score": fb.score,
                            "student_answer": str(prev.answer)
                        })
                if not previous_feedback_context:
                    previous_feedback_context = None

        # Enqueue AI grading — returns in <10 ms instead of blocking 2-8 s per request.
        # The feedback_worker (10 threads) picks this up and writes back to AIFeedback.
        # Frontend already polls /feedback-status to show results as they arrive.
        # commit=False: lands in the SAME transaction as the answer save above —
        # either both persist or neither does.
        create_feedback_job(
            db=db,
            answer_id=created_answer.id,
            student_id=str(answer_data.student_id),
            module_id=module_id,
            attempt=answer_data.attempt,
            priority=2,  # higher priority than batch jobs
            previous_feedback_context=previous_feedback_context,
            # Under final_attempt_mode="learn" this path does run on the last
            # attempt, and the worker needs the flag to apply require_teacher_approval.
            is_final_attempt=answer_data.attempt >= max_attempts,
            commit=False,
        )
        db.commit()
        db.refresh(created_answer)
        logger.info(f"[submit-answer] Queued feedback job for answer {created_answer.id}")
        return {
            "success": True,
            "answer": {
                "id": str(created_answer.id),
                "student_id": created_answer.student_id,
                "question_id": str(created_answer.question_id),
                "document_id": str(created_answer.document_id),
                "answer": created_answer.answer,
                "attempt": created_answer.attempt,
                "submitted_at": created_answer.submitted_at.isoformat()
            },
            "feedback": None,
            "feedback_status": "pending",
            "attempt_number": answer_data.attempt,
            "can_retry": answer_data.attempt < max_attempts,
            "max_attempts": max_attempts,
            "message": "Answer submitted. AI feedback is being generated."
        }

    else:
        # No job will be created on this branch — commit the answer save now.
        db.commit()
        db.refresh(created_answer)
        # For final attempt, return result without feedback
        return {
            "success": True,
            "answer": created_answer,
            "attempt_number": answer_data.attempt,
            "max_attempts": max_attempts,
            "final_submission": True,
            "message": "Final answer submitted successfully"
        }

# 📊 Get student's answers for a document
@router.get("/documents/{document_id}/my-answers", response_model=List[StudentAnswerOut])
def get_my_answers(
    document_id: UUID,
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Get student's submitted answers for a document
    """
    from app.crud.document import get_document_by_id
    document = get_document_by_id(db, str(document_id))
    if not document or str(document.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session not valid for this document")
    answers = get_student_answers_by_document(db, identity.student_id, document_id, attempt)
    return answers

# 📈 Get student's progress for a document
@router.get("/documents/{document_id}/progress")
def get_assignment_progress(
    document_id: UUID,
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Get student's progress for an assignment
    """
    from app.crud.document import get_document_by_id
    document = get_document_by_id(db, str(document_id))
    if not document or str(document.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session not valid for this document")
    progress = get_student_progress(db, identity.student_id, document_id, attempt)
    return progress

# ✏️ Update student answer
@router.put("/answers/{answer_id}", response_model=StudentAnswerOut)
def update_my_answer(
    answer_id: UUID,
    answer_data: StudentAnswerUpdate,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Update student's answer (only if not completed)
    """
    existing = get_student_answer_by_id(db, answer_id)
    if not existing or existing.student_id != identity.student_id:
        raise HTTPException(status_code=404, detail="Answer not found")

    updated_answer = update_student_answer(db, answer_id, answer_data)
    if not updated_answer:
        raise HTTPException(status_code=404, detail="Answer not found")

    return updated_answer

# 🗑️ Delete student answer
@router.delete("/answers/{answer_id}")
def delete_my_answer(
    answer_id: UUID,
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Delete student's answer (only if not completed)
    """
    existing = get_student_answer_by_id(db, answer_id)
    if not existing or existing.student_id != identity.student_id:
        raise HTTPException(status_code=404, detail="Answer not found")

    deleted_answer = delete_student_answer(db, answer_id)
    if not deleted_answer:
        raise HTTPException(status_code=404, detail="Answer not found")

    return {"detail": "Answer deleted successfully"}

# 🎯 Get specific student answer
@router.get("/questions/{question_id}/my-answer")
def get_my_answer_for_question(
    question_id: UUID,
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Get student's answer for a specific question
    """
    from app.crud.question import get_question_by_id
    question = get_question_by_id(db, str(question_id))
    if not question or str(question.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session not valid for this question")
    answer = get_student_answer(db, identity.student_id, question_id, attempt)
    if not answer:
        return None
    return answer

# 📊 Get student's answers for a module (optimized batch loading)
@router.get("/modules/{module_id}/my-answers", response_model=List[StudentAnswerOut])
def get_my_module_answers(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    db: Session = Depends(get_db)
):
    """
    Get all student's answers for a module in one request (performance optimized)
    """
    from app.models.student_answer import StudentAnswer
    from app.models.question import Question

    # Get all answers for this student in this module (exclude mastery practice answers)
    try:
        # Try new schema first (with module_id)
        answers = db.query(StudentAnswer).filter(
            StudentAnswer.student_id == student_id,
            StudentAnswer.module_id == module_id,
            StudentAnswer.attempt == attempt,
            StudentAnswer.is_mastery == False
        ).all()
    except Exception:
        # Fallback to old schema (via document_id)
        from app.models.document import Document
        answers = db.query(StudentAnswer).join(Question).join(Document).filter(
            StudentAnswer.student_id == student_id,
            Document.module_id == module_id,
            StudentAnswer.attempt == attempt
        ).all()

    return answers

# 📈 Get student's progress for a module
@router.get("/modules/{module_id}/progress")
def get_module_progress(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    db: Session = Depends(get_db)
):
    """
    Get student's progress for all questions in a module
    """
    from app.crud.student_answer import get_student_progress_by_module

    progress = get_student_progress_by_module(db, student_id, module_id, attempt)
    return progress

# 🧠 Get all AI feedback for a student in a module
@router.get("/modules/{module_id}/feedback")
def get_module_feedback(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Get all AI feedback for a student in a module (student-friendly view).
    Uses JOINs to fetch feedback + answers + teacher grades in minimal queries.
    """
    return student_feedback_rows(module_id, student_id, db)


def student_feedback_rows(module_id: UUID, student_id: str, db: Session):
    from app.models.ai_feedback import AIFeedback
    from app.models.student_answer import StudentAnswer
    from app.models.teacher_grade import TeacherGrade
    from app.models.question import Question
    from app.models.module import Module
    from sqlalchemy.orm import aliased

    module = db.query(Module).filter(Module.id == module_id).first()

    if not student_feedback_is_available(db, module_id, student_id, module):
        return []

    # Which layers of the payload reach this student is decided once, at the
    # bottom of this function, by redact_feedback_list.

    # Single JOIN query: feedback + answer in one shot
    # Exclude mastery practice answers (is_mastery=True) — those are ephemeral and
    # should never appear in the test feedback tab.
    # Only return feedback marked as released (released=False means pending
    # teacher review under "manual" grading mode).
    feedback_rows = db.query(AIFeedback, StudentAnswer).join(
        StudentAnswer, AIFeedback.answer_id == StudentAnswer.id
    ).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.is_mastery == False,
        AIFeedback.released == True
    ).order_by(AIFeedback.generated_at.desc()).all()

    # Collect all answer_ids to batch-fetch teacher grades
    all_answer_ids = [answer.id for _, answer in feedback_rows]

    # Batch-fetch all teacher grades in one query
    teacher_grades_list = db.query(TeacherGrade).filter(
        TeacherGrade.student_id == student_id,
        TeacherGrade.module_id == module_id
    ).all()
    teacher_grades_by_answer = {tg.answer_id: tg for tg in teacher_grades_list}

    # The authored key reaches the student whenever the teacher reveals correct
    # answers, alongside AI feedback too — not only in the answer-key-only arm.
    # Text questions have no other way to show it. redact_feedback_list strips
    # it again when the setting is off.
    questions_by_id = {}
    if content_policy(module)["correct_answer"]:
        question_ids = {answer.question_id for _, answer in feedback_rows}
        questions_by_id = {q.id: q for q in db.query(Question).filter(Question.id.in_(question_ids)).all()}

    processed_answer_ids = set()
    student_feedback = []

    for feedback, answer in feedback_rows:
        processed_answer_ids.add(feedback.answer_id)
        teacher_grade = teacher_grades_by_answer.get(feedback.answer_id)
        data = feedback.feedback_data or {}

        student_feedback.append({
            "teacher_approved": approved_final(module, answer.attempt, feedback),
            "id": str(feedback.id),
            "answer_id": str(feedback.answer_id),
            "question_id": str(answer.question_id),
            "attempt": answer.attempt,
            "student_answer": answer.answer,
            "is_correct": feedback.is_correct,
            "score": feedback.score,
            "correctness_score": feedback.score,
            "explanation": data.get("explanation", ""),
            "improvement_hint": data.get("improvement_hint"),
            "concept_explanation": data.get("concept_explanation"),
            "strengths": data.get("strengths"),
            "weaknesses": data.get("weaknesses"),
            "generated_at": feedback.generated_at.isoformat() if feedback.generated_at else None,
            "points_earned": feedback.points_earned,
            "points_possible": feedback.points_possible,
            "criterion_scores": feedback.criterion_scores,
            "has_course_materials": data.get("used_rag", False),
            "selected_option": data.get("selected_option"),
            "correct_option": data.get("correct_option"),
            "available_options": data.get("available_options"),
            "grading_details": data.get("grading_details"),
            "selected_options": data.get("selected_options"),
            "correct_options": data.get("correct_options"),
            "sub_results": data.get("sub_results"),
            "answer_key": answer_key_entries(questions_by_id[answer.question_id])
                if answer.question_id in questions_by_id else None,
            "teacher_grade": {
                "points_awarded": teacher_grade.points_awarded,
                "feedback_text": teacher_grade.feedback_text,
                "graded_at": teacher_grade.graded_at.isoformat() if teacher_grade.graded_at else None
            } if teacher_grade else None,
            "is_teacher_graded": teacher_grade is not None,
            "generation_status": feedback.generation_status,
            "generation_progress": feedback.generation_progress,
            "error_message": feedback.error_message,
            # A 'completed' record can still be canned fallback text (the OpenAI
            # call failed but was caught internally and saved as if it succeeded)
            # — surface that so the frontend can offer regeneration for it too.
            "fallback": data.get("fallback", False),
            "can_retry": feedback.can_retry if (feedback.generation_status in ['failed', 'timeout'] or data.get("fallback") is True) else False,
            "released": feedback.released,
            "requires_teacher_review": feedback.requires_teacher_review,
        })

    # Manually-entered teacher grades with no AI feedback row — single query with JOIN
    teacher_only_query = db.query(TeacherGrade, StudentAnswer, Question).join(
        StudentAnswer, TeacherGrade.answer_id == StudentAnswer.id
    ).join(
        Question, StudentAnswer.question_id == Question.id
    ).outerjoin(
        AIFeedback, AIFeedback.answer_id == StudentAnswer.id
    ).filter(
        TeacherGrade.student_id == student_id,
        TeacherGrade.module_id == module_id,
        StudentAnswer.is_mastery == False,
        # A saved teacher edit must not bypass a still-held AI result.
        (AIFeedback.id.is_(None)) | (AIFeedback.released == True),
    )
    if processed_answer_ids:
        teacher_only_query = teacher_only_query.filter(
            ~TeacherGrade.answer_id.in_(processed_answer_ids)
        )
    teacher_only_rows = teacher_only_query.all()

    for teacher_grade, answer, question in teacher_only_rows:
        student_feedback.append({
            "id": None,
            "answer_id": str(answer.id),
            "question_id": str(answer.question_id),
            "attempt": answer.attempt,
            "student_answer": answer.answer,
            "is_correct": None,
            "score": None,
            "correctness_score": None,
            "explanation": "",
            "improvement_hint": None,
            "concept_explanation": None,
            "strengths": None,
            "weaknesses": None,
            "generated_at": None,
            "points_earned": None,
            "points_possible": question.points,
            "criterion_scores": None,
            "has_course_materials": False,
            "selected_option": None,
            "correct_option": None,
            "available_options": None,
            "grading_details": None,
            "selected_options": None,
            "correct_options": None,
            "sub_results": None,
            "teacher_grade": {
                "points_awarded": teacher_grade.points_awarded,
                "feedback_text": teacher_grade.feedback_text,
                "graded_at": teacher_grade.graded_at.isoformat() if teacher_grade.graded_at else None
            },
            "is_teacher_graded": True
        })

    # Authored keys are available as soon as a learning attempt is submitted.
    # They do not depend on a queued/running/failed AI record. Keep any released
    # score/teacher grade, but never make the key wait for those optional layers.
    by_answer = {item["answer_id"]: item for item in student_feedback}
    for key in immediate_answer_keys(db, module, student_id):
        existing = by_answer.get(key["answer_id"], {})
        if existing.get("generation_status") == "completed" and not existing.get("fallback"):
            for field in ("score", "correctness_score", "is_correct", "points_earned", "teacher_grade", "is_teacher_graded"):
                if field in existing:
                    key[field] = existing[field]
        by_answer[key["answer_id"]] = key
    return redact_feedback_list(list(by_answer.values()), module)

# 🧠 Get AI feedback for a specific question
@router.get("/questions/{question_id}/feedback")
def get_question_feedback(
    question_id: UUID,
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Get AI feedback for a specific student's answer to a question
    """
    from app.crud.ai_feedback import get_feedback_by_answer
    from app.crud.question import get_question_by_id

    question = get_question_by_id(db, str(question_id))
    if not question or str(question.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session not valid for this question")

    # First get the student answer
    answer = get_student_answer(db, identity.student_id, question_id, attempt)
    if not answer:
        raise HTTPException(status_code=404, detail="Answer not found")

    # Then get feedback for that answer — only if released to this student
    feedback = get_feedback_by_answer(db, answer.id)
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")

    if not student_feedback_is_available(db, answer.module_id, identity.student_id):
        raise HTTPException(status_code=403, detail="Feedback is available after your final submission")

    if not feedback.released:
        raise HTTPException(status_code=403, detail="Feedback not yet released by teacher")

    # Same content policy as the module-level feedback list — this endpoint
    # must not become a side door around the teacher's visibility settings.
    data = feedback.feedback_data or {}
    module = get_module_by_id(db, str(answer.module_id))
    return redact_feedback({
        "teacher_approved": approved_final(module, answer.attempt, feedback),
        "teacher_grade": teacher_grade_for_answer(db, feedback.answer_id),
        "id": str(feedback.id),
        "answer_id": str(feedback.answer_id),
        "question_id": str(answer.question_id),
        "attempt": answer.attempt,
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
        "correct_options": data.get("correct_options"),
        "sub_results": data.get("sub_results"),
        "has_course_materials": data.get("used_rag", False),
        "generation_status": feedback.generation_status,
        "generated_at": feedback.generated_at.isoformat() if feedback.generated_at else None,
    }, module)

# 📝 Save answer (for auto-save, without feedback generation)
@router.post("/save-answer")
def save_student_answer(
    answer_data: StudentAnswerCreate,
    speculative: bool = Query(
        False,
        description="If true, also queue a low-priority background grading job "
                     "for this answer (used by the idle-debounce autosave)."
    ),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Save student answer as draft (auto-save functionality).
    By default this does NOT generate feedback - it only saves the answer.

    VALIDATION: If answer is empty or whitespace-only, existing answer is deleted
    instead of saving empty data to the database.

    speculative=true: additionally enqueues a priority=3 background FeedbackJob
    so the answer is graded before the student submits. submit-test later
    compares the answer's content hash to decide whether to reuse that result.
    """
    # answer_data.student_id/module_id still exist in the request body for
    # backward compatibility, but must never be trusted on their own.
    if answer_data.student_id != identity.student_id or str(answer_data.module_id) != str(identity.module_id):
        raise HTTPException(status_code=403, detail="Session does not match this submission")

    # SECURITY: Verify question is active before allowing save
    from app.crud.question import get_question_by_id
    from app.models.question import QuestionStatus
    from app.crud.student_answer import delete_student_answer

    question = get_question_by_id(db, str(answer_data.question_id))
    if not question:
        raise HTTPException(status_code=404, detail="Question not found")

    if question.status != QuestionStatus.ACTIVE:
        raise HTTPException(
            status_code=403,
            detail="This question is not yet available. Please contact your teacher."
        )

    # VALIDATION: Check if answer content is empty or whitespace-only
    answer_content = None
    is_empty = False

    if isinstance(answer_data.answer, dict):
        # Check for different answer formats based on question type
        if "blanks" in answer_data.answer:
            # Fill-in-the-Blank: Check if any blanks have non-empty values
            blanks = answer_data.answer.get("blanks", {})
            is_empty = not blanks or not any(str(v).strip() for v in blanks.values())
        elif "selected_options" in answer_data.answer:
            # MCQ Multiple: Check if array is non-empty
            selected_options = answer_data.answer.get("selected_options", [])
            is_empty = not selected_options or len(selected_options) == 0
        elif "sub_answers" in answer_data.answer:
            # Multi-Part: Check if any sub-answers have non-empty values
            sub_answers = answer_data.answer.get("sub_answers", {})
            is_empty = not sub_answers or len(sub_answers) == 0
        else:
            # Traditional answer formats (MCQ, Short, Long)
            answer_content = (
                answer_data.answer.get("text_response") or
                answer_data.answer.get("selected_option_id") or
                answer_data.answer.get("selected_option") or
                ""
            )
            is_empty = not answer_content or not str(answer_content).strip()
    elif isinstance(answer_data.answer, str):
        answer_content = answer_data.answer
        is_empty = not answer_content or not str(answer_content).strip()
    else:
        is_empty = True

    # Check if answer already exists for this attempt
    existing_answer = get_student_answer(
        db, answer_data.student_id, answer_data.question_id, answer_data.attempt
    )

    if is_empty:
        # If answer is empty/whitespace, delete existing record (if any)
        if existing_answer:
            delete_student_answer(db, existing_answer.id)
            logger.info(f"🗑️ Deleted empty answer for question {answer_data.question_id}, attempt {answer_data.attempt}")
            return {
                "success": True,
                "answer": None,
                "message": "Empty answer removed"
            }
        else:
            # No existing answer and new answer is empty - nothing to do
            logger.info(f"⏭️ Skipped saving empty answer for question {answer_data.question_id}")
            return {
                "success": True,
                "answer": None,
                "message": "Empty answer not saved"
            }

    # Answer has content - proceed with normal save logic
    if existing_answer:
        # Update existing answer
        update_data = StudentAnswerUpdate(answer=answer_data.answer)
        saved_answer = update_student_answer(db, existing_answer.id, update_data)
    else:
        # Create new answer
        saved_answer = create_student_answer(db, answer_data)

    if speculative and saved_answer:
        _maybe_queue_speculative_job(db, saved_answer.id, answer_data)

    return {
        "success": True,
        "answer": saved_answer,
        "message": "Answer saved as draft"
    }


def _maybe_queue_speculative_job(db: Session, answer_id, answer_data: StudentAnswerCreate):
    """
    Fire a low-priority (priority=3) background grading job for the answer
    that was just autosaved, unless this exact content is already graded
    or already in flight. Never raises — a speculative-grading hiccup must
    never break the autosave request itself.
    """
    from app.utils.answer_hash import compute_answer_hash
    from app.models.ai_feedback import AIFeedback
    from app.models.feedback_job import FeedbackJob

    try:
        module = get_module_by_id(db, answer_data.module_id)
        if not module:
            return

        # Final attempt under final_attempt_mode="submit_only" gets no AI
        # feedback, so grading it ahead of time would be a wasted OpenAI call.
        if not ai_feedback_allowed_for_attempt(module, answer_data.attempt):
            return

        content_hash = compute_answer_hash(answer_data.answer)

        # Already graded this exact content? Nothing to do.
        existing_fb = db.query(AIFeedback).filter(
            AIFeedback.answer_id == answer_id,
            AIFeedback.content_hash == content_hash,
            AIFeedback.generation_status == "completed",
        ).first()
        if existing_fb and not (existing_fb.feedback_data or {}).get("fallback", False):
            return

        # Already queued/processing for this exact content? Don't duplicate.
        in_flight = db.query(FeedbackJob).filter(
            FeedbackJob.answer_id == answer_id,
            FeedbackJob.content_hash == content_hash,
            FeedbackJob.status.in_(["queued", "processing"]),
        ).first()
        if in_flight:
            return

        # A job for this answer is still queued (hasn't started processing yet)
        # but for older content — the student edited again before the worker
        # picked it up. Update it in place instead of inserting a second row,
        # which would otherwise cost two OpenAI calls for the same answer.
        stale_queued = db.query(FeedbackJob).filter(
            FeedbackJob.answer_id == answer_id,
            FeedbackJob.status == "queued",
        ).first()
        if stale_queued:
            stale_queued.content_hash = content_hash
            db.commit()
            logger.info(f"[speculative] Updated queued job {stale_queued.id} for answer {answer_id} with latest content hash")
            return

        create_feedback_job(
            db=db,
            answer_id=answer_id,
            student_id=answer_data.student_id,
            module_id=str(answer_data.module_id),
            attempt=answer_data.attempt,
            priority=3,
            is_final_attempt=answer_data.attempt >= get_max_attempts(module),
            content_hash=content_hash,
        )
        logger.info(f"[speculative] Queued background grading for answer {answer_id}")
    except Exception as e:
        logger.warning(f"[speculative] Failed to queue background job for answer {answer_id}: {e}")

# 🎯 Submit entire test with feedback generation
@router.post("/modules/{module_id}/submit-test")
async def submit_test(
    module_id: UUID,
    request: Request,
    student_id: str = Depends(get_current_student_for_module),
    attempt: int = Query(1, description="Attempt number", ge=1),
    db: Session = Depends(get_db)
):
    """
    Mark a test as submitted for a specific attempt.
    Creates a TestSubmission record and inserts FeedbackJob rows into the
    persistent job queue.  The background worker picks them up automatically.
    Accepts optional body: { previous_feedback_context: [...] } for progressive feedback.
    """
    # Parse optional request body for previous feedback context
    previous_feedback_context = None
    try:
        body = await request.json()
        if body and isinstance(body, dict):
            previous_feedback_context = body.get("previous_feedback_context")
            if previous_feedback_context:
                logger.info(f"Received previous_feedback_context with {len(previous_feedback_context)} attempt(s)")
    except Exception:
        pass

    from app.crud.test_submission import (
        create_submission,
        has_submitted_attempt,
        get_current_attempt_number
    )
    from app.models.student_answer import StudentAnswer

    # Check if already submitted
    if has_submitted_attempt(db, student_id, module_id, attempt):
        raise HTTPException(
            status_code=400,
            detail=f"Test already submitted for attempt {attempt}"
        )

    # Get module settings
    module = get_module_by_id(db, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    # Get max attempts from module settings
    max_attempts = 2
    if module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    # Check if attempt number is valid
    if attempt > max_attempts:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {max_attempts} attempts allowed"
        )

    # Get all answers for this attempt (exclude mastery practice answers)
    answers = db.query(StudentAnswer).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.attempt == attempt,
        StudentAnswer.is_mastery == False
    ).with_for_update().all()

    if not answers:
        raise HTTPException(
            status_code=400,
            detail="No answers found to submit"
        )

    # Create submission record — deferred commit; see the single final
    # db.commit() below that lands this together with the reused/bumped
    # feedback updates and any new FeedbackJob rows. A crash partway through
    # must never leave a "submitted" test with some answers that will never
    # get a job and so can never get graded.
    submission = create_submission(
        db=db,
        student_id=student_id,
        module_id=module_id,
        attempt=attempt,
        questions_count=len(answers),
        commit=False,
    )

    logger.info(f"Test submitted - {len(answers)} questions")

    is_final = attempt >= max_attempts
    answer_ids = [str(answer.id) for answer in answers]
    ai_grading_mode = getattr(module, "ai_grading_mode", "auto") or "auto"

    # Reuse speculative results: for each answer, compare its current content
    # hash against any already-completed AIFeedback. A match means the student
    # never touched this answer since it was (possibly speculatively) graded,
    # so we skip re-grading it entirely instead of paying for another AI call.
    from app.utils.answer_hash import compute_answer_hash
    from app.models.ai_feedback import AIFeedback
    from app.models.feedback_job import FeedbackJob
    from app.services.feedback_worker import calculate_test_score

    current_hashes = {answer.id: compute_answer_hash(answer.answer) for answer in answers}

    if not ai_feedback_allowed_for_attempt(module, attempt, max_attempts):
        # Final attempt under final_attempt_mode="submit_only": reserved for
        # teacher grading, so no AI call at all. Drop any background jobs the
        # autosave queued for these answers before the worker picks them up.
        db.query(FeedbackJob).filter(
            FeedbackJob.answer_id.in_(current_hashes.keys()),
            FeedbackJob.status == "queued",
        ).delete(synchronize_session=False)
        db.commit()
        logger.info(f"submit-test: {len(answers)} answers — final attempt is submit-only, no AI jobs")
        return {
            "success": True,
            "submission_id": str(submission.id),
            "attempt": attempt,
            "questions_submitted": len(answers),
            "answer_ids": answer_ids,
            "can_retry": not is_final,
            "max_attempts": max_attempts,
            "feedback_status": "teacher_grading",
            "feedback_available": student_feedback_is_available(db, module_id, student_id, module),
            "message": "Test submitted! Your teacher will grade this attempt."
        }

    existing_feedback = {
        fb.answer_id: fb
        for fb in db.query(AIFeedback).filter(AIFeedback.answer_id.in_(current_hashes.keys())).all()
    }
    in_flight_jobs = {
        job.answer_id: job
        for job in db.query(FeedbackJob).filter(
            FeedbackJob.answer_id.in_(current_hashes.keys()),
            FeedbackJob.status.in_(["queued", "processing"]),
        ).all()
    }

    needs_review_gate = requires_teacher_review(module, attempt)

    answers_needing_new_job = []
    reused_count = 0
    bumped_count = 0

    for answer in answers:
        current_hash = current_hashes[answer.id]
        fb = existing_feedback.get(answer.id)
        is_fallback = bool(fb and (fb.feedback_data or {}).get("fallback", False))

        if fb and fb.generation_status == "completed" and not is_fallback and fb.content_hash == current_hash:
            # Unchanged since it was graded (possibly in the background) — reuse instantly.
            reused_count += 1
            fb.released = not needs_review_gate
            fb.requires_teacher_review = needs_review_gate
            continue

        in_flight = in_flight_jobs.get(answer.id)
        if in_flight is not None and in_flight.content_hash == current_hash:
            # Same content is already being graded in the background — jump the
            # queue instead of duplicating the work with a second job.
            in_flight.priority = 1
            in_flight.is_final_attempt = is_final
            bumped_count += 1
            continue

        if in_flight is not None and in_flight.status == "queued":
            # Content changed since this job was queued (hasn't started yet) —
            # update it in place instead of leaving it stale and inserting a
            # duplicate job that would grade the same current content twice.
            in_flight.content_hash = current_hash
            in_flight.priority = 1
            in_flight.is_final_attempt = is_final
            if previous_feedback_context:
                in_flight.previous_feedback_json = previous_feedback_context
            bumped_count += 1
            continue

        answers_needing_new_job.append(answer)

    logger.info(
        f"submit-test: {len(answers)} answers — {reused_count} reused, "
        f"{bumped_count} bumped to urgent, {len(answers_needing_new_job)} new jobs "
        f"(final_attempt={is_final}, mode={ai_grading_mode})"
    )

    if answers_needing_new_job:
        create_feedback_jobs_batch(
            db=db,
            answer_ids=[answer.id for answer in answers_needing_new_job],
            student_id=student_id,
            module_id=str(module_id),
            attempt=attempt,
            priority=1,
            previous_feedback_context=previous_feedback_context,
            is_final_attempt=is_final,
            content_hashes=current_hashes,
            commit=False,
        )

    # Single commit: the submission record, the reused/bumped feedback
    # updates, and any new FeedbackJob rows all land together or not at all.
    db.commit()

    event('feedback.submission', submission_id=str(submission.id),
          module_id=str(module_id), attempt=attempt, answer_ids=answer_ids,
          reused_count=reused_count, in_flight_count=bumped_count,
          new_job_count=len(answers_needing_new_job))

    if not answers_needing_new_job:
        # Nothing left in flight for this attempt (fully reused) — the worker
        # will never complete a job to trigger scoring, so do it here.
        # calculate_test_score opens its own session, so it must run after
        # the commit above or it won't see what we just wrote.
        calculate_test_score(student_id, str(module_id), attempt)

    if needs_review_gate:
        return {
            "success": True,
            "submission_id": str(submission.id),
            "attempt": attempt,
            "questions_submitted": len(answers),
            "answer_ids": answer_ids,
            "can_retry": not is_final,
            "max_attempts": max_attempts,
            "feedback_status": "pending_review",
            "feedback_available": student_feedback_is_available(db, module_id, student_id, module),
            "message": "Test submitted! Your teacher will review and release your feedback."
        }

    return {
        "success": True,
        "submission_id": str(submission.id),
        "attempt": attempt,
        "questions_submitted": len(answers),
        "answer_ids": answer_ids,
        "can_retry": not is_final,
        "max_attempts": max_attempts,
        "feedback_status": "generating",
        "feedback_available": student_feedback_is_available(db, module_id, student_id, module),
        "message": "Test submitted! Feedback is being generated in the background."
    }

# 📊 Get submission status for a student in a module
@router.get("/modules/{module_id}/submission-status")
def get_submission_status(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Get submission status for a student in a module.
    Returns which attempts have been submitted and current attempt number.
    """
    from app.crud.test_submission import (
        get_all_submissions,
        get_current_attempt_number,
        get_submission_count
    )

    # Get module settings for max attempts
    module = get_module_by_id(db, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    max_attempts = 2
    if module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    # Get all submissions
    submissions = get_all_submissions(db, student_id, module_id)
    current_attempt = get_current_attempt_number(db, student_id, module_id)
    submission_count = get_submission_count(db, student_id, module_id)

    return {
        "student_id": student_id,
        "module_id": str(module_id),
        "submissions": [
            {
                "attempt": sub.attempt,
                "submitted_at": sub.submitted_at.isoformat(),
                "questions_count": sub.questions_count
            }
            for sub in submissions
        ],
        "current_attempt": current_attempt if current_attempt <= max_attempts else max_attempts,
        "submission_count": submission_count,
        "can_submit_again": submission_count < max_attempts,
        "max_attempts": max_attempts,
        "all_attempts_done": submission_count >= max_attempts
    }


# 🔄 Check feedback generation status (for real-time updates)
@router.get("/modules/{module_id}/feedback-status")
def get_feedback_status(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    attempt: int = Query(1, description="Attempt number", ge=1),
    db: Session = Depends(get_db)
):
    """
    Check the status of feedback generation for a student's test submission.
    Uses JOINs to batch-fetch answers + feedback + jobs in 3 queries (not N+1).
    """
    from app.models.student_answer import StudentAnswer
    from app.models.ai_feedback import AIFeedback
    from app.models.feedback_job import FeedbackJob

    # Get all answers for this attempt (exclude mastery practice answers)
    answers = db.query(StudentAnswer).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.attempt == attempt,
        StudentAnswer.is_mastery == False
    ).all()

    if not answers:
        return {
            "attempt": attempt,
            "feedback_failed": 0,
            "feedback_retrying": 0,
            "progress_percentage": 0,
            "total_questions": 0,
            "feedback_ready": 0,
            "feedback_pending": 0,
            "questions": [],
            "all_complete": True
        }

    answer_ids = [answer.id for answer in answers]

    # Batch-fetch ALL feedback for these answers in one query
    all_feedback = db.query(AIFeedback).filter(
        AIFeedback.answer_id.in_(answer_ids)
    ).all()
    feedback_by_answer = {fb.answer_id: fb for fb in all_feedback}

    module = db.query(Module).filter(Module.id == module_id).first()
    manual_final = not ai_feedback_allowed_for_attempt(module, attempt)
    graded = set()
    if manual_final:
        from app.models.teacher_grade import TeacherGrade
        graded = {row.answer_id for row in db.query(TeacherGrade.answer_id).filter(
            TeacherGrade.answer_id.in_(answer_ids)
        )}

    immediate = {item["answer_id"] for item in immediate_answer_keys(db, module, student_id, attempt)}

    # Batch-fetch ALL jobs in one query
    jobs = db.query(FeedbackJob).filter(
        FeedbackJob.student_id == student_id,
        FeedbackJob.module_id == module_id,
        FeedbackJob.attempt == attempt,
    ).all()
    from app.services.feedback_job_state import current_jobs_by_answer, ACTIVE_JOB_STATUSES
    jobs_by_answer = current_jobs_by_answer(jobs)

    feedback_status = []
    ready_count = failed_count = retrying_count = queued_count = 0
    for answer in answers:
        if manual_final or str(answer.id) in immediate:
            # Manual finals never enqueue AI recovery jobs.
            ready = not manual_final or answer.id in graded
            ready_count += int(ready)
            feedback_status.append({
                "question_id": str(answer.question_id), "answer_id": str(answer.id),
                "has_feedback": ready, "is_completed": ready, "is_fallback": False,
                "generation_status": "completed" if ready else "teacher_grading",
                "answer_key_only": not manual_final,
                "job_status": None, "feedback_id": None,
                "is_retrying": False, "is_failed": False, "retry_count": 0,
                "max_retries": None, "error_category": None,
            })
            continue
        feedback = feedback_by_answer.get(answer.id)
        job = jobs_by_answer.get(answer.id)
        is_fallback = bool(feedback and (feedback.feedback_data or {}).get('fallback'))
        is_completed = bool(feedback and feedback.generation_status == 'completed'
                            and (feedback.feedback_data or {}).get('explanation') and not is_fallback)
        has_active_job = bool(job and job.status in ACTIVE_JOB_STATUSES)
        # Older workers marked exhausted fallback jobs done. Do not restart
        # their retry budget every time the student polls.
        terminal_failure = bool(job and job.status in ('failed', 'done')
                                and not has_active_job and not is_completed)

        # Recovery for legacy failed feedback without a current queue job.
        # Never let a historical failure hide an active retry.
        if (not is_completed and not has_active_job and not terminal_failure
                and feedback and (is_fallback or feedback.generation_status in ('failed', 'timeout', 'completed'))):
            job = create_feedback_job(
                db=db, answer_id=answer.id, student_id=student_id,
                module_id=str(module_id), attempt=attempt, priority=1,
                is_final_attempt=attempt >= get_max_attempts(module),
            )
            has_active_job = bool(job and job.status in ACTIVE_JOB_STATUSES)
            queued_count += int(has_active_job)

        is_ready = is_completed and not has_active_job
        is_retrying = has_active_job and bool(
            job.retry_count or is_fallback
            or (feedback and feedback.generation_status in ('failed', 'timeout'))
            or any(j.answer_id == answer.id and j.status == 'failed' for j in jobs)
        )
        ready_count += int(is_ready)
        failed_count += int(terminal_failure)
        retrying_count += int(is_retrying)
        feedback_status.append({
            "question_id": str(answer.question_id),
            "answer_id": str(answer.id),
            "has_feedback": feedback is not None,
            "is_completed": is_ready,
            "is_fallback": is_fallback,
            "generation_status": feedback.generation_status if feedback else None,
            "job_status": job.status if job else None,
            "feedback_id": str(feedback.id) if feedback else None,
            "is_retrying": is_retrying,
            "is_failed": terminal_failure,
            "retry_count": job.retry_count if job else 0,
            "max_retries": job.max_retries if job else None,
            "error_category": job.error_category if terminal_failure else None,
        })

    total = len(answers)
    finished = ready_count + failed_count
    return {
        "attempt": attempt,
        "total_questions": total,
        "feedback_ready": ready_count,
        "feedback_failed": failed_count,
        "feedback_retrying": retrying_count,
        "feedback_pending": total - finished,
        "progress_percentage": int((ready_count / total) * 100) if total else 0,
        "all_complete": finished == total,
        "waiting_for_teacher": manual_final and ready_count < total,
        "auto_retried": queued_count,
        "questions": feedback_status,
    }


# 🧹 Cleanup stale feedback (called by frontend after timeout)
@router.post("/modules/{module_id}/cleanup-feedback")
def cleanup_stale_module_feedback(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Cleanup stale feedback that has been stuck in pending/generating status.
    Called by frontend when polling times out.

    Returns:
        Number of feedback rows marked as failed
    """
    from app.crud.ai_feedback import cleanup_stale_feedback, create_pending_feedback
    from app.models.student_answer import StudentAnswer
    from app.models.ai_feedback import AIFeedback

    logger.info(f"🧹 Cleanup requested for module {module_id}, student {student_id}")

    # First, check if feedback rows even exist (exclude mastery answers)
    answers = db.query(StudentAnswer).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.is_mastery == False
    ).all()

    logger.info(f"📊 Found {len(answers)} answers for student")

    # Batch-fetch ALL feedback in one query (not N+1)
    answer_ids = [answer.id for answer in answers]
    all_feedback = db.query(AIFeedback).filter(
        AIFeedback.answer_id.in_(answer_ids)
    ).all()
    feedback_by_answer = {fb.answer_id: fb for fb in all_feedback}

    from app.models.feedback_job import FeedbackJob
    from app.services.feedback_job_state import ACTIVE_JOB_STATUSES
    active_answers = {row[0] for row in db.query(FeedbackJob.answer_id).filter(
        FeedbackJob.answer_id.in_(answer_ids),
        FeedbackJob.status.in_(ACTIVE_JOB_STATUSES),
    ).all()}

    # Check which answers have feedback
    missing_feedback = []
    for answer in answers:
        feedback = feedback_by_answer.get(answer.id)
        if not feedback and answer.id not in active_answers:
            missing_feedback.append(answer.id)
            logger.warning(f"⚠️ Answer {answer.id} has no feedback row - creating failed placeholder")
            # Create a failed feedback row
            try:
                new_feedback = AIFeedback(
                    answer_id=answer.id,
                    generation_status='timeout',
                    generation_progress=0,
                    error_message="Feedback generation failed - no record found (background task may have crashed before starting)",
                    error_type='timeout',
                    feedback_data=None,
                    is_correct=None,
                    score=None,
                    can_retry=True,
                    retry_count=0
                )
                db.add(new_feedback)
            except Exception as e:
                logger.error(f"Failed to create placeholder feedback: {e}")

    if missing_feedback:
        try:
            db.commit()
            logger.info(f"✅ Created {len(missing_feedback)} placeholder feedback rows")
        except Exception as e:
            logger.error(f"Failed to commit placeholder feedback: {e}")
            db.rollback()

    # Now run the regular cleanup
    marked_failed = cleanup_stale_feedback(db, module_id, student_id)

    total_fixed = len(missing_feedback) + marked_failed
    if total_fixed > 0:
        logger.info(f"🧹 Cleanup: Fixed {total_fixed} feedback rows ({len(missing_feedback)} missing, {marked_failed} stale)")

    return {
        "success": True,
        "marked_failed": marked_failed,
        "created_placeholders": len(missing_feedback),
        "total_fixed": total_fixed,
        "message": f"Fixed {total_fixed} feedback rows"
    }


# 🔄 Regenerate all failed feedback for an attempt
@router.post("/modules/{module_id}/regenerate-all-feedback")
def regenerate_all_failed_feedback(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    attempt: int = Query(..., description="Attempt number"),
    db: Session = Depends(get_db)
):
    """
    Regenerate all failed/timeout feedback for a specific attempt.
    Inserts new FeedbackJob rows — the worker picks them up automatically.
    """
    from app.models.student_answer import StudentAnswer
    from app.models.ai_feedback import AIFeedback

    logger.info(f"Regenerate all feedback requested for module {module_id}, student {student_id}, attempt {attempt}")

    # Get module to check max_attempts
    module = get_module_by_id(db, str(module_id))
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    max_attempts = 2
    if module.assignment_config:
        multiple_attempts_config = module.assignment_config.get("features", {}).get("multiple_attempts", {})
        max_attempts = multiple_attempts_config.get("max_attempts", 2)

    if not ai_feedback_allowed_for_attempt(module, attempt, max_attempts):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot regenerate AI feedback for attempt {attempt}. This is the final attempt reserved for teacher manual grading. AI feedback is only available for attempts 1-{max_attempts - 1}."
        )

    # Find all answers for this attempt (exclude mastery practice answers)
    answers = db.query(StudentAnswer).filter(
        StudentAnswer.student_id == student_id,
        StudentAnswer.module_id == module_id,
        StudentAnswer.attempt == attempt,
        StudentAnswer.is_mastery == False
    ).all()

    if not answers:
        raise HTTPException(status_code=404, detail="No answers found for this attempt")

    # Batch-fetch ALL feedback in one query (not N+1)
    answer_ids = [answer.id for answer in answers]
    all_feedback = db.query(AIFeedback).filter(
        AIFeedback.answer_id.in_(answer_ids)
    ).all()
    feedback_by_answer = {fb.answer_id: fb for fb in all_feedback}

    # Find which ones have failed/timeout feedback and enqueue retry jobs
    failed_answer_ids = []
    for answer in answers:
        feedback = feedback_by_answer.get(answer.id)
        if feedback and feedback.generation_status in ['failed', 'timeout']:
            # Reset the ai_feedback row so the worker can regenerate
            feedback.generation_status = 'pending'
            feedback.generation_progress = 0
            feedback.error_message = None
            feedback.error_type = None
            feedback.completed_at = None
            failed_answer_ids.append(str(answer.id))

    # Single commit for all resets, then batch-enqueue jobs
    if failed_answer_ids:
        db.commit()
        create_feedback_jobs_batch(
            db=db,
            answer_ids=failed_answer_ids,
            student_id=student_id,
            module_id=str(module_id),
            attempt=attempt,
            priority=1,
        )

    if not failed_answer_ids:
        return {
            "success": True,
            "message": "No failed feedback found to retry",
            "total_answers": len(answers),
            "failed_count": 0,
            "retried_count": 0
        }

    logger.info(f"Enqueued {len(failed_answer_ids)} retry jobs")

    return {
        "success": True,
        "message": f"Enqueued {len(failed_answer_ids)} feedback retries",
        "total_answers": len(answers),
        "failed_count": len(failed_answer_ids),
        "retried_count": len(failed_answer_ids),
        "answer_ids": failed_answer_ids,
    }


# 💬 Submit or update feedback critique (student rates AI feedback)
@router.post("/feedback/{feedback_id}/critique")
def create_or_update_feedback_critique(
    feedback_id: UUID,
    rating: int = Query(..., description="Rating from 1-5", ge=1, le=5),
    comment: str = Query(None, description="Optional comment"),
    feedback_type: str = Query(None, description="Category: helpful, not_helpful, incorrect, too_vague, too_harsh"),
    identity: StudentIdentity = Depends(get_current_student),
    db: Session = Depends(get_db)
):
    """
    Allow students to rate and comment on AI-generated feedback.
    This helps improve feedback quality by collecting student opinions.
    If student has already critiqued this feedback, updates the existing critique.
    """
    from app.models.feedback_critique import FeedbackCritique
    from app.models.ai_feedback import AIFeedback
    from app.models.student_answer import StudentAnswer

    # Verify feedback exists and belongs to this student's own answer
    feedback = db.query(AIFeedback).filter(AIFeedback.id == feedback_id).first()
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")

    owning_answer = db.query(StudentAnswer).filter(StudentAnswer.id == feedback.answer_id).first()
    if not owning_answer or owning_answer.student_id != identity.student_id:
        raise HTTPException(status_code=403, detail="This feedback does not belong to your session")

    student_id = identity.student_id

    # Check if student has already critiqued this feedback
    existing_critique = db.query(FeedbackCritique).filter(
        FeedbackCritique.feedback_id == feedback_id,
        FeedbackCritique.student_id == student_id
    ).first()

    if existing_critique:
        # Update existing critique
        existing_critique.rating = rating
        existing_critique.comment = comment
        existing_critique.feedback_type = feedback_type
        from datetime import datetime, timezone
        existing_critique.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(existing_critique)

        logger.info(f"✏️ Student {student_id} updated critique for feedback {feedback_id}: {rating}/5")

        return {
            "success": True,
            "critique_id": str(existing_critique.id),
            "message": "Feedback critique updated successfully",
            "critique": {
                "id": str(existing_critique.id),
                "feedback_id": str(existing_critique.feedback_id),
                "rating": existing_critique.rating,
                "comment": existing_critique.comment,
                "feedback_type": existing_critique.feedback_type,
                "created_at": existing_critique.created_at.isoformat(),
                "updated_at": existing_critique.updated_at.isoformat()
            }
        }
    else:
        # Create new critique
        critique = FeedbackCritique(
            feedback_id=feedback_id,
            student_id=student_id,
            rating=rating,
            comment=comment,
            feedback_type=feedback_type
        )
        db.add(critique)
        db.commit()
        db.refresh(critique)

        logger.info(f"💬 Student {student_id} critiqued feedback {feedback_id}: {rating}/5")

        return {
            "success": True,
            "critique_id": str(critique.id),
            "message": "Feedback critique submitted successfully",
            "critique": {
                "id": str(critique.id),
                "feedback_id": str(critique.feedback_id),
                "rating": critique.rating,
                "comment": critique.comment,
                "feedback_type": critique.feedback_type,
                "created_at": critique.created_at.isoformat(),
                "updated_at": critique.updated_at.isoformat()
            }
        }

# 📊 Get feedback critique for a specific feedback
@router.get("/feedback/{feedback_id}/critique")
def get_feedback_critique(
    feedback_id: UUID,
    student_id: str = Depends(get_current_student_id),
    db: Session = Depends(get_db)
):
    """
    Get student's critique of a specific feedback (if it exists)
    """
    from app.models.feedback_critique import FeedbackCritique

    critique = db.query(FeedbackCritique).filter(
        FeedbackCritique.feedback_id == feedback_id,
        FeedbackCritique.student_id == student_id
    ).first()

    if not critique:
        return {
            "has_critique": False,
            "critique": None
        }

    return {
        "has_critique": True,
        "critique": {
            "id": str(critique.id),
            "feedback_id": str(critique.feedback_id),
            "rating": critique.rating,
            "comment": critique.comment,
            "feedback_type": critique.feedback_type,
            "created_at": critique.created_at.isoformat(),
            "updated_at": critique.updated_at.isoformat()
        }
    }

# 📈 Get all feedback critiques for a module (for analytics/teacher view)
@router.get("/modules/{module_id}/feedback-critiques")
def get_module_feedback_critiques(
    module_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Get all feedback critiques for a module with complete context.
    Returns critiques with embedded feedback, student answer, and question data.
    """
    from app.models.feedback_critique import FeedbackCritique
    from app.models.ai_feedback import AIFeedback
    from app.models.student_answer import StudentAnswer
    from app.models.question import Question

    # Get all feedback for this module with joins (exclude mastery practice answers)
    feedbacks = db.query(AIFeedback).join(StudentAnswer).filter(
        StudentAnswer.module_id == module_id,
        StudentAnswer.is_mastery == False
    ).all()

    feedback_ids = [fb.id for fb in feedbacks]

    # Get all critiques for these feedbacks
    critiques = db.query(FeedbackCritique).filter(
        FeedbackCritique.feedback_id.in_(feedback_ids)
    ).all()

    # Calculate statistics
    total_critiques = len(critiques)
    if total_critiques == 0:
        return {
            "module_id": str(module_id),
            "total_critiques": 0,
            "average_rating": None,
            "rating_distribution": {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
            "feedback_types": {},
            "critiques": []
        }

    # Calculate statistics
    ratings = [c.rating for c in critiques]
    average_rating = sum(ratings) / len(ratings)

    rating_distribution = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    for rating in ratings:
        rating_distribution[rating] += 1

    feedback_types = {}
    for critique in critiques:
        if critique.feedback_type:
            feedback_types[critique.feedback_type] = feedback_types.get(critique.feedback_type, 0) + 1

    # Build critiques with full context using JOINs (not N+1)
    # Single query: critique + feedback + answer + question
    critique_ids = [c.id for c in critiques]
    critique_rows = db.query(
        FeedbackCritique, AIFeedback, StudentAnswer, Question
    ).join(
        AIFeedback, FeedbackCritique.feedback_id == AIFeedback.id
    ).join(
        StudentAnswer, AIFeedback.answer_id == StudentAnswer.id
    ).outerjoin(
        Question, StudentAnswer.question_id == Question.id
    ).filter(
        FeedbackCritique.id.in_(critique_ids)
    ).all()

    critiques_with_context = []
    for c, feedback, answer, question in critique_rows:
        feedback_data = feedback.feedback_data or {}

        critique_data = {
            "id": str(c.id),
            "feedback_id": str(c.feedback_id),
            "student_id": c.student_id,
            "rating": c.rating,
            "comment": c.comment,
            "feedback_type": c.feedback_type,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
            "feedback": {
                "id": str(feedback.id),
                "feedback_text": feedback_data.get("explanation", "") or feedback_data.get("feedback", ""),
                "is_correct": feedback.is_correct,
                "score": feedback.score,
                "points_earned": feedback.points_earned,
                "points_possible": feedback.points_possible
            },
            "answer": {
                "id": str(answer.id),
                "answer": answer.answer,
                "attempt": answer.attempt,
                "submitted_at": answer.submitted_at.isoformat()
            },
            "question": {
                "id": str(question.id),
                "text": question.text,
                "type": question.type,
                "options": question.options,
                "points": question.points
            } if question else {
                "id": str(answer.question_id),
                "text": "Question not found (may have been deleted)",
                "type": "unknown",
                "options": None,
                "points": 0
            }
        }

        critiques_with_context.append(critique_data)

    return {
        "module_id": str(module_id),
        "total_critiques": total_critiques,
        "total_feedbacks": len(feedbacks),
        "critique_rate": round((total_critiques / len(feedbacks) * 100), 1) if feedbacks else 0,
        "average_rating": round(average_rating, 2),
        "rating_distribution": rating_distribution,
        "feedback_types": feedback_types,
        "critiques": critiques_with_context
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 🎯 MASTERY LEARNING ENDPOINTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@router.get("/modules/{module_id}/mastery/state")
def get_mastery_state(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Get (and initialize if needed) the mastery queue state for a student.
    Returns queue entries with streak info and overall progress.
    """
    from app.crud.question_queue import initialize_queue, get_queue_state, get_mastery_progress
    from app.crud.question import get_questions_by_status
    from app.models.question import QuestionStatus

    module = get_module_by_id(db, str(module_id))
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    # Get active questions
    questions = get_questions_by_status(db, module_id, QuestionStatus.ACTIVE)
    if not questions:
        raise HTTPException(status_code=404, detail="No active questions found in this module")

    # Get mastery config
    mastery_config = (module.assignment_config or {}).get("features", {}).get("mastery_learning", {})
    randomize = mastery_config.get("queue_randomization", False)

    # Initialize queue (no-op if already exists)
    initialize_queue(
        db=db,
        student_id=student_id,
        module_id=module_id,
        question_ids=[q.id for q in questions],
        randomize=randomize
    )

    queue = get_queue_state(db, student_id, module_id)
    progress = get_mastery_progress(db, student_id, module_id)

    return {
        "progress": progress,
        "streak_required": mastery_config.get("streak_required", 3),
        "reset_on_wrong": mastery_config.get("reset_on_wrong", False),
        "queue": [
            {
                "question_id": str(entry.question_id),
                "position": entry.position,
                "streak_count": entry.streak_count,
                "is_mastered": entry.is_mastered,
                "attempts": entry.attempts
            }
            for entry in queue
        ]
    }


@router.post("/mastery/submit-answer")
def mastery_submit_answer(
    answer_data: StudentAnswerCreate,
    db: Session = Depends(get_db)
):
    """
    Submit an answer in mastery mode.
    - Saves the answer
    - Determines correctness (exact match for MCQ, AI feedback for open-ended)
    - Updates the streak in the question queue
    - Returns: is_correct, updated streak, feedback (only if wrong), progress, next_question_id
    """
    from app.crud.question import get_question_by_id
    from app.crud.question_queue import update_streak, get_mastery_progress, get_next_unmastered
    from app.models.question import QuestionStatus
    from app.services.ai_feedback import AIFeedbackService

    # Validate question exists and is active
    question = get_question_by_id(db, str(answer_data.question_id))
    if not question:
        raise HTTPException(status_code=404, detail="Question not found")
    if question.status != QuestionStatus.ACTIVE:
        raise HTTPException(status_code=403, detail="Question is not available")

    # Get module and mastery config
    module = get_module_by_id(db, str(answer_data.module_id))
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")

    mastery_config = (module.assignment_config or {}).get("features", {}).get("mastery_learning", {})
    streak_required = mastery_config.get("streak_required", 3)
    reset_on_wrong = mastery_config.get("reset_on_wrong", False)

    # Save or update the answer (tagged is_mastery=True so it never leaks into test feedback tab)
    existing = get_student_answer(
        db, answer_data.student_id, answer_data.question_id, answer_data.attempt
    )
    if existing:
        created_answer = update_student_answer(db, existing.id, StudentAnswerUpdate(answer=answer_data.answer))
    else:
        created_answer = create_student_answer(db, answer_data)

    # Tag as mastery — belt-and-suspenders in case the delete below fails silently
    created_answer.is_mastery = True
    db.commit()

    # ── Determine correctness ──────────────────────────────────────
    is_correct = False
    feedback_result = None

    answer_payload = answer_data.answer or {}
    q_type = (question.type or "").lower()

    if q_type in ("mcq", "mcq_multiple"):
        # Exact match for MCQ
        selected = answer_payload.get("selected_option_id", "")
        correct = question.correct_option_id or question.correct_answer or ""
        is_correct = bool(selected and correct and selected.upper() == correct.upper())
        # Generate feedback only when wrong
        if not is_correct:
            try:
                feedback_service = AIFeedbackService()
                feedback_result = feedback_service.generate_instant_feedback(
                    db=db,
                    student_answer=created_answer,
                    question_id=str(answer_data.question_id),
                    module_id=str(answer_data.module_id)
                )
            except Exception as e:
                logger.warning(f"Mastery feedback generation failed: {e}")
    else:
        # Open-ended: always generate AI feedback; use its is_correct flag
        try:
            feedback_service = AIFeedbackService()
            feedback_result = feedback_service.generate_instant_feedback(
                db=db,
                student_answer=created_answer,
                question_id=str(answer_data.question_id),
                module_id=str(answer_data.module_id)
            )
            is_correct = bool(feedback_result.get("is_correct", False))
        except Exception as e:
            logger.warning(f"Mastery feedback generation failed: {e}")
            is_correct = False

    # ── Delete the saved answer so mastery attempts don't appear in the feedback tab
    # Mastery is practice mode — only the streak matters, not the answer history.
    # ai_feedback cascades automatically (ondelete="CASCADE" on the FK).
    try:
        delete_student_answer(db, created_answer.id)
    except Exception as e:
        logger.warning(f"Could not delete mastery answer record: {e}")

    # ── Update streak ──────────────────────────────────────────────
    updated_entry = update_streak(
        db=db,
        student_id=answer_data.student_id,
        question_id=answer_data.question_id,
        module_id=answer_data.module_id,
        is_correct=is_correct,
        reset_on_wrong=reset_on_wrong,
        streak_required=streak_required
    )

    # ── Progress & next question ───────────────────────────────────
    progress = get_mastery_progress(db, answer_data.student_id, answer_data.module_id)
    next_entry = get_next_unmastered(db, answer_data.student_id, answer_data.module_id)

    return {
        "is_correct": is_correct,
        "streak_count": updated_entry.streak_count if updated_entry else 0,
        "is_mastered": updated_entry.is_mastered if updated_entry else False,
        "streak_required": streak_required,
        # Feedback only when wrong (hints, no correct answer revealed)
        "feedback": feedback_result if not is_correct else None,
        "progress": progress,
        "next_question_id": str(next_entry.question_id) if next_entry else None,
        "all_mastered": progress["all_mastered"]
    }


@router.post("/modules/{module_id}/mastery/reset")
def reset_mastery_queue(
    module_id: UUID,
    student_id: str = Depends(get_current_student_for_module),
    db: Session = Depends(get_db)
):
    """
    Reset all mastery progress for a student in a module so they can practice again.
    Clears streaks, mastered flags, and attempt counts.
    """
    from app.crud.question_queue import reset_queue, get_mastery_progress

    reset_queue(db, student_id=student_id, module_id=module_id)
    progress = get_mastery_progress(db, student_id, module_id)
    return {"reset": True, "progress": progress}



def _is_uuid_str(val: str) -> bool:
    try:
        uuid_lib.UUID(val)
        return True
    except (ValueError, AttributeError):
        return False


@router.post("/join-public/{module_id}")
def join_public_module(
    module_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
):
    """Join a public module without needing an access code."""
    from app.models.student_enrollment import StudentEnrollment
    from datetime import datetime, timezone

    module = get_module_by_id(db, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
    if module.visibility != "public":
        raise HTTPException(status_code=403, detail="This module is not public")
    if not module.is_active:
        raise HTTPException(status_code=400, detail="Module is not active")

    existing = db.query(StudentEnrollment).filter(
        StudentEnrollment.student_id == current_user.id,
        StudentEnrollment.module_id == module.id,
    ).first()
    if existing:
        return {"message": "Already enrolled", "module_id": str(module.id)}

    db.add(StudentEnrollment(
        student_id=current_user.id,
        module_id=module.id,
        access_code_used="PUBLIC",
        enrolled_at=datetime.now(timezone.utc),
    ))
    db.commit()
    return {"message": "Joined successfully", "module_id": str(module.id), "name": module.name}


@router.get("/my-modules")
def get_my_modules(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
):
    """Return all modules the logged-in student is enrolled in (UUID and banner_id)."""
    from app.models.student_enrollment import StudentEnrollment
    from app.models.module import Module as ModuleModel

    student_ids = [current_user.id]
    if current_user.banner_id:
        student_ids.append(current_user.banner_id)

    enrollments = db.query(StudentEnrollment).filter(
        StudentEnrollment.student_id.in_(student_ids)
    ).all()

    module_ids = list({e.module_id for e in enrollments})
    modules = db.query(ModuleModel).filter(ModuleModel.id.in_(module_ids)).all()
    enrollment_map = {e.module_id: e for e in enrollments}

    return [
        {
            "id": str(m.id),
            "name": m.name,
            "description": m.description,
            "teacher_id": m.teacher_id,
            "is_active": m.is_active,
            "visibility": m.visibility,
            "access_code": m.access_code,
            "due_date": m.due_date.isoformat() if m.due_date else None,
            "enrolled_at": enrollment_map[m.id].enrolled_at.isoformat() if m.id in enrollment_map else None,
            "is_claimed": _is_uuid_str(enrollment_map[m.id].student_id) if m.id in enrollment_map else False,
        }
        for m in modules
    ]
