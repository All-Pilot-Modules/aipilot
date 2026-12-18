"""Manually diagnose Resend or SMTP or send a template test (not a usable password reset).

Examples:
    python scripts/test_email.py --env-only --auth-only
    python scripts/test_email.py you@example.com --type reset
"""
import argparse
import os
from pathlib import Path
import smtplib
import ssl
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('to_email', nargs='?', help='Recipient for a template test email')
    parser.add_argument('--type', choices=['verify', 'welcome', 'reset', 'all'], default='verify')
    parser.add_argument('--username', default='Test User')
    parser.add_argument('--auth-only', action='store_true', help='Check the configured provider without sending email')
    parser.add_argument('--env-only', action='store_true', help='Use Backend/.env email settings, bypassing Infisical')
    args = parser.parse_args()
    if not args.auth_only and not args.to_email:
        parser.error('to_email is required unless --auth-only is used')

    if args.env_only:
        from dotenv import dotenv_values
        values = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
        for key in ('EMAIL_SERVICE', 'EMAIL_HOST', 'EMAIL_PORT', 'EMAIL_USERNAME', 'EMAIL_PASSWORD', 'EMAIL_FROM', 'EMAIL_FROM_NAME', 'FRONTEND_URL'):
            if values.get(key) is not None:
                os.environ[key] = values[key]
            else:
                os.environ.pop(key, None)
        # config.load_dotenv does not override these explicit empty values.
        for key in ('INFISICAL_CLIENT_ID', 'INFISICAL_CLIENT_SECRET', 'INFISICAL_PROJECT_ID'):
            os.environ[key] = ''

    from app.core.config import RESEND_API_KEY, EMAIL_HOST, EMAIL_PORT, EMAIL_USERNAME, EMAIL_PASSWORD, EMAIL_FROM
    print(f'Settings: {"Backend/.env only" if args.env_only else "application configuration"}')
    provider = 'Resend' if RESEND_API_KEY else 'SMTP'
    print(f'Provider: {provider}')
    print(f'From: {EMAIL_FROM}')
    if not EMAIL_FROM:
        print('FAILED: missing EMAIL_FROM')
        return 1
    if RESEND_API_KEY and args.auth_only:
        import httpx
        domain = EMAIL_FROM.rsplit('@', 1)[-1].lower()
        try:
            response = httpx.get('https://api.resend.com/domains',
                headers={'Authorization': f'Bearer {RESEND_API_KEY}'}, timeout=10)
            if not response.is_success:
                print(f'Domain check unavailable (HTTP {response.status_code}). Sending-only keys may lack read access.')
                return 1
            domains = response.json()['data']
            if any(d['name'].lower() == domain and d['status'] == 'verified' for d in domains):
                print('PASS: Resend authenticated and sender domain verified. No email sent.')
                return 0
            print('Sender domain not found among returned verified domains.')
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            print(f'FAILED: {type(exc).__name__}')
        return 1
    if not RESEND_API_KEY and (not EMAIL_USERNAME or not EMAIL_PASSWORD):
        print('FAILED: missing SMTP username or password')
        return 1

    if args.auth_only:
        stage = 'connect'
        try:
            if EMAIL_PORT == 465:
                server = smtplib.SMTP_SSL(EMAIL_HOST, EMAIL_PORT, timeout=15, context=ssl.create_default_context())
            else:
                server = smtplib.SMTP(EMAIL_HOST, EMAIL_PORT, timeout=15)
            with server:
                server.ehlo()
                if EMAIL_PORT != 465:
                    stage = 'starttls'
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                stage = 'authenticate'
                server.login(EMAIL_USERNAME, EMAIL_PASSWORD)
            print('PASS: SMTP authentication accepted. No email sent; no database changes.')
            return 0
        except Exception as exc:
            # SMTP authentication replies are useful diagnostics; redact credentials.
            reply = getattr(exc, 'smtp_error', b'')
            if isinstance(reply, bytes):
                reply = reply.decode(errors='replace')
            reply = str(reply).replace(EMAIL_PASSWORD, '[redacted]').replace(EMAIL_USERNAME, '[sender]')
            print(f'FAILED: stage={stage} error={type(exc).__name__} smtp_code={getattr(exc, "smtp_code", None)} reason={reply}')
            return 1

    from app.core.email import (generate_verification_code, generate_verification_token,
        send_verification_email, send_welcome_email, send_reset_password_email)
    print('Template test only: codes and links are not saved and cannot verify/reset an account.')
    results = {}
    if args.type in ('verify', 'all'):
        results['verify'] = send_verification_email(args.to_email, args.username, generate_verification_code(), generate_verification_token())
    if args.type in ('welcome', 'all'):
        results['welcome'] = send_welcome_email(args.to_email, args.username)
    if args.type in ('reset', 'all'):
        results['reset'] = send_reset_password_email(args.to_email, args.username, generate_verification_code(), generate_verification_token())
    for name, ok in results.items():
        print(f'{name}: {provider + " accepted" if ok else "FAILED"}')
    return 0 if all(results.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
