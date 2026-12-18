from unittest.mock import Mock

import httpx
import pytest

from app.core import email


@pytest.fixture
def resend(monkeypatch):
    monkeypatch.setattr(email, "RESEND_API_KEY", "private-test-key")
    monkeypatch.setattr(email, "EMAIL_FROM", "sender@example.test")
    monkeypatch.setattr(email, "EMAIL_FROM_NAME", "AI Pilot")
    monkeypatch.setattr(email, "EMAIL_USERNAME", None)
    monkeypatch.setattr(email, "EMAIL_PASSWORD", None)
    post = Mock(return_value=httpx.Response(200, json={"id": "accepted"}))
    monkeypatch.setattr(email.httpx, "post", post)
    return post


@pytest.mark.parametrize("kind", ["verification", "welcome", "reset_password"])
def test_resend_templates(resend, kind):
    args = [] if kind == "welcome" else ["123456", "test-token"]
    assert getattr(email, f"send_{kind}_email")("student@example.test", "Student", *args)
    resend.assert_called_once()
    assert resend.call_args.args == ("https://api.resend.com/emails",)
    request = resend.call_args.kwargs
    assert request["headers"]["Authorization"] == "Bearer private-test-key"
    body = request["json"]
    assert body["from"] == "AI Pilot <sender@example.test>"
    assert body["to"] == ["student@example.test"]
    assert body["subject"] and body["html"] and body["text"]
    for value in args:
        assert value in body["text"] and value in body["html"]


@pytest.mark.parametrize("status", [403, 429, 500, 200, None])
def test_failure_is_safe_and_does_not_retry_smtp(resend, status, caplog, monkeypatch):
    smtp = Mock()
    monkeypatch.setattr(email.smtplib, "SMTP", smtp)
    monkeypatch.setattr(email, "EMAIL_USERNAME", "sender@example.test")
    monkeypatch.setattr(email, "EMAIL_PASSWORD", "smtp-pass")
    if status:
        resend.return_value = httpx.Response(status, json={"message": "secret-code"})
    else:
        resend.side_effect = httpx.ReadTimeout("secret-token")
    assert not email.send_verification_email("student@example.test", "User", "secret-code", "secret-token")
    smtp.assert_not_called()
    assert all(v not in caplog.text for v in ("private-test-key", "secret-code", "secret-token", "student@example.test"))
