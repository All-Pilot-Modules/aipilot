from app.models.ai_feedback import AIFeedback
from app.core.auth import create_student_token
from unittest.mock import patch
import json


def test_discussion_uses_saved_context(client, db_session, student_answer_text, student_session):
    fb = AIFeedback(answer_id=student_answer_text.id, released=True, score=25, points_earned=0.25, points_possible=1, feedback_data={'explanation':'Review the product rule', 'strengths':['Clear notation'], 'weaknesses':['Missing a term'], 'improvement_hint':'Differentiate both factors', 'concept_explanation':'Product rule'})
    db_session.add(fb)
    db_session.flush()
    with patch('app.api.routes.chat.get_chatbot_response', return_value={'response':'Let us review your reasoning.'}) as ai:
        response = client.post(f'/api/chat/feedback/{fb.id}/discuss', headers=student_session)
    assert response.status_code == 200, response.text
    context = json.loads(ai.call_args.kwargs['student_question'].split('\n\n', 1)[1])
    assert context['answer'] == student_answer_text.answer
    assert context['attempt'] == student_answer_text.attempt
    assert context['question']
    assert context['score'] == 25
    assert context['feedback'] == fb.feedback_data
    with patch('app.api.routes.chat.get_chatbot_response', return_value={'response':'Let us take the next step.'}) as follow_up:
        continued = client.post(f"/api/chat/conversations/{response.json()['conversation_id']}/message",
            headers=student_session, json={'message':'Explain the missing term.'})
    assert continued.status_code == 200
    assert any('Review the product rule' in msg.content for msg in follow_up.call_args.kwargs['conversation_history'])
    assert response.json()['assistant_message']['content'] == 'Let us review your reasoning.'
    with patch('app.api.routes.chat.get_chatbot_response') as reopened_ai:
        reopened = client.post(f'/api/chat/feedback/{fb.id}/discuss', headers=student_session)
    assert reopened.status_code == 200
    assert reopened.json()['conversation_id'] == response.json()['conversation_id']
    reopened_ai.assert_not_called()
    history = client.get(f"/api/chat/conversations/{response.json()['conversation_id']}", headers=student_session)
    assert len(history.json()['messages']) == 4
    assert history.json()['messages'][-1]['content'] == 'Let us take the next step.'

    # Discussions created before feedback IDs were added are reusable as well.
    from app.models.chat_message import ChatMessage
    first = db_session.query(ChatMessage).filter(ChatMessage.role == 'student').first()
    legacy = json.loads(first.content.split('\n\n', 1)[1])
    legacy.pop('feedback_id')
    first.content = first.content.split('\n\n', 1)[0] + '\n\n' + json.dumps(legacy)
    db_session.flush()
    with patch('app.api.routes.chat.get_chatbot_response') as legacy_ai:
        reopened = client.post(f'/api/chat/feedback/{fb.id}/discuss', headers=student_session)
    assert reopened.json()['conversation_id'] == response.json()['conversation_id']
    legacy_ai.assert_not_called()
    fb.released = False
    db_session.flush()
    assert client.post(f'/api/chat/feedback/{fb.id}/discuss', headers=student_session).status_code == 404


def test_completed_discussion_does_not_block_another_question(client, db_session, student_answer_text, student_session):
    from app.models.question import Question
    from app.models.student_answer import StudentAnswer

    question = Question(module_id=student_answer_text.module_id, type='short', text='Explain the chain rule.')
    db_session.add(question)
    db_session.flush()
    answer = StudentAnswer(
        student_id=student_answer_text.student_id, module_id=student_answer_text.module_id,
        question_id=question.id, answer={'text': 'Differentiate the outer function.'},
        attempt=student_answer_text.attempt,
    )
    db_session.add(answer)
    db_session.flush()
    feedbacks = [AIFeedback(answer_id=item.id, released=True, generation_status='completed',
                           feedback_data={'explanation': explanation})
                 for item, explanation in [(student_answer_text, 'Review the product rule'),
                                            (answer, 'Review the inner derivative')]]
    db_session.add_all(feedbacks)
    db_session.flush()
    with patch('app.api.routes.chat.get_chatbot_response', side_effect=[
        {'response': 'First question discussion'}, {'response': 'Second question discussion'},
    ]) as ai:
        first = client.post(f'/api/chat/feedback/{feedbacks[0].id}/discuss', headers=student_session)
        second = client.post(f'/api/chat/feedback/{feedbacks[1].id}/discuss', headers=student_session)
        reopened = client.post(f'/api/chat/feedback/{feedbacks[0].id}/discuss', headers=student_session)
    assert first.status_code == second.status_code == reopened.status_code == 200
    assert first.json()['conversation_id'] != second.json()['conversation_id']
    assert reopened.json()['conversation_id'] == first.json()['conversation_id']
    assert second.json()['assistant_message']['content'] == 'Second question discussion'
    assert ai.call_count == 2
    second_context = json.loads(ai.call_args_list[1].kwargs['student_question'].split('\n\n', 1)[1])
    assert second_context['question'] == question.text
    assert second_context['feedback_id'] == str(feedbacks[1].id)


def test_discussion_rejects_other_student(client, db_session, student_answer_text):
    fb = AIFeedback(answer_id=student_answer_text.id, released=True)
    db_session.add(fb)
    db_session.flush()
    token = create_student_token('someone-else', student_answer_text.module_id)
    assert client.post(f'/api/chat/feedback/{fb.id}/discuss', headers={'Authorization':f'Bearer {token}'}).status_code == 404


def test_discussion_waits_for_real_feedback(client, db_session, student_answer_text, student_session):
    fb = AIFeedback(answer_id=student_answer_text.id, released=True, generation_status='pending')
    db_session.add(fb)
    db_session.flush()
    url = f'/api/chat/feedback/{fb.id}/discuss'
    assert client.post(url, headers=student_session).status_code == 409
    fb.generation_status = 'completed'
    fb.feedback_data = {'fallback': True, 'explanation': 'Temporarily unavailable'}
    db_session.flush()
    assert client.post(url, headers=student_session).status_code == 409


def test_long_discussion_retains_original_feedback_context():
    from types import SimpleNamespace
    from app.services.chatbot import get_chatbot_response
    first = SimpleNamespace(role='student', content='Help me understand this feedback and improve my answer.\n\n{"feedback":{"explanation":"Product rule"}}')
    history = [first] + [SimpleNamespace(role='assistant' if i % 2 == 0 else 'student', content=f'Turn {i}') for i in range(12)]
    from unittest.mock import MagicMock
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        name='Calculus', assignment_config={}, ai_config={}, chatbot_instructions=None)
    completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='Continue the product rule.'))])
    with patch('app.services.chatbot.get_context_for_feedback', return_value={'has_context':False}), \
         patch('app.services.chatbot._chatbot_client.create_chat_completion', return_value=completion) as ai:
        get_chatbot_response(db, 'module', 'Explain again', history, 'student')
    messages = ai.call_args.kwargs['messages']
    assert 'CURRENT TEACHER ANSWER POLICY: HINTS ONLY' in messages[0]['content']
    assert messages[1]['content'] == first.content
    assert sum(item['content'] == first.content for item in messages) == 1
    assert messages[-2]['content'] == 'Turn 11'


def test_discuss_approved_final_preserves_key_only_learning_policy(
    client, db_session, test_module, student_answer_text, student_session
):
    test_module.assignment_config = {"features": {"multiple_attempts": {"max_attempts": 2}}}
    test_module.ai_config = {"grading": {
        "show_explanation_to_student": False, "show_correct_answer_to_student": True,
        "show_hints_to_student": False, "show_score_to_student": False,
        "require_teacher_approval": True, "final_attempt_mode": "learn",
    }}
    feedback = AIFeedback(
        answer_id=student_answer_text.id, generation_status="completed", released=True,
        score=25, points_earned=0.25, points_possible=1,
        feedback_data={"explanation": "Review the product rule", "strengths": ["Private"],
                       "improvement_hint": "Private", "teacher_approved": True},
    )
    db_session.add(feedback)
    db_session.flush()
    url = f"/api/chat/feedback/{feedback.id}/discuss"
    assert client.post(url, headers=student_session).status_code == 403
    student_answer_text.attempt = 2
    db_session.flush()
    with patch("app.api.routes.chat.get_chatbot_response", return_value={"response": "Let's review."}) as ai:
        response = client.post(url, headers=student_session)
    assert response.status_code == 200, response.text
    context = json.loads(ai.call_args.kwargs["student_question"].split("\n\n", 1)[1])
    assert context["feedback"]["explanation"] == "Review the product rule"
    assert context["feedback"]["improvement_hint"] is None
    assert context["feedback"]["strengths"] is None
    assert context["score"] is None
