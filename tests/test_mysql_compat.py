import unittest
from datetime import datetime

from db import _MySQLRow, _mysql_query


class MySQLCompatibilityTestCase(unittest.TestCase):
    def test_translates_sqlite_insert_and_upsert_syntax(self):
        self.assertEqual(
            _mysql_query(
                "INSERT OR IGNORE INTO tutor_subjects (tutor_id) VALUES (?)"
            ),
            "INSERT IGNORE INTO tutor_subjects (tutor_id) VALUES (%s)",
        )
        self.assertEqual(
            _mysql_query(
                """INSERT INTO tutor_rates (tutor_id, rate_per_hour) VALUES (?, ?)
                   ON CONFLICT(tutor_id) DO UPDATE SET rate_per_hour = excluded.rate_per_hour"""
            ),
            """INSERT INTO tutor_rates (tutor_id, rate_per_hour) VALUES (%s, %s)
                   ON DUPLICATE KEY UPDATE rate_per_hour = VALUES(rate_per_hour)""",
        )

    def test_translates_collation_and_current_timestamp_expression(self):
        self.assertEqual(
            _mysql_query(
                """SELECT strftime('%Y-%m-%d %H:%M:%f', 'now')
                   WHERE subject_name = ? COLLATE NOCASE"""
            ),
            """SELECT CURRENT_TIMESTAMP(3)
                   WHERE subject_name = %s""",
        )

    def test_row_supports_sqlite_style_positional_and_named_access(self):
        value = datetime(2026, 12, 6, 9, 30)
        row = _MySQLRow({"sent_at": value, "content": "hello"})

        self.assertEqual(row["sent_at"], "2026-12-06 09:30:00")
        self.assertEqual(row[1], "hello")
        self.assertEqual(tuple(row), ("2026-12-06 09:30:00", "hello"))
        self.assertEqual(dict(row), {"sent_at": "2026-12-06 09:30:00", "content": "hello"})


if __name__ == "__main__":
    unittest.main()
