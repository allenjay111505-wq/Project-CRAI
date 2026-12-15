import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

_database_dir = tempfile.TemporaryDirectory()
os.environ["DB_FILE"] = os.path.join(_database_dir.name, "test.db")

from app import app
from db import get_db
from tutor_evaluations import EVALUATION_CATEGORIES


class TutorEvaluationTestCase(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.learner = app.test_client()
        self.tutor = app.test_client()
        conn = get_db()
        conn.execute("DELETE FROM tutor_evaluation_responses")
        conn.execute("DELETE FROM tutor_evaluations")
        conn.execute("DELETE FROM session_requests")
        conn.execute("DELETE FROM availability")
        conn.execute("DELETE FROM tutor_subjects")
        conn.execute("DELETE FROM tutor_rates")
        conn.execute("DELETE FROM users")
        conn.commit()
        tutor_id = conn.execute(
            """INSERT INTO users
               (full_name, email, student_id, course, year_level, password_hash, role)
               VALUES ('Tutor', 'tutor@example.com', 'T-1', 'BSCS', 1, 'hash', 'tutor')"""
        ).lastrowid
        learner_id = conn.execute(
            """INSERT INTO users
               (full_name, email, student_id, course, year_level, password_hash, role)
               VALUES ('Learner', 'learner@example.com', 'L-1', 'BSCS', 1, 'hash', 'learner')"""
        ).lastrowid
        self.request_id = conn.execute(
            """INSERT INTO session_requests
               (tutor_id, learner_id, scheduled_for, timezone_offset_minutes, status)
               VALUES (?, ?, ?, 0, 'accepted')""",
            (
                tutor_id,
                learner_id,
                (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(timespec="minutes"),
            ),
        ).lastrowid
        conn.commit()
        conn.close()
        with self.learner.session_transaction() as session:
            session["uid"] = learner_id
        with self.tutor.session_transaction() as session:
            session["uid"] = tutor_id

    def test_accepted_session_evaluation_is_available_before_scheduled_time(self):
        response = self.learner.get(
            f"/api/session-requests/{self.request_id}/evaluation"
        )
        self.assertEqual(response.status_code, 200)
        evaluation = response.get_json()
        self.assertTrue(evaluation["eligible"])
        self.assertFalse(evaluation["submitted"])
        self.assertEqual(len(evaluation["categories"]), len(EVALUATION_CATEGORIES))

    def test_tutor_dashboard_includes_aggregate_effectiveness(self):
        response = self.tutor.get("/dashboard")
        self.assertEqual(response.status_code, 200)
        summary = response.get_json()["effectiveness"]
        self.assertEqual(summary["evaluation_count"], 0)
        self.assertIsNone(summary["overall_percent"])
        self.assertEqual(len(summary["categories"]), len(EVALUATION_CATEGORIES))

    def test_learner_can_submit_evaluation_before_scheduled_time(self):
        ratings = {
            f"{category['key']}_{index}": 5
            for category in EVALUATION_CATEGORIES
            for index in range(1, len(category["questions"]) + 1)
        }
        response = self.learner.post(
            f"/api/session-requests/{self.request_id}/evaluation",
            json={"ratings": ratings},
        )
        self.assertEqual(response.status_code, 201)
        summary = self.tutor.get("/dashboard").get_json()["effectiveness"]
        self.assertEqual(summary["evaluation_count"], 1)
        self.assertEqual(summary["overall_percent"], 100)
        self.assertTrue(
            self.learner.get(
                f"/api/session-requests/{self.request_id}/evaluation"
            ).get_json()["submitted"]
        )

    def test_only_the_learner_in_the_session_can_view_evaluation(self):
        response = self.tutor.get(
            f"/api/session-requests/{self.request_id}/evaluation"
        )
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
