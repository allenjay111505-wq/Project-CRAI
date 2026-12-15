import os
import re
import sys

import pymysql
from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))
TABLES = (
    "users",
    "subjects",
    "tutor_subjects",
    "availability",
    "tutor_rates",
    "conversations",
    "push_subscriptions",
    "session_requests",
    "messages",
    "tutor_evaluations",
    "tutor_evaluation_responses",
    "call_messages",
    "learning_resources",
    "quizzes",
    "quiz_questions",
    "quiz_assignments",
    "quiz_attempts",
    "quiz_focus_events",
    "session_quiz_runs",
    "password_reset_tokens",
    "password_reset_attempts",
)


def _database_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError(f"Invalid MariaDB database name: {name!r}")
    return name


def _connect(database=None):
    options = {
        "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("MYSQL_PORT", "3306")),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
        "charset": "utf8mb4",
        "autocommit": False,
    }
    if database:
        options["database"] = database
    return pymysql.connect(**options)


def _table_names(connection):
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES")
        return {row[0] for row in cursor.fetchall()}


def migrate():
    source_name = _database_name(os.environ.get("MYSQL_SOURCE_DATABASE", "crai_local"))
    target_name = _database_name(
        os.environ.get("MYSQL_TARGET_DATABASE", "crai_mariadb")
    )
    if source_name == target_name:
        raise ValueError("MYSQL_SOURCE_DATABASE and MYSQL_DATABASE must be different")

    source = _connect(source_name)
    target_server = _connect()
    target = None
    try:
        missing_tables = set(TABLES) - _table_names(source)
        if missing_tables:
            raise RuntimeError(
                "The source database is missing tables: "
                + ", ".join(sorted(missing_tables))
            )

        with target_server.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{target_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        target_server.commit()

        target = _connect(target_name)
        existing_tables = _table_names(target)
        if existing_tables:
            raise RuntimeError(
                f"Target database {target_name!r} is not empty; refusing to overwrite it"
            )

        with open(os.path.join(BASE, "schema.mysql.sql"), encoding="utf-8") as schema_file:
            statements = [part.strip() for part in schema_file.read().split(";") if part.strip()]
        with target.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)

        with target.cursor() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in TABLES:
                with source.cursor() as source_cursor:
                    source_cursor.execute(f"SELECT * FROM `{table}`")
                    columns = [column[0] for column in source_cursor.description]
                    rows = source_cursor.fetchall()
                if rows:
                    column_list = ", ".join(f"`{column}`" for column in columns)
                    placeholders = ", ".join(["%s"] * len(columns))
                    cursor.executemany(
                        f"INSERT INTO `{table}` ({column_list}) VALUES ({placeholders})",
                        rows,
                    )
                print(f"{table}: copied {len(rows)} rows")
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        target.commit()

        for table in TABLES:
            with source.cursor() as source_cursor:
                source_cursor.execute(f"SELECT COUNT(*) FROM `{table}`")
                source_count = source_cursor.fetchone()[0]
            with target.cursor() as target_cursor:
                target_cursor.execute(f"SELECT COUNT(*) FROM `{table}`")
                target_count = target_cursor.fetchone()[0]
            if source_count != target_count:
                raise RuntimeError(
                    f"Row-count mismatch for {table}: "
                    f"source={source_count}, target={target_count}"
                )
        print(f"Migration complete: {source_name} -> {target_name}")
    except Exception:
        if target:
            target.rollback()
        raise
    finally:
        if target:
            target.close()
        target_server.close()
        source.close()


if __name__ == "__main__":
    try:
        migrate()
    except Exception as error:
        print(f"MariaDB migration failed: {error}", file=sys.stderr)
        sys.exit(1)
