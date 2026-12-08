"""Password-reset delivery failures must be observable without logging secrets."""
import smtplib
from unittest.mock import MagicMock
import pytest
from app.api.routes import auth
from app.core import email


def test_smtp_failure_does_not_report_success(client, student_user, monkeypatch):
    monkeypatch.setattr(auth, 'send_reset_password_email', lambda **kwargs: False)
    response = client.post('/api/auth/password-reset/request', json={'email': student_user.email})
    assert response.status_code == 503
    assert 'could not be sent' in response.json()['detail']


def test_unknown_account_keeps_generic_response(client, monkeypatch):
    send = MagicMock()
    monkeypatch.setattr(auth, 'send_reset_password_email', send)
    response = client.post('/api/auth/password-reset/request', json={'email': 'missing@example.test'})
    assert response.status_code == 200
    assert 'If an account exists' in response.json()['message']
    send.assert_not_called()


@pytest.mark.parametrize('failure,stage,status', [
    (smtplib.SMTPAuthenticationError(535, b'5.7.139 Authentication unsuccessful'), 'authenticate', '535'),
    (smtplib.SMTPRecipientsRefused({'student@example.test': (550, b'5.1.1 rejected')}), 'send', '550'),
    (TimeoutError('timed out'), 'send', 'None'),
])
def test_safe_smtp_diagnostics(monkeypatch, caplog, failure, stage, status):
    monkeypatch.setattr(email, 'EMAIL_USERNAME', 'sender@example.test')
    monkeypatch.setattr(email, 'EMAIL_PASSWORD', 'private-password')
    monkeypatch.setattr(email, 'EMAIL_PORT', 587)
    transport = MagicMock()
    server = transport.return_value.__enter__.return_value
    getattr(server, 'login' if stage == 'authenticate' else 'send_message').side_effect = failure
    monkeypatch.setattr(email.smtplib, 'SMTP', transport)
    assert email.send_reset_password_email('student@example.test', 'Student', 'secret-code', 'secret-token') is False
    assert f'stage={stage}' in caplog.text
    assert f'smtp_code={status}' in caplog.text
    assert all(secret not in caplog.text for secret in ['secret-code', 'secret-token', 'private-password', 'student@example.test'])
    assert transport.call_args.kwargs['timeout'] == 10


@pytest.mark.parametrize('port,method', [(587, 'SMTP'), (465, 'SMTP_SSL')])
def test_successful_smtp_submission(monkeypatch, port, method):
    monkeypatch.setattr(email, 'EMAIL_USERNAME', 'sender@example.test')
    monkeypatch.setattr(email, 'EMAIL_PASSWORD', 'private-password')
    monkeypatch.setattr(email, 'EMAIL_PORT', port)
    transport = MagicMock()
    monkeypatch.setattr(email.smtplib, method, transport)
    assert email.send_reset_password_email('student@example.test', 'Student', 'secret-code', 'secret-token') is True
    transport.return_value.__enter__.return_value.send_message.assert_called_once()
