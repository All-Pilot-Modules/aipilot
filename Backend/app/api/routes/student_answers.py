from math import isfinite
from pydantic import BaseModel, Field
from sqlalchemy import func
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from uuid import UUID
from typing import List, Optional

from app.schemas.student_answer import StudentAnswerCreate, StudentAnswerOut, StudentAnswerUpdate
from app.schemas.feedback import AIFeedbackResponse
from app.crud.student_answer import (
    create_student_answer,
    get_student_answer_by_id,
    get_student_answers_by_module,
    update_student_answer,
    delete_student_answer,
    delete_student_assignment,
    get_student_answers_by_document,
    get_student_answer
)
from app.services.ai_feedback import AIFeedbackService
from app.database import get_db
from app.core.auth import require_roles
from app.models.user import User
from app.models.module import Module
from app.models.student_answer import StudentAnswer
from app.models.test_submission import TestSubmission
from app.services.grading_access import grading_module
from app.services.feedback_visibility import (
    approve_feedback, get_max_attempts, ai_feedback_allowed_for_attempt, requires_teacher_review,
)

router = APIRouter()

# Get all student answers with optional module filtering
@router.get("/", response_model=List[dict])
def get_all_student_answers(
    module_id: Optional[UUID] = Query(None, description="Filter by module ID"),
    question_id: Optional[UUID] = Query(None, description="Filter by question ID"),
    student_id: Optional[str] = Query(None, description="Filter by student ID"),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Get all student answers, optionally filtered by module, question, or student.
    Teachers only see answers from modules they own; admins see all modules.
    """
    try:
        if module_id:
            module = db.query(Module).filter(Module.id == module_id).first()
            if not module:
                raise HTTPException(status_code=404, detail="Module not found")
            if module.teacher_id != current_user.id and current_user.role != "admin":
                raise HTTPException(status_code=403, detail="Not authorized for this module")
            # Get answers for specific module
            answers = get_student_answers_by_module(db, module_id)
            return answers
        else:
            # Get all answers (you might want to add pagination here)
            from app.models.student_answer import StudentAnswer
            from app.models.question import Question

            query = db.query(
                StudentAnswer,
                Question.text,
                Question.options,
                Question.correct_answer,
                Question.correct_option_id
            ).join(Question, StudentAnswer.question_id == Question.id)

            if current_user.role != "admin":
                query = query.join(Module, StudentAnswer.module_id == Module.id).filter(
                    Module.teacher_id == current_user.id
                )

            if student_id:
                query = query.filter(StudentAnswer.student_id == student_id)

            if question_id:
                query = query.filter(StudentAnswer.question_id == question_id)

            results = query.all()

            # Convert to list of dictionaries with question_text, options, and correct answer included
            answer_list = []
            for answer, question_text, question_options, correct_answer, correct_option_id in results:
                answer_dict = {
                    "id": answer.id,
                    "student_id": answer.student_id,
                    "question_id": answer.question_id,
                    "module_id": answer.module_id,
                    "document_id": answer.document_id,
                    "answer": answer.answer,
                    "attempt": answer.attempt,
                    "submitted_at": answer.submitted_at,
                    "question_text": question_text,
                    "question_options": question_options,
                    "correct_answer": correct_answer,
                    "correct_option_id": correct_option_id
                }
                answer_list.append(answer_dict)

            return answer_list
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch student answers: {str(e)}")

# Get specific student answer by ID
@router.get("/{answer_id}", response_model=StudentAnswerOut)
def get_student_answer_by_id_route(
    answer_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Get a specific student answer by ID
    """
    answer = get_student_answer_by_id(db, answer_id)
    if not answer:
        raise HTTPException(status_code=404, detail="Student answer not found")
    return answer

# Create new student answer
@router.post("/")
def create_new_student_answer(
    answer_data: StudentAnswerCreate,
    generate_feedback: bool = Query(False, description="Automatically generate AI feedback"),
    db: Session = Depends(get_db)
):
    """
    Create a new student answer, optionally with AI feedback

    Args:
        answer_data: Student answer data
        generate_feedback: If True, automatically generates AI feedback for the answer
        db: Database session

    Returns:
        Dictionary containing:
        - answer: The created/updated student answer
        - feedback: AI feedback (if generate_feedback=True)
    """
    try:
        # Check if answer already exists for this attempt
        existing_answer = get_student_answer(
            db, answer_data.student_id, answer_data.question_id, answer_data.attempt
        )

        if existing_answer:
            # Update existing answer
            update_data = StudentAnswerUpdate(answer=answer_data.answer)
            saved_answer = update_student_answer(db, existing_answer.id, update_data)
        else:
            # Create new answer
            saved_answer = create_student_answer(db, answer_data)

        # Prepare response
        result = {
            "answer": {
                "id": str(saved_answer.id),
                "student_id": saved_answer.student_id,
                "question_id": str(saved_answer.question_id),
                "module_id": str(saved_answer.module_id),
                "document_id": str(saved_answer.document_id) if saved_answer.document_id else None,
                "answer": saved_answer.answer,
                "attempt": saved_answer.attempt,
                "submitted_at": saved_answer.submitted_at.isoformat()
            }
        }

        # Generate feedback if requested (typically for first attempt)
        if generate_feedback:
            try:
                feedback_service = AIFeedbackService()
                feedback = feedback_service.generate_instant_feedback(
                    db=db,
                    student_answer=saved_answer,
                    question_id=str(saved_answer.question_id),
                    module_id=str(saved_answer.module_id)
                )
                result["feedback"] = feedback
                result["feedback_generated"] = not feedback.get("error", False)

            except Exception as feedback_error:
                # Don't fail the entire request if feedback generation fails
                result["feedback"] = None
                result["feedback_generated"] = False
                result["feedback_error"] = str(feedback_error)

        return result

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create student answer: {str(e)}")

# Update student answer
@router.put("/{answer_id}", response_model=StudentAnswerOut)
def update_student_answer_route(
    answer_id: UUID,
    answer_data: StudentAnswerUpdate,
    db: Session = Depends(get_db)
):
    """
    Update a student answer
    """
    try:
        updated_answer = update_student_answer(db, answer_id, answer_data)
        if not updated_answer:
            raise HTTPException(status_code=404, detail="Student answer not found")
        return updated_answer
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update student answer: {str(e)}")

# Delete specific student answer
@router.delete("/{answer_id}")
def delete_student_answer_route(
    answer_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Delete a specific student answer
    """
    try:
        deleted_answer = delete_student_answer(db, answer_id)
        if not deleted_answer:
            raise HTTPException(status_code=404, detail="Student answer not found")
        return {"detail": "Student answer deleted successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete student answer: {str(e)}")

# Delete all data for a student in a module (delete student from module)
@router.delete("/modules/{module_id}/students/{student_id}")
def delete_student_assignment_route(
    module_id: UUID,
    student_id: str,
    db: Session = Depends(get_db)
):
    """
    Delete all data for a student in a specific module including:
    - Student answers and AI feedback
    - Student enrollment
    - Survey responses
    - Test submissions
    - Chat conversations
    """
    try:
        deleted_count = delete_student_assignment(db, student_id, module_id)
        if deleted_count == 0:
            raise HTTPException(status_code=404, detail="No data found for this student in this module")
        return {"detail": f"Successfully deleted all data for student {student_id} from module ({deleted_count} records removed)"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete student data: {str(e)}")

# Get student answers for a specific document
@router.get("/documents/{document_id}")
def get_student_answers_by_document_route(
    document_id: UUID,
    student_id: Optional[str] = Query(None, description="Filter by student ID"),
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    db: Session = Depends(get_db)
):
    """
    Get student answers for a specific document
    """
    try:
        if student_id:
            answers = get_student_answers_by_document(db, student_id, document_id, attempt)
        else:
            # Get all answers for this document
            from app.models.student_answer import StudentAnswer
            answers = db.query(StudentAnswer).filter(
                StudentAnswer.document_id == document_id,
                StudentAnswer.attempt == attempt
            ).all()

        return answers
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch student answers: {str(e)}")


# Generate AI feedback for a student answer
@router.post("/{answer_id}/feedback", response_model=AIFeedbackResponse)
def generate_feedback_for_answer(
    answer_id: UUID,
    db: Session = Depends(get_db)
):
    """
    Generate AI feedback for a specific student answer using rubric and RAG

    This endpoint:
    1. Retrieves the student answer from the database
    2. Loads the module's rubric configuration
    3. Retrieves relevant course material context (RAG)
    4. Builds a dynamic prompt based on rubric settings
    5. Calls OpenAI API to generate feedback
    6. Returns structured feedback with scores and explanations
    """
    try:
        # Get the student answer
        answer = get_student_answer_by_id(db, answer_id)
        if not answer:
            raise HTTPException(status_code=404, detail="Student answer not found")

        # Initialize AI feedback service
        feedback_service = AIFeedbackService()

        # Generate feedback with rubric and RAG integration
        feedback = feedback_service.generate_instant_feedback(
            db=db,
            student_answer=answer,
            question_id=str(answer.question_id),
            module_id=str(answer.module_id)
        )

        # Check for errors
        if feedback.get("error"):
            raise HTTPException(
                status_code=500,
                detail=f"Failed to generate feedback: {feedback.get('message', 'Unknown error')}"
            )

        return feedback

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate feedback: {str(e)}"
        )


# Get feedback for all answers in a module (batch)
@router.post("/modules/{module_id}/feedback/batch")
def generate_batch_feedback(
    module_id: UUID,
    student_id: Optional[str] = Query(None, description="Filter by student ID"),
    attempt: int = Query(1, description="Attempt number", ge=1, le=5),
    db: Session = Depends(get_db)
):
    """
    Generate feedback for multiple student answers in a module (batch operation)
    Useful for generating feedback for all students after they submit
    """
    try:
        # Get all answers for this module
        from app.models.student_answer import StudentAnswer
        query = db.query(StudentAnswer).filter(
            StudentAnswer.module_id == module_id,
            StudentAnswer.attempt == attempt
        )

        if student_id:
            query = query.filter(StudentAnswer.student_id == student_id)

        answers = query.all()

        if not answers:
            return {
                "message": "No answers found",
                "feedback_generated": 0,
                "results": []
            }

        # Generate feedback for each answer
        feedback_service = AIFeedbackService()
        results = []
        success_count = 0

        for answer in answers:
            try:
                feedback = feedback_service.generate_instant_feedback(
                    db=db,
                    student_answer=answer,
                    question_id=str(answer.question_id),
                    module_id=str(answer.module_id)
                )

                results.append({
                    "answer_id": str(answer.id),
                    "student_id": answer.student_id,
                    "question_id": str(answer.question_id),
                    "success": not feedback.get("error", False),
                    "feedback": feedback
                })

                if not feedback.get("error"):
                    success_count += 1

            except Exception as e:
                results.append({
                    "answer_id": str(answer.id),
                    "student_id": answer.student_id,
                    "question_id": str(answer.question_id),
                    "success": False,
                    "error": str(e)
                })

        return {
            "message": f"Generated feedback for {success_count}/{len(answers)} answers",
            "feedback_generated": success_count,
            "total_answers": len(answers),
            "results": results
        }

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate batch feedback: {str(e)}"
        )


# ==================== TEACHER GRADING ENDPOINTS ====================

def _submitted_finals(db, module):
    return db.query(StudentAnswer).join(
        TestSubmission,
        (TestSubmission.student_id == StudentAnswer.student_id)
        & (TestSubmission.module_id == StudentAnswer.module_id)
        & (TestSubmission.attempt == StudentAnswer.attempt),
    ).filter(
        StudentAnswer.module_id == module.id,
        StudentAnswer.attempt == get_max_attempts(module),
        StudentAnswer.is_mastery.is_(False),
    )


def _check_submission(db, answer, user):
    module = grading_module(db, answer.module_id, user)
    if not _submitted_finals(db, module).filter(StudentAnswer.id == answer.id).first():
        raise HTTPException(status_code=400, detail="A submitted final answer is required")


@router.get("/module/{module_id}/final-submissions")
def get_final_submissions_for_grading(
    module_id: UUID,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """List submitted final answers, including partially answered tests."""
    from app.models.question import Question
    from app.models.ai_feedback import AIFeedback
    from app.models.teacher_grade import TeacherGrade

    module = grading_module(db, module_id, current_user)
    rows = (_submitted_finals(db, module)
            .join(Question, Question.id == StudentAnswer.question_id)
            .outerjoin(AIFeedback, AIFeedback.answer_id == StudentAnswer.id)
            .outerjoin(TeacherGrade, TeacherGrade.answer_id == StudentAnswer.id)
            .add_columns(Question, AIFeedback, TeacherGrade)
            .order_by(Question.question_order, Question.id))
    results = []
    final = get_max_attempts(module)
    expects_review = (ai_feedback_allowed_for_attempt(module, final)
                      and requires_teacher_review(module, final))
    for answer, question, ai_feedback, teacher_grade in rows:
        waiting = expects_review and not ai_feedback and not teacher_grade
        results.append({
            "answer_id": str(answer.id),
            "student_id": answer.student_id,
            "question_id": str(question.id),
            "question_text": question.text,
            "question_type": question.type,
            "image_url": question.image_url,
            "question_points": question.points,
            "question_options": question.options,  # Include options for MCQ display
            "question_extended_config": question.extended_config,  # For multi-part and other complex types
            "correct_answer": question.correct_option_id or question.correct_answer,  # For MCQ - correct option ID
            "student_answer": answer.answer,
            "attempt": answer.attempt,  # Include the attempt number
            "submitted_at": answer.submitted_at.isoformat() if answer.submitted_at else None,
            "ai_score": ai_feedback.score if ai_feedback else None,
            "ai_criterion_scores": ai_feedback.criterion_scores if ai_feedback else None,
            "ai_suggested_score": ai_feedback.points_earned if ai_feedback else None,
            "ai_feedback": ai_feedback.feedback_data if ai_feedback else None,
            "ai_feedback_explanation": (ai_feedback.feedback_data or {}).get("explanation") if ai_feedback else None,
            "released": ai_feedback.released if ai_feedback else not waiting,
            "requires_teacher_review": ai_feedback.requires_teacher_review if ai_feedback else waiting,
            "ai_generation_status": ai_feedback.generation_status if ai_feedback else None,
            "teacher_grade": {
                "points_awarded": teacher_grade.points_awarded,
                "feedback_text": teacher_grade.feedback_text,
                "ai_suggested_score": teacher_grade.ai_suggested_score,
                "overridden_ai": teacher_grade.overridden_ai,
                "graded_by": teacher_grade.graded_by,
                "graded_at": teacher_grade.graded_at.isoformat()
            } if teacher_grade else None,
            "is_graded": teacher_grade is not None
        })

    return {
        "module_id": str(module_id),
        "total_submissions": len(results),
        "graded_count": sum(1 for r in results if r["is_graded"]),
        "ungraded_count": sum(1 for r in results if not r["is_graded"]),
        "submissions": results
    }


class GradeEdit(BaseModel):
    points_awarded: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    feedback_text: Optional[str] = None


class DraftRelease(GradeEdit):
    answer_id: UUID


@router.post("/teacher-grade")
def create_or_update_teacher_grade(
    answer_id: UUID = Query(..., description="Student answer ID"),
    edit: Optional[GradeEdit] = None,
    points_awarded: Optional[float] = Query(None, ge=0, allow_inf_nan=False),
    feedback_text: Optional[str] = Query(None, description="Teacher's feedback"),
    teacher_id: str = Query(..., description="Teacher user ID"),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Create or update a teacher grade for a student answer.
    This takes precedence over AI-generated grades.
    """
    from app.models.student_answer import StudentAnswer
    from app.models.question import Question
    from app.models.ai_feedback import AIFeedback
    from app.models.teacher_grade import TeacherGrade
    import uuid

    # Get the student answer
    answer = db.query(StudentAnswer).filter(StudentAnswer.id == answer_id).first()
    if not answer:
        raise HTTPException(status_code=404, detail="Student answer not found")
    _check_submission(db, answer, current_user)
    teacher_id = current_user.id

    # Get the question to validate points
    question = db.query(Question).filter(Question.id == answer.question_id).first()
    if not question:
        raise HTTPException(status_code=404, detail="Question not found")

    teacher_grade = db.query(TeacherGrade).filter(TeacherGrade.answer_id == answer_id).first()
    if edit is not None:
        points_awarded, feedback_text = edit.points_awarded, edit.feedback_text
    if points_awarded is None and teacher_grade:
        points_awarded = teacher_grade.points_awarded
    if points_awarded is None or not isfinite(points_awarded) or not 0 <= points_awarded <= question.points:
        raise HTTPException(status_code=400, detail=f"Enter points between 0 and {question.points}")

    ai_feedback = db.query(AIFeedback).filter(AIFeedback.answer_id == answer_id).first()
    if ai_feedback and ai_feedback.requires_teacher_review and not ai_feedback.released:
        raise HTTPException(status_code=409, detail="Release the private draft through review")
    ai_suggested_score = ai_feedback.points_earned if ai_feedback else None

    if teacher_grade:
        # Update existing grade
        teacher_grade.points_awarded = points_awarded
        if feedback_text is not None:
            teacher_grade.feedback_text = feedback_text
        teacher_grade.ai_suggested_score = ai_suggested_score
        teacher_grade.overridden_ai = (ai_suggested_score is not None and
                                       abs(points_awarded - ai_suggested_score) > 0.01)
        teacher_grade.graded_by = teacher_id
        teacher_grade.graded_at = func.now()
    else:
        # Create new grade
        teacher_grade = TeacherGrade(
            id=uuid.uuid4(),
            answer_id=answer_id,
            student_id=answer.student_id,
            question_id=answer.question_id,
            module_id=answer.module_id,
            points_awarded=points_awarded,
            feedback_text=feedback_text,
            ai_suggested_score=ai_suggested_score,
            overridden_ai=(ai_suggested_score is not None and
                          abs(points_awarded - ai_suggested_score) > 0.01),
            graded_by=teacher_id
        )
        db.add(teacher_grade)

    db.commit()
    db.refresh(teacher_grade)

    return {
        "success": True,
        "grade_id": str(teacher_grade.id),
        "answer_id": str(answer_id),
        "points_awarded": points_awarded,
        "points_possible": question.points,
        "ai_suggested_score": ai_suggested_score,
        "overridden_ai": teacher_grade.overridden_ai,
        "graded_by": teacher_id,
        "graded_at": teacher_grade.graded_at.isoformat()
    }


@router.get("/teacher-grade/{answer_id}")
def get_teacher_grade(
    answer_id: UUID,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Get teacher grade for a specific student answer.
    """
    from app.models.teacher_grade import TeacherGrade

    teacher_grade = db.query(TeacherGrade).filter(
        TeacherGrade.answer_id == answer_id
    ).first()

    if not teacher_grade:
        raise HTTPException(status_code=404, detail="Teacher grade not found")

    grading_module(db, teacher_grade.module_id, current_user)
    return {
        "grade_id": str(teacher_grade.id),
        "answer_id": str(teacher_grade.answer_id),
        "student_id": teacher_grade.student_id,
        "question_id": str(teacher_grade.question_id),
        "module_id": str(teacher_grade.module_id),
        "points_awarded": teacher_grade.points_awarded,
        "feedback_text": teacher_grade.feedback_text,
        "ai_suggested_score": teacher_grade.ai_suggested_score,
        "overridden_ai": teacher_grade.overridden_ai,
        "graded_by": teacher_grade.graded_by,
        "graded_at": teacher_grade.graded_at.isoformat()
    }


@router.post("/review/release")
def release_final_feedback(
    answer_id: UUID = Query(..., description="Student answer ID"),
    teacher_id: str = Query(..., description="Teacher user ID"),
    feedback_text: Optional[str] = Query(None, description="Teacher's feedback (overrides AI)"),
    points_awarded: Optional[float] = Query(None, ge=0, allow_inf_nan=False),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Release final-attempt feedback to the student.
    - If feedback_text / points_awarded provided: saves a TeacherGrade and releases.
    - Otherwise: approves the AI draft as-is and releases.
    """
    answer = db.get(StudentAnswer, answer_id)
    if not answer:
        raise HTTPException(status_code=404, detail="Answer not found")
    edit = DraftRelease(answer_id=answer_id, points_awarded=points_awarded, feedback_text=feedback_text)
    release_selected_feedback(answer.module_id, answer.student_id, [edit], current_user, db)
    return {
        "success": True, "answer_id": str(answer_id), "released": True,
        "has_teacher_grade": feedback_text is not None or points_awarded is not None,
    }


@router.post("/review/release-selected")
def release_selected_feedback(
    module_id: UUID,
    student_id: str,
    edits: List[DraftRelease],
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db),
):
    """Publish exactly the reviewed drafts and their edits in one transaction."""
    from app.models.ai_feedback import AIFeedback
    from app.models.question import Question
    from app.models.teacher_grade import TeacherGrade

    module = grading_module(db, module_id, current_user)
    selected = {edit.answer_id: edit for edit in edits}
    if not selected or len(selected) != len(edits):
        raise HTTPException(status_code=400, detail="Select one or more distinct answers")

    rows = (
        _submitted_finals(db, module)
        .join(AIFeedback, AIFeedback.answer_id == StudentAnswer.id)
        .join(Question, Question.id == StudentAnswer.question_id)
        .filter(
            StudentAnswer.student_id == student_id, StudentAnswer.id.in_(selected.keys()),
            AIFeedback.requires_teacher_review.is_(True), AIFeedback.released.is_(False),
            AIFeedback.generation_status == "completed",
        )
        .add_columns(AIFeedback, Question.points)
        .order_by(StudentAnswer.id)
        .with_for_update(of=AIFeedback)
        .all()
    )
    if len(rows) != len(selected) or any((fb.feedback_data or {}).get("fallback") for _, fb, _ in rows):
        raise HTTPException(status_code=409, detail="Some drafts are no longer available. Refresh and review your selection.")

    grades = {g.answer_id: g for g in db.query(TeacherGrade).filter(
        TeacherGrade.answer_id.in_(selected.keys())
    )}
    changes = []
    for answer, fb, maximum in rows:
        edit = selected[answer.id]
        if edit.points_awarded is None and edit.feedback_text is None:
            continue
        suggested = fb.points_earned
        if suggested is None and fb.score is not None:
            suggested = maximum * fb.score / 100
        points = edit.points_awarded
        if points is None:
            points = grades[answer.id].points_awarded if answer.id in grades else suggested
        if points is None or not isfinite(points) or not 0 <= points <= maximum:
            raise HTTPException(status_code=400, detail=f"Enter points between 0 and {maximum}")
        changes.append((answer, edit, points, suggested))

    for answer, edit, points, suggested in changes:
        grade = grades.get(answer.id)
        if grade is None:
            grade = TeacherGrade(answer_id=answer.id, module_id=module_id,
                                 student_id=student_id, question_id=answer.question_id)
            db.add(grade)
        grade.points_awarded = points
        if edit.feedback_text is not None:
            grade.feedback_text = edit.feedback_text
        grade.ai_suggested_score = suggested
        grade.overridden_ai = suggested is not None and points != suggested
        grade.graded_by = current_user.id
        grade.graded_at = func.now()

    for _, fb, _ in rows:
        approve_feedback(fb)
    db.commit()
    return {"success": True, "released_count": len(rows)}


@router.post("/review/release-bulk")
def release_final_feedback_bulk(
    module_id: UUID = Query(..., description="Module ID"),
    student_id: str = Query(..., description="Student ID"),
    teacher_id: str = Query(..., description="Teacher user ID"),
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Approve and release ALL pending-review final-attempt feedback for one student in a module.
    Use this when the teacher wants to approve all AI drafts without changes.
    """
    from app.models.ai_feedback import AIFeedback
    from app.models.student_answer import StudentAnswer

    module = grading_module(db, module_id, current_user)
    ids = _submitted_finals(db, module).filter(
        StudentAnswer.student_id == student_id
    ).with_entities(StudentAnswer.id)
    unreleased = (
        db.query(AIFeedback)
        .filter(
            AIFeedback.answer_id.in_(ids),
            AIFeedback.requires_teacher_review == True,
            AIFeedback.released == False,
            AIFeedback.generation_status == 'completed',
        )
        .all()
    )

    unreleased = [fb for fb in unreleased if not (fb.feedback_data or {}).get("fallback")]
    for fb in unreleased:
        approve_feedback(fb)

    if unreleased:
        db.commit()

    return {
        "success": True,
        "released_count": len(unreleased),
        "module_id": str(module_id),
        "student_id": student_id,
    }


@router.get("/teacher-grades/module/{module_id}/student/{student_id}")
def get_teacher_grades_for_student(
    module_id: UUID,
    student_id: str,
    current_user: User = Depends(require_roles(["teacher", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Get all teacher grades for a specific student in a module.
    Returns teacher grades with question details and answer information.
    """
    from app.models.teacher_grade import TeacherGrade
    from app.models.question import Question
    from app.models.student_answer import StudentAnswer

    grading_module(db, module_id, current_user)
    # Get all teacher grades for this student in this module
    teacher_grades = db.query(TeacherGrade).filter(
        TeacherGrade.module_id == module_id,
        TeacherGrade.student_id == student_id
    ).all()

    results = []
    for grade in teacher_grades:
        # Get question details
        question = db.query(Question).filter(Question.id == grade.question_id).first()

        # Get the student answer
        answer = db.query(StudentAnswer).filter(StudentAnswer.id == grade.answer_id).first()

        results.append({
            "grade_id": str(grade.id),
            "answer_id": str(grade.answer_id),
            "question_id": str(grade.question_id),
            "question_text": question.text if question else None,
            "question_type": question.type if question else None,
            "question_points": question.points if question else None,
            "student_answer": answer.answer if answer else None,
            "attempt": answer.attempt if answer else None,
            "points_awarded": grade.points_awarded,
            "feedback_text": grade.feedback_text,
            "ai_suggested_score": grade.ai_suggested_score,
            "overridden_ai": grade.overridden_ai,
            "graded_by": grade.graded_by,
            "graded_at": grade.graded_at.isoformat() if grade.graded_at else None
        })

    return {
        "module_id": str(module_id),
        "student_id": student_id,
        "total_grades": len(results),
        "grades": results
    }

