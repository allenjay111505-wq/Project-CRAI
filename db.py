import os
import re
import sqlite3
from datetime import date, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
configured_db_file = os.environ.get("DB_FILE", "").strip()
DB_FILE = (
    os.path.abspath(configured_db_file)
    if configured_db_file
    else os.path.join(BASE, "crai.db")
)
DB_ENGINE = os.environ.get("DB_ENGINE", "sqlite").strip().casefold()

if DB_ENGINE == "mysql":
    import pymysql
    from pymysql.err import MySQLError

    IntegrityError = pymysql.err.IntegrityError
    DatabaseError = MySQLError
elif DB_ENGINE == "sqlite":
    IntegrityError = sqlite3.IntegrityError
    DatabaseError = sqlite3.Error
else:
    raise RuntimeError("DB_ENGINE must be either 'sqlite' or 'mysql'")


class _MySQLRow:
    def __init__(self, row):
        self._keys = tuple(row.keys())
        self._values = row

    def __getitem__(self, key):
        if isinstance(key, int):
            key = self._keys[key]
        value = self._values[key]
        if isinstance(value, (date, datetime)):
            return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
        return value

    def __iter__(self):
        return (self[key] for key in self._keys)

    def __len__(self):
        return len(self._keys)

    def keys(self):
        return self._keys


class _MySQLCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    def fetchone(self):
        row = self._cursor.fetchone()
        return _MySQLRow(row) if row is not None else None

    def fetchall(self):
        return [_MySQLRow(row) for row in self._cursor.fetchall()]


class _MySQLConnection:
    def __init__(self, connection):
        self._connection = connection
        self._write_lock_held = False

    def execute(self, query, parameters=()):
        if query.strip().upper() == "BEGIN IMMEDIATE":
            lock_timeout = int(os.environ.get("MYSQL_WRITE_LOCK_TIMEOUT", "10"))
            lock_cursor = self._connection.cursor()
            lock_cursor.execute(
                "SELECT GET_LOCK(%s, %s)",
                ("crai_application_write_lock", lock_timeout),
            )
            if lock_cursor.fetchone()[0] != 1:
                raise TimeoutError("Timed out waiting for the MariaDB write lock")
            try:
                lock_cursor.execute("START TRANSACTION")
            except Exception:
                self._release_write_lock()
                raise
            self._write_lock_held = True
            return _MySQLCursor(lock_cursor)
        cursor = self._connection.cursor(pymysql.cursors.DictCursor)
        try:
            cursor.execute(_mysql_query(query), parameters)
        except pymysql.err.OperationalError as error:
            if error.args and error.args[0] == 4025:
                raise IntegrityError(*error.args) from error
            raise
        return _MySQLCursor(cursor)

    def executemany(self, query, parameters):
        cursor = self._connection.cursor(pymysql.cursors.DictCursor)
        try:
            cursor.executemany(_mysql_query(query), parameters)
        except pymysql.err.OperationalError as error:
            if error.args and error.args[0] == 4025:
                raise IntegrityError(*error.args) from error
            raise
        return _MySQLCursor(cursor)

    def commit(self):
        try:
            self._connection.commit()
        finally:
            self._release_write_lock()

    def rollback(self):
        try:
            self._connection.rollback()
        finally:
            self._release_write_lock()

    def close(self):
        self._connection.close()

    def _release_write_lock(self):
        if self._write_lock_held:
            cursor = self._connection.cursor()
            cursor.execute("SELECT RELEASE_LOCK(%s)", ("crai_application_write_lock",))
            self._write_lock_held = False


def _mysql_query(query):
    query = re.sub(r"^\s*BEGIN\s+IMMEDIATE\s*$", "START TRANSACTION", query, flags=re.IGNORECASE)
    query = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT IGNORE INTO", query, flags=re.IGNORECASE)
    if re.search(r"\bON\s+CONFLICT\s*\([^)]*\)\s+DO\s+NOTHING", query, re.IGNORECASE):
        query = re.sub(r"\bINSERT\s+INTO\b", "INSERT IGNORE INTO", query, count=1, flags=re.IGNORECASE)
        query = re.sub(r"\s+ON\s+CONFLICT\s*\([^)]*\)\s+DO\s+NOTHING", "", query, flags=re.IGNORECASE)
    else:
        query = re.sub(
            r"\bON\s+CONFLICT\s*\([^)]*\)\s+DO\s+UPDATE\s+SET",
            "ON DUPLICATE KEY UPDATE",
            query,
            flags=re.IGNORECASE,
        )
        query = re.sub(r"\bexcluded\.([A-Za-z_][A-Za-z0-9_]*)", r"VALUES(\1)", query, flags=re.IGNORECASE)
    query = re.sub(
        r"strftime\('%Y-%m-%d %H:%M:%f',\s*'now'\)",
        "CURRENT_TIMESTAMP(3)",
        query,
        flags=re.IGNORECASE,
    )
    query = re.sub(r"\s+COLLATE\s+NOCASE\b", "", query, flags=re.IGNORECASE)
    return query.replace("?", "%s")


def get_db():
    if DB_ENGINE == "mysql":
        return _MySQLConnection(
            pymysql.connect(
                host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
                port=int(os.environ.get("MYSQL_PORT", "3306")),
                user=os.environ.get("MYSQL_USER", "root"),
                password=os.environ.get("MYSQL_PASSWORD", ""),
                database=os.environ.get("MYSQL_DATABASE", "crai_mariadb"),
                charset="utf8mb4",
                autocommit=False,
            )
        )
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    if DB_ENGINE == "mysql":
        conn = get_db()
        try:
            with open(os.path.join(BASE, "schema.mysql.sql"), encoding="utf-8") as schema_file:
                for statement in schema_file.read().split(";"):
                    if statement.strip():
                        conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        return
    conn = get_db()
    with open(os.path.join(BASE, "schema.sql"), encoding="utf-8") as f:
        conn.executescript(f.read())
    message_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()
    }
    if "image_data" not in message_columns:
        conn.execute("ALTER TABLE messages ADD COLUMN image_data BLOB")
    if "image_mime_type" not in message_columns:
        conn.execute("ALTER TABLE messages ADD COLUMN image_mime_type TEXT")
    session_request_columns = {
        row["name"]: row for row in conn.execute("PRAGMA table_info(session_requests)").fetchall()
    }
    scheduled_for_column = session_request_columns.get("scheduled_for")
    if scheduled_for_column and scheduled_for_column["notnull"]:
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """CREATE TABLE session_requests_new (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                   learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                   requested_subject_id INTEGER REFERENCES subjects(id) ON DELETE SET NULL,
                   scheduled_for TEXT,
                   timezone_offset_minutes INTEGER,
                   note TEXT NOT NULL DEFAULT '',
                   status TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled')),
                   created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                   updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                   CHECK (tutor_id != learner_id)
                )"""
            )
            conn.execute(
                """INSERT INTO session_requests_new
                   (id, tutor_id, learner_id, requested_subject_id, scheduled_for, timezone_offset_minutes, note, status, created_at, updated_at)
                   SELECT id, tutor_id, learner_id, NULL, scheduled_for, NULL, note, status, created_at, updated_at
                   FROM session_requests"""
            )
            conn.execute("DROP TABLE session_requests")
            conn.execute("ALTER TABLE session_requests_new RENAME TO session_requests")
            conn.execute(
                """CREATE UNIQUE INDEX idx_session_requests_pending_time
                   ON session_requests (tutor_id, learner_id, scheduled_for)
                   WHERE status = 'pending'"""
            )
            conn.execute(
                """CREATE INDEX idx_session_requests_tutor_status
                   ON session_requests (tutor_id, status, created_at)"""
            )
            conn.execute(
                """CREATE INDEX idx_session_requests_learner_status
                   ON session_requests (learner_id, status, created_at)"""
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    session_request_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(session_requests)").fetchall()
    }
    if "requested_subject_id" not in session_request_columns:
        conn.execute(
            """ALTER TABLE session_requests ADD COLUMN requested_subject_id INTEGER
               REFERENCES subjects(id) ON DELETE SET NULL"""
        )
    if "timezone_offset_minutes" not in session_request_columns:
        conn.execute(
            "ALTER TABLE session_requests ADD COLUMN timezone_offset_minutes INTEGER"
        )
    quiz_attempt_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(quiz_attempts)").fetchall()
    }
    if "ai_grading_consent" not in quiz_attempt_columns:
        conn.execute(
            "ALTER TABLE quiz_attempts ADD COLUMN ai_grading_consent INTEGER NOT NULL DEFAULT 0"
        )
    if "grading_method" not in quiz_attempt_columns:
        conn.execute(
            "ALTER TABLE quiz_attempts ADD COLUMN grading_method TEXT NOT NULL DEFAULT 'answer_key'"
        )
    user_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()
    }
    if "profile_photo" not in user_columns:
        conn.execute("ALTER TABLE users ADD COLUMN profile_photo TEXT")
    if "phone_number" not in user_columns:
        conn.execute("ALTER TABLE users ADD COLUMN phone_number TEXT")
    if "sms_notifications_enabled" not in user_columns:
        conn.execute(
            "ALTER TABLE users ADD COLUMN sms_notifications_enabled INTEGER NOT NULL DEFAULT 0"
        )
    availability_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(availability)").fetchall()
    }
    if "subject_id" not in availability_columns:
        conn.execute(
            """ALTER TABLE availability ADD COLUMN subject_id INTEGER
               REFERENCES subjects(id) ON DELETE SET NULL"""
        )
        conn.execute(
            """UPDATE availability
               SET subject_id = (
                   SELECT MIN(tutor_subjects.subject_id)
                   FROM tutor_subjects
                   WHERE tutor_subjects.tutor_id = availability.tutor_id
               )
               WHERE (
                   SELECT COUNT(*)
                   FROM tutor_subjects
                   WHERE tutor_subjects.tutor_id = availability.tutor_id
               ) = 1"""
        )
    conn.commit()
    conn.close()
