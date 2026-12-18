from datetime import datetime
from unittest.mock import Mock
import pytest
from app.services import feedback_worker as worker
from app.models.ai_feedback import AIFeedback
from app.models.feedback_job import FeedbackJob
from app.models.student_answer import StudentAnswer


@pytest.mark.parametrize(
    "mode,path,show",
    [
        (m, p, s)
        for m in ["teacher", "review", "auto"]
        for p, s in [
            ("normal", True),
            ("normal", False),
            ("autosave", True),
            ("key", True),
            ("early", True),
        ]
        if m != "teacher" or p != "early"
    ]
    + [("review", "key-selected", False), ("review", "key-approve", True), ("review", "key-bulk", True), ("review", "selected", True), ("review", "bulk", True), ("review", "approve", True)],
)
def test_final_grading_flow(
    short_question,
    client,
    db_session,
    test_module,
    student_session,
    teacher_user,
    auth_headers_teacher,
    student_user,
    mcq_question,
    monkeypatch,
    mode,
    path,
    show,
):
    db = db_session
    mid = str(test_module.id)
    sid = student_user.id
    t = auth_headers_teacher
    base = "/api/student/modules/" + mid
    teacher = "/api/student-answers/"
    test_module.assignment_config = {
        "features": {"multiple_attempts": {"max_attempts": 2}}
    }
    db.flush()

    def ok(r):
        assert r.status_code == 200, (r.status_code, r.text[:130])
        return r.json()

    ok(
        client.patch(
            "/api/modules/" + mid + "/grading-settings",
            headers=t,
            json=dict(
                mode="auto",
                final_attempt_mode="submit_only" if mode == "teacher" else "learn",
                require_teacher_approval=mode == "review",
                show_score_to_student=show,
                show_correct_answer_to_student=path.startswith("key"),
                show_explanation_to_student=not path.startswith("key"),
                show_hints_to_student=not path.startswith("key"),
            ),
        )
    )
    from app.crud.test_submission import create_submission

    create_submission(db, sid, test_module.id, 1, 1)
    db.add(
        StudentAnswer(
            student_id=sid,
            module_id=test_module.id,
            question_id=mcq_question.id,
            answer={"selected_option_id": "A"},
            attempt=1,
        )
    )
    # This question is skipped in the final. The submitted one still needs grading.
    db.add(
        StudentAnswer(
            student_id=sid,
            module_id=test_module.id,
            question_id=short_question.id,
            answer={"text": "first"},
            attempt=1,
        )
    )
    db.commit()

    def student():
        return [
            row
            for row in ok(client.get(base + "/feedback", headers=student_session))
            if row["attempt"] == 2
        ]

    def finals():
        return ok(
            client.get(teacher + "module/" + mid + "/final-submissions", headers=t)
        )["submissions"]

    ok(
        client.post(
            "/api/student/save-answer?speculative="
            + str(path in ("autosave", "early")).lower(),
            headers=student_session,
            json={
                "student_id": sid,
                "module_id": mid,
                "question_id": str(mcq_question.id),
                "answer": {"selected_option_id": "B"},
                "attempt": 2,
            },
        )
    )
    ans = db.query(StudentAnswer).filter_by(attempt=2).one()
    params = dict(
        answer_id=str(ans.id),
        teacher_id=teacher_user.id,
        points_awarded=0.5,
        feedback_text="Teacher correction",
    )
    monkeypatch.setattr(worker, "calculate_test_score", Mock())
    assert finals() == []
    assert (
        client.post(teacher + "teacher-grade", headers=t, params=params).status_code
        == 400
    )
    if path != "early":
        res = ok(client.post(base + "/submit-test?attempt=2", headers=student_session))
    job = db.query(FeedbackJob).filter_by(answer_id=ans.id).one_or_none()

    def status():
        result = ok(
            client.get(base + "/feedback-status?attempt=2", headers=student_session)
        )
        return {
            k: result.get(k)
            for k in [
                "all_complete",
                "feedback_ready",
                "feedback_pending",
                "feedback_failed",
            ]
        }

    if mode == "teacher":
        assert res["feedback_status"] == "teacher_grading"
        assert not job and not student()
        assert status()["feedback_pending"] == 1
        ok(client.post(teacher + "teacher-grade", headers=t, params=params))
        assert status()["all_complete"]
        assert not finals()[0]["requires_teacher_review"]
        grades = ok(client.get(
            f"/api/ai-feedback/teacher/module/{mid}/released?student_id={sid}", headers=t
        ))
        assert grades[0]["teacher_grade"]["points_awarded"] == 0.5
        assert grades[0]["points_possible"] == 1
        preview_url = f"/api/ai-feedback/teacher/module/{mid}/student-preview?student_id={sid}"
        assert ok(client.get(preview_url, headers=t)) == ok(client.get(base + "/feedback", headers=student_session))
        assert client.get(preview_url, headers=student_session).status_code in (401, 403)
        out = student()[0]
        assert out["teacher_grade"]["feedback_text"] == "Teacher correction"
        assert out["teacher_grade"]["points_awarded"] == (0.5 if show else None)
        return
    assert job and job.is_final_attempt
    job.is_final_attempt = False  # Simulate older queued jobs.
    job.status = "processing"
    job.locked_at = datetime.utcnow()
    db.commit()
    service = worker.AIFeedbackService()
    service._analyze_mcq_answer = Mock(
        return_value=dict(
            correctness_score=100,
            is_correct=True,
            explanation="AI original",
            points_earned=1,
            points_possible=1,
            criterion_scores={},
        )
    )
    service.client = Mock()
    service.client.create_chat_completion.side_effect = RuntimeError("offline")
    monkeypatch.setattr(worker, "AIFeedbackService", lambda: service)
    worker._generate_feedback_for_job(db, job)
    db.refresh(job)
    assert job.status == "done", job.error_message
    if path == "early":
        assert not student() and not finals()
        ok(client.post(base + "/submit-test?attempt=2", headers=student_session))
    visible = student()
    teacherdata = ok(
        client.get(
            "/api/ai-feedback/teacher/module/" + mid + "/released?student_id=" + sid,
            headers=t,
        )
    )
    f = finals()[0]
    if mode == "review":
        assert not visible and not teacherdata
        assert client.get(
            "/api/ai-feedback/teacher/module/" + mid + "/unreleased",
            headers=student_session,
        ).status_code in (401, 403)
        assert client.post(
            "/api/ai-feedback/teacher/release/module/" + mid, headers=student_session
        ).status_code in (401, 403)
        assert f["requires_teacher_review"] and not f["released"]
        assert f["ai_feedback_explanation"] == "AI original"
        if path.startswith("key-"):
            assert not student()
            if path == "key-selected":
                ok(client.post(teacher + "review/release-selected", headers=t,
                               params={"module_id": mid, "student_id": sid},
                               json=[{"answer_id": str(ans.id)}]))
            elif path == "key-bulk":
                ok(client.post(teacher + "review/release-bulk", headers=t,
                               params=dict(module_id=mid, student_id=sid, teacher_id=teacher_user.id)))
            else:
                ok(client.post(teacher + "review/release", headers=t,
                               params=dict(answer_id=str(ans.id), teacher_id=teacher_user.id)))
            result = student()[0]
            assert result["explanation"] == "AI original"
            assert result["teacher_approved"] and result["answer_key"]
            assert result["score"] == (100 if show else None)
            learning = [item for item in ok(client.get(base + "/feedback", headers=student_session))
                        if item["attempt"] == 1]
            assert learning and all(not item["explanation"] for item in learning)
            for url in [
                f"/api/student/questions/{mcq_question.id}/feedback?attempt=2",
                f"/api/ai-feedback/{result['id']}",
                f"/api/ai-feedback/status/answer/{ans.id}",
            ]:
                payload = ok(client.get(url, headers=student_session))
                detail = payload.get("feedback", payload)
                assert detail["explanation"] == "AI original"
                assert detail["score"] == (100 if show else None)
            return
        if path == "selected":
            second = StudentAnswer(student_id=sid, module_id=test_module.id, question_id=short_question.id,
                                   answer={"text_response": "second"}, attempt=2)
            db.add(second)
            db.flush()
            db.add(AIFeedback(answer_id=second.id, generation_status="completed",
                              released=False, requires_teacher_review=True,
                              feedback_data={"explanation": "second draft"}))
            db.commit()
            def publish(items):
                return client.post(teacher + "review/release-selected", headers=t,
                                   params={"module_id": mid, "student_id": sid}, json=items)
            change = {"answer_id": str(ans.id), "points_awarded": 0, "feedback_text": "Corrected"}
            assert publish([]).status_code == 400
            assert publish([change, {"answer_id": str(second.id), "points_awarded": 9999}]).status_code == 400
            assert not student()
            assert ok(publish([change]))["released_count"] == 1
            assert len(student()) == 1
            assert student()[0]["score"] == 0
            assert student()[0]["criterion_scores"] is None
            assert not student()[0]["explanation"]
            for url in [
                f"/api/student/questions/{mcq_question.id}/feedback?attempt=2",
                f"/api/ai-feedback/{student()[0]['id']}",
                f"/api/ai-feedback/status/answer/{ans.id}",
            ]:
                payload = ok(client.get(url, headers=student_session))
                detail = payload.get("feedback", payload)
                assert detail["score"] == 0
                assert detail["criterion_scores"] is None
            assert publish([change]).status_code == 409
            ok(client.post(teacher + "teacher-grade", headers=t,
                           params={"answer_id": str(ans.id), "teacher_id": teacher_user.id},
                           json={"feedback_text": "Edited only"}))
            assert student()[0]["teacher_grade"]["feedback_text"] == "Edited only"
            assert student()[0]["teacher_grade"]["points_awarded"] == 0
            return
        if path in ("bulk", "approve"):
            if path == "bulk":
                first = (
                    db.query(StudentAnswer)
                    .filter_by(attempt=1, question_id=mcq_question.id)
                    .one()
                )
                held = AIFeedback(
                    answer_id=first.id,
                    generation_status="completed",
                    released=False,
                    requires_teacher_review=True,
                    feedback_data={"explanation": "learning"},
                )
                db.add(held)
                db.commit()
                ok(
                    client.post(
                        teacher + "review/release-bulk",
                        headers=t,
                        params=dict(
                            module_id=mid, student_id=sid, teacher_id=teacher_user.id
                        ),
                    )
                )
                db.refresh(held)
                assert not held.released
            else:
                ok(
                    client.post(
                        teacher + "review/release",
                        headers=t,
                        params=dict(answer_id=str(ans.id), teacher_id=teacher_user.id),
                    )
                )
            assert student()[0]["score"] == 100
            assert not finals()[0]["requires_teacher_review"]
            return
        assert client.post(
            teacher + "review/release", headers=student_session, params=params
        ).status_code in (401, 403)
        ok(client.post(teacher + "review/release", headers=t, params=params))
        assert not finals()[0]["requires_teacher_review"]
        out = student()[0]
        assert out["teacher_grade"]["feedback_text"] == "Teacher correction"
        assert out["teacher_grade"]["points_awarded"] == (0.5 if show else None)
    else:
        assert visible[0]["score"] == (100 if show else None)
        if path == "key":
            assert not visible[0]["explanation"] and visible[0]["answer_key"]
