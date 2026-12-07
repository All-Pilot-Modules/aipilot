"""Regressions for the live Autism Module grading incident."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
import json
import pytest
from app.models.ai_feedback import AIFeedback
from app.services import ai_feedback as service
from app.utils.answer_hash import compute_answer_hash
from app.config.feedback_templates import get_template


def configure(monkeypatch):
    rubric = deepcopy(get_template('default')['config'])
    monkeypatch.setattr(service, 'get_module_rubric', lambda *a: rubric)
    monkeypatch.setattr(service, 'get_context_for_feedback', lambda **kw: {'has_context': False})
    return rubric


def test_changed_draft_is_regraded_and_exact_input_hash_is_saved(db_session, student_answer_text, monkeypatch):
    configure(monkeypatch)
    answer = student_answer_text
    old = {'text_response': 'Two'}
    new = {'text_response': 'Two complete characteristics and four examples.'}
    answer.answer = new
    fb = AIFeedback(answer_id=answer.id, generation_status='completed',
        feedback_data={'explanation':'Old incomplete answer'}, content_hash=compute_answer_hash(old))
    db_session.add(fb); db_session.commit()
    engine = service.AIFeedbackService()
    seen=[]
    def grade(**kw):
        seen.append(kw['student_answer'])
        # Simulate a concurrent edit becoming visible before persistence.
        answer.answer = {'text_response':'Another revision'}
        db_session.commit()
        return {'explanation':'Fresh evaluation','is_correct':True,'correctness_score':90,
            'points_earned':9,'points_possible':10,'criterion_scores':{}}
    monkeypatch.setattr(engine,'_analyze_text_answer',grade)
    engine.generate_instant_feedback(db_session,answer,str(answer.question_id),str(answer.module_id))
    db_session.refresh(fb)
    assert seen == [new['text_response']]
    assert fb.feedback_data['explanation']=='Fresh evaluation'
    assert fb.content_hash == compute_answer_hash(new)
    assert fb.content_hash != compute_answer_hash(answer.answer)


def test_unchanged_completed_answer_is_reused(db_session,student_answer_text,monkeypatch):
    answer=student_answer_text
    fb=AIFeedback(answer_id=answer.id,generation_status='completed',
        feedback_data={'explanation':'Same input'},content_hash=compute_answer_hash(answer.answer))
    db_session.add(fb);db_session.commit()
    engine=service.AIFeedbackService()
    grade=MagicMock(side_effect=AssertionError('must not call model'))
    monkeypatch.setattr(engine,'_analyze_text_answer',grade)
    engine.generate_instant_feedback(db_session,answer,str(answer.question_id),str(answer.module_id))
    grade.assert_not_called()


@pytest.mark.parametrize('reference,expected', [('Reference',.5),('',None)])
def test_text_score_ignores_model_total_and_preserves_unscored(reference,expected,monkeypatch):
    rubric=configure(monkeypatch)
    payload={'criterion_scores':{k:{'score':5 if k=='clarity' else 0,'out_of':v['weight']} for k,v in rubric['grading_criteria'].items()},'total_percentage':1.25,'is_correct':True}
    client=MagicMock()
    client.create_chat_completion.return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    engine=service.AIFeedbackService();engine.client=client
    q=SimpleNamespace(correct_answer=reference,type='long',text='Question',id='q',points=10)
    result=engine._analyze_text_answer('Answer',q,'fake',rubric)
    assert result['points_earned']==expected
    assert result['correctness_score']==(5 if reference else None)
