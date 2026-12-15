import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

_database_dir = tempfile.TemporaryDirectory()
os.environ["DB_FILE"] = os.path.join(_database_dir.name, "password-reset.db")

from app import app, send_password_reset_email
from db import get_db


class PasswordResetTestCase(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        self.mail_environment = patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://crai.example",
                "SMTP_HOST": "smtp.example",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "mailer@example.com",
                "SMTP_PASSWORD": "test-password",
                "SMTP_FROM_EMAIL": "no-reply@example.com",
            },
        )
        self.mail_environment.start()
        self.addCleanup(self.mail_environment.stop)

        conn = get_db()
        conn.execute("DELETE FROM password_reset_attempts")
        conn.execute("DELETE FROM password_reset_tokens")
        conn.execute("DELETE FROM users")
        conn.commit()
        conn.close()
        response = self.client.post(
            "/register",
            json={
                "full_name": "Reset User",
                "email": "reset@example.com",
                "student_id": "RESET-1",
                "course": "BSIT",
                "year_level": 1,
                "password": "OriginalPassword1!",
                "role": "learner",
            },
        )
        self.assertEqual(response.status_code, 201)

    def request_token(self, sender):
        response = self.client.post(
            "/password-reset/request", json={"email": "reset@example.com"}
        )
        self.assertEqual(response.status_code, 202)
        reset_url = sender.call_args.args[1]
        return parse_qs(urlsplit(reset_url).fragment)["reset_token"][0]

    def test_request_response_does_not_reveal_if_account_exists(self):
        with patch("app.send_password_reset_email") as send_email:
            known = self.client.post(
                "/password-reset/request", json={"email": "reset@example.com"}
            )
            unknown = self.client.post(
                "/password-reset/request", json={"email": "unknown@example.com"}
            )

        self.assertEqual(known.status_code, 202)
        self.assertEqual(unknown.status_code, 202)
        self.assertEqual(known.get_json(), unknown.get_json())
        self.assertEqual(send_email.call_count, 2)

        conn = get_db()
        token_count = conn.execute(
            "SELECT COUNT(*) FROM password_reset_tokens"
        ).fetchone()[0]
        conn.close()
        self.assertEqual(token_count, 1)

    def test_reset_token_changes_password_and_cannot_be_reused(self):
        with patch("app.send_password_reset_email") as send_email:
            token = self.request_token(send_email)

        response = self.client.post(
            "/password-reset/confirm",
            json={"token": token, "password": "NewPassword2!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.post(
                "/login",
                json={"email": "reset@example.com", "password": "NewPassword2!"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/login",
                json={"email": "reset@example.com", "password": "OriginalPassword1!"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/password-reset/confirm",
                json={"token": token, "password": "OtherPassword3!"},
            ).status_code,
            400,
        )

    def test_expired_reset_token_is_rejected(self):
        with patch("app.send_password_reset_email") as send_email:
            token = self.request_token(send_email)

        conn = get_db()
        conn.execute(
            "UPDATE password_reset_tokens SET expires_at = ?",
            ("2000-01-01T00:00:00+00:00",),
        )
        conn.commit()
        conn.close()

        response = self.client.post(
            "/password-reset/confirm",
            json={"token": token, "password": "NewPassword2!"},
        )
        self.assertEqual(response.status_code, 400)

    def test_reset_requests_are_rate_limited_per_email(self):
        with patch("app.send_password_reset_email") as send_email:
            for _ in range(3):
                response = self.client.post(
                    "/password-reset/request",
                    json={"email": "reset@example.com"},
                )
                self.assertEqual(response.status_code, 202)
            limited = self.client.post(
                "/password-reset/request",
                json={"email": "reset@example.com"},
            )

        self.assertEqual(limited.status_code, 429)
        self.assertEqual(send_email.call_count, 3)

    def test_request_reports_missing_email_configuration(self):
        with patch.dict(
            os.environ,
            {
                "SMTP_HOST": "",
                "SMTP_FROM_EMAIL": "",
                "PUBLIC_BASE_URL": "",
            },
        ):
            response = self.client.post(
                "/password-reset/request", json={"email": "reset@example.com"}
            )

        self.assertEqual(response.status_code, 503)

    def test_reset_email_uses_starttls_and_contains_the_link(self):
        reset_url = "https://crai.example/#reset_token=test-token"
        mail_config = {
            "host": "smtp.example",
            "port": 587,
            "username": "mailer@example.com",
            "password": "test-password",
            "from_email": "no-reply@example.com",
        }
        with patch("app.smtplib.SMTP") as smtp_factory:
            server = smtp_factory.return_value.__enter__.return_value
            server.send_message.return_value = {}
            send_password_reset_email(
                "reset@example.com", reset_url, mail_config
            )

        smtp_factory.assert_called_once_with("smtp.example", 587, timeout=10)
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("mailer@example.com", "test-password")
        message = server.send_message.call_args.args[0]
        self.assertEqual(message["To"], "reset@example.com")
        self.assertIn(reset_url, message.get_content())
