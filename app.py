import base64
import hashlib
import hmac
from html import escape
import io
import json
import math
import os
import re
import secrets
import smtplib
import ssl
from threading import Thread
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, jsonify, make_response, request, send_file, session
from flask_sock import Sock
from werkzeug.security import check_password_hash, generate_password_hash

from db import DB_ENGINE, DatabaseError, IntegrityError, get_db, init_db
from call_realtime import add_call_client, remove_call_client, send_call_signal
from notifications import push_configuration, send_push_to_user, send_sms_to_user
from quizzes import quizzes_bp
from realtime import add_client, remove_client, send_to_user
from resource_library import resource_library_bp
from session_requests import session_requests_bp
from tutor_evaluations import effectiveness_summary, tutor_evaluations_bp

app = Flask(__name__, static_folder="public", static_url_path="")
APP_ENV = os.environ.get("APP_ENV", "development").strip().casefold()
secret_key = os.environ.get("SECRET_KEY")
if secret_key:
    secret_key = secret_key.strip()
if not secret_key:
    if APP_ENV == "production":
        raise RuntimeError("SECRET_KEY must be configured when APP_ENV=production")
    app.logger.warning("Using the development SECRET_KEY; configure SECRET_KEY before deployment.")
    secret_key = "dev-secret-change-me"
resource_storage_dir = os.environ.get("RESOURCE_STORAGE_DIR", "").strip()
if resource_storage_dir:
    resource_storage_dir = os.path.abspath(resource_storage_dir)
elif APP_ENV == "production":
    raise RuntimeError(
        "RESOURCE_STORAGE_DIR must point to persistent storage when APP_ENV=production"
    )
else:
    resource_storage_dir = os.path.join(os.path.dirname(__file__), "uploads", "resources")
profile_photo_dir = os.environ.get("PROFILE_PHOTO_DIR", "").strip()
if profile_photo_dir:
    profile_photo_dir = os.path.abspath(profile_photo_dir)
elif APP_ENV == "production":
    profile_photo_dir = os.path.join(resource_storage_dir, "profile_photos")
else:
    profile_photo_dir = os.path.join(
        os.path.dirname(__file__), "uploads", "profile_photos"
    )
if (
    APP_ENV == "production"
    and DB_ENGINE == "sqlite"
    and not os.environ.get("DB_FILE", "").strip()
):
    raise RuntimeError("DB_FILE must point to persistent storage when APP_ENV=production")
app.secret_key = secret_key
app.permanent_session_lifetime = timedelta(hours=2)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=APP_ENV == "production",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024 + 64 * 1024,
    PROFILE_PHOTO_DIR=profile_photo_dir,
    RESOURCE_STORAGE_DIR=resource_storage_dir,
    PUBLIC_BASE_URL=os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/"),
)
static_directory = os.path.realpath(app.static_folder)
resource_directory = os.path.realpath(resource_storage_dir)
try:
    resource_directory_is_static = (
        os.path.commonpath((static_directory, resource_directory)) == static_directory
    )
except ValueError:
    resource_directory_is_static = False
if resource_directory_is_static:
    raise RuntimeError("RESOURCE_STORAGE_DIR must be outside the public static directory")

init_db()
app.register_blueprint(session_requests_bp)
app.register_blueprint(tutor_evaluations_bp)
app.register_blueprint(resource_library_bp)
app.register_blueprint(quizzes_bp)
sock = Sock(app)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MAX_PROFILE_PHOTO_SIZE = 5 * 1024 * 1024
PROFILE_PHOTO_TYPES = {
    "image/png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
    "image/webp": (
        ".webp",
        lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    ),
}
MAX_MESSAGE_LENGTH = 2000
MAX_CHAT_IMAGE_BYTES = 4 * 1024 * 1024
PASSWORD_RESET_TOKEN_LIFETIME = timedelta(minutes=30)
PASSWORD_RESET_EMAIL_LIMIT_PER_HOUR = 3


def fail(code, msg):
    return jsonify(error=msg), code


def password_meets_policy(password):
    return (
        len(password) >= 8
        and bool(re.search(r"[A-Z]", password))
        and bool(re.search(r"[0-9]", password))
        and bool(re.search(r"[^A-Za-z0-9\s]", password))
    )


def password_reset_email_config():
    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_username = os.environ.get("SMTP_USERNAME", "").strip()
    smtp_password = os.environ.get("SMTP_PASSWORD", "")
    from_email = os.environ.get("SMTP_FROM_EMAIL", "").strip()
    base_url = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base_url and APP_ENV != "production":
        base_url = request.url_root.rstrip("/")
    if not all((smtp_host, from_email, base_url)):
        return None
    if bool(smtp_username) != bool(smtp_password):
        return None
    if not EMAIL_RE.fullmatch(from_email) or any(
        character in smtp_host for character in "\r\n"
    ):
        return None
    try:
        smtp_port = int(os.environ.get("SMTP_PORT", "587"))
        parsed_base_url = urlsplit(base_url)
    except ValueError:
        return None
    if not 1 <= smtp_port <= 65535:
        return None
    if (
        parsed_base_url.scheme not in ("http", "https")
        or not parsed_base_url.netloc
        or parsed_base_url.path not in ("", "/")
        or parsed_base_url.query
        or parsed_base_url.fragment
        or parsed_base_url.username
        or parsed_base_url.password
        or (APP_ENV == "production" and parsed_base_url.scheme != "https")
    ):
        return None
    return {
        "host": smtp_host,
        "port": smtp_port,
        "username": smtp_username,
        "password": smtp_password,
        "from_email": from_email,
        "base_url": base_url,
    }


def send_password_reset_email(recipient, reset_url, mail_config):
    message = EmailMessage()
    message["Subject"] = "Reset your C.R.A.I. password"
    message["From"] = mail_config["from_email"]
    message["To"] = recipient
    message.set_content(
        "A password reset was requested for this email address.\n\n"
        "If it belongs to a C.R.A.I. account, use the link below within 30 minutes "
        "to choose a new password:\n"
        f"{reset_url}\n\n"
        "If you did not request this, or do not have a C.R.A.I. account, you can "
        "ignore this email."
    )
    tls_context = ssl.create_default_context()
    if mail_config["port"] == 465:
        with smtplib.SMTP_SSL(
            mail_config["host"],
            mail_config["port"],
            timeout=10,
            context=tls_context,
        ) as server:
            if mail_config["username"]:
                server.login(mail_config["username"], mail_config["password"])
            refused = server.send_message(message)
    else:
        with smtplib.SMTP(
            mail_config["host"], mail_config["port"], timeout=10
        ) as server:
            server.ehlo()
            server.starttls(context=tls_context)
            server.ehlo()
            if mail_config["username"]:
                server.login(mail_config["username"], mail_config["password"])
            refused = server.send_message(message)
    if refused:
        raise smtplib.SMTPRecipientsRefused(refused)


def require_tutor():
    uid = session.get("uid")
    if not uid:
        return None, fail(401, "Not authenticated")
    conn = get_db()
    user = conn.execute("SELECT role FROM users WHERE id = ?", (uid,)).fetchone()
    conn.close()
    if not user:
        session.clear()
        return None, fail(401, "Not authenticated")
    if user["role"] not in ("tutor", "both"):
        return None, fail(403, "Tutor access required")
    return uid, None


def parse_availability(data):
    if not isinstance(data, dict):
        return None, "Availability must be a JSON object"
    day = str(data.get("day", "")).strip().casefold()
    day = next((name for name in DAYS if name.casefold() == day), None)
    start_time = str(data.get("start_time", "")).strip()
    end_time = str(data.get("end_time", "")).strip()
    if day is None:
        return None, "Select a valid day of the week"
    try:
        start = datetime.strptime(start_time, "%H:%M")
        end = datetime.strptime(end_time, "%H:%M")
    except ValueError:
        return None, "Enter start and end times in HH:MM format"
    if start.strftime("%H:%M") != start_time or end.strftime("%H:%M") != end_time:
        return None, "Enter start and end times in HH:MM format"
    if start >= end:
        return None, "End time must be later than start time"
    return (day, start_time, end_time), None


def has_availability_overlap(conn, uid, day, start_time, end_time, exclude_id=None):
    query = """SELECT 1 FROM availability
               WHERE tutor_id = ? AND day = ?
                 AND start_time < ? AND end_time > ?"""
    params = [uid, day, end_time, start_time]
    if exclude_id is not None:
        query += " AND id != ?"
        params.append(exclude_id)
    return conn.execute(query, params).fetchone() is not None


def tutor_rate_data(conn, uid):
    row = conn.execute(
        "SELECT rate_per_hour FROM tutor_rates WHERE tutor_id = ?",
        (uid,),
    ).fetchone()
    rate = row["rate_per_hour"] if row else None
    return {"is_free": rate is None, "rate_per_hour": rate}


def get_user_conversation(conn, conversation_id, uid):
    return conn.execute(
        """SELECT id, user_1_id, user_2_id, created_at
           FROM conversations
           WHERE id = ? AND (user_1_id = ? OR user_2_id = ?)""",
        (conversation_id, uid, uid),
    ).fetchone()


def send_message_notifications(user_id, message_id):
    try:
        send_push_to_user(user_id, "New message", "You have a new C.R.A.I. message.")
    except Exception:
        app.logger.warning(
            "Message %s was saved, but push notification failed",
            message_id,
            exc_info=True,
        )
    try:
        send_sms_to_user(user_id, "You have a new C.R.A.I. message.")
    except Exception:
        app.logger.warning(
            "Message %s was saved, but SMS notification failed",
            message_id,
            exc_info=True,
        )


def detect_chat_image_mime(image_data):
    if image_data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(image_data) >= 12 and image_data[:4] == b"RIFF" and image_data[8:12] == b"WEBP":
        return "image/webp"
    return None


def get_accepted_session_request(conn, request_id, uid):
    return conn.execute(
        """SELECT id, tutor_id, learner_id
           FROM session_requests
           WHERE id = ? AND status = 'accepted'
             AND (tutor_id = ? OR learner_id = ?)""",
        (request_id, uid, uid),
    ).fetchone()


@app.post("/api/session-requests/<int:request_id>/conversation")
def get_or_create_session_conversation(request_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        session_request = get_accepted_session_request(conn, request_id, uid)
        if not session_request:
            conn.rollback()
            return fail(404, "Accepted session not found")
        other_user_id = (
            session_request["learner_id"]
            if session_request["tutor_id"] == uid
            else session_request["tutor_id"]
        )
        user_1_id, user_2_id = sorted((uid, other_user_id))
        cursor = conn.execute(
            "INSERT OR IGNORE INTO conversations (user_1_id, user_2_id) VALUES (?, ?)",
            (user_1_id, user_2_id),
        )
        conversation = conn.execute(
            "SELECT id, created_at FROM conversations WHERE user_1_id = ? AND user_2_id = ?",
            (user_1_id, user_2_id),
        ).fetchone()
        other_user = conn.execute(
            "SELECT id, full_name, profile_photo FROM users WHERE id = ?",
            (other_user_id,),
        ).fetchone()
        conn.commit()
        response = jsonify(
            id=conversation["id"],
            created_at=conversation["created_at"],
            other_user_id=other_user["id"],
            other_user_name=other_user["full_name"],
            has_profile_photo=other_user["profile_photo"] is not None,
        )
        response.status_code = 201 if cursor.rowcount == 1 else 200
        response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        conn.close()


@app.get("/")
def index():
    return render_index_page(
        title="C.R.A.I. — Peer Tutoring",
        description=(
            "C.R.A.I. connects learners with peer tutors, tutoring subjects, "
            "and session opportunities."
        ),
        canonical_url=f"{public_site_root()}/",
    )


def public_site_root():
    return app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")


def render_index_page(title, description, canonical_url):
    with open(
        os.path.join(app.static_folder, "index.html"),
        encoding="utf-8",
    ) as index_file:
        document = index_file.read()
    document = document.replace(
        "<title>C.R.A.I. — Peer Tutoring</title>",
        f"<title>{escape(title)}</title>",
        1,
    )
    document = document.replace(
        '<meta name="description" content="C.R.A.I. connects learners with peer tutors, '
        'tutoring subjects, and session opportunities.">',
        f'<meta name="description" content="{escape(description, quote=True)}">',
        1,
    )
    document = document.replace(
        '<link rel="canonical" href="https://crai-sooty.vercel.app/">',
        f'<link rel="canonical" href="{escape(canonical_url, quote=True)}">',
        1,
    )
    response = make_response(document)
    response.mimetype = "text/html"
    return response


@app.get("/robots.txt")
def robots_txt():
    response = make_response(
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /dashboard\n"
        "Disallow: /sessions/\n"
        f"Sitemap: {public_site_root()}/sitemap.xml\n"
    )
    response.mimetype = "text/plain"
    return response


@app.get("/sitemap.xml")
def sitemap_xml():
    conn = get_db()
    tutors = conn.execute(
        """SELECT users.id
           FROM users
           WHERE users.role IN ('tutor', 'both')
             AND EXISTS (
                 SELECT 1 FROM tutor_subjects
                 WHERE tutor_subjects.tutor_id = users.id
             )
           ORDER BY users.id"""
    ).fetchall()
    conn.close()

    sitemap = Element(
        "urlset",
        xmlns="http://www.sitemaps.org/schemas/sitemap/0.9",
    )
    homepage = SubElement(sitemap, "url")
    SubElement(homepage, "loc").text = f"{public_site_root()}/"
    for tutor in tutors:
        url = SubElement(sitemap, "url")
        SubElement(url, "loc").text = (
            f"{public_site_root()}/tutors/{tutor['id']}/profile"
        )
    response = make_response(
        tostring(sitemap, encoding="utf-8", xml_declaration=True)
    )
    response.mimetype = "application/xml"
    return response


def public_tutor_page_response(tutor_id):
    conn = get_db()
    tutor = conn.execute(
        """SELECT id, full_name FROM users
           WHERE id = ? AND role IN ('tutor', 'both')""",
        (tutor_id,),
    ).fetchone()
    if not tutor:
        conn.close()
        return fail(404, "Tutor profile not found")
    subjects = conn.execute(
        """SELECT subjects.subject_name
           FROM tutor_subjects
           JOIN subjects ON subjects.id = tutor_subjects.subject_id
           WHERE tutor_subjects.tutor_id = ?
           ORDER BY subjects.subject_name COLLATE NOCASE""",
        (tutor_id,),
    ).fetchall()
    conn.close()

    tutor_name = tutor["full_name"]
    subject_names = [subject["subject_name"] for subject in subjects]
    description = f"Explore {tutor_name}'s peer tutoring profile on C.R.A.I."
    if subject_names:
        description += f" Subjects include {', '.join(subject_names[:5])}."
    canonical_url = f"{public_site_root()}/tutors/{tutor_id}/profile"
    return render_index_page(
        title=f"{tutor_name} | C.R.A.I. Peer Tutoring",
        description=description,
        canonical_url=canonical_url,
    )


@app.get("/tutors/<int:tutor_id>")
def public_tutor_profile_page(tutor_id):
    return public_tutor_page_response(tutor_id)


@app.get("/tutors/<int:tutor_id>/profile")
def full_tutor_profile_page(tutor_id):
    return public_tutor_page_response(tutor_id)


@app.get("/sessions/<int:request_id>")
def tutoring_session_page(request_id):
    return app.send_static_file("index.html")


@app.get("/tutors/search")
@app.get("/api/tutors")
def search_tutors():
    subject_name = request.args.get("subject", "").strip()
    tutor_name = request.args.get("name", "").strip()
    if not subject_name and not tutor_name:
        return fail(400, "Enter a tutor name or subject to search")
    if len(subject_name) > 100:
        return fail(400, "Subject search must be 100 characters or fewer")
    if len(tutor_name) > 120:
        return fail(400, "Tutor name search must be 120 characters or fewer")

    filters = ["users.role IN ('tutor', 'both')"]
    params = []
    if subject_name:
        escaped_subject = subject_name.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        filters.append(
            """EXISTS (
                   SELECT 1 FROM tutor_subjects AS matching_tutor_subjects
                   JOIN subjects AS matching_subjects
                     ON matching_subjects.id = matching_tutor_subjects.subject_id
                   WHERE matching_tutor_subjects.tutor_id = users.id
                     AND matching_subjects.subject_name LIKE ? COLLATE NOCASE ESCAPE '!'
               )"""
        )
        params.append(f"%{escaped_subject}%")
    if tutor_name:
        escaped_name = tutor_name.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        filters.append("users.full_name LIKE ? COLLATE NOCASE ESCAPE '!'")
        params.append(f"%{escaped_name}%")

    conn = get_db()
    rows = conn.execute(
        """SELECT users.id, users.full_name, users.profile_photo,
                  subjects.subject_name,
                  tutor_rates.rate_per_hour
           FROM users
           JOIN tutor_subjects ON tutor_subjects.tutor_id = users.id
           JOIN subjects ON subjects.id = tutor_subjects.subject_id
           LEFT JOIN tutor_rates ON tutor_rates.tutor_id = users.id
           WHERE """ + " AND ".join(filters) + """
           ORDER BY users.full_name COLLATE NOCASE, subjects.subject_name COLLATE NOCASE""",
        params,
    ).fetchall()
    conn.close()

    tutors = {}
    for row in rows:
        tutor = tutors.setdefault(
            row["id"],
            {
                "id": row["id"],
                "full_name": row["full_name"],
                "has_profile_photo": row["profile_photo"] is not None,
                "subjects": [],
                "is_free": row["rate_per_hour"] is None,
                "rate_per_hour": row["rate_per_hour"],
            },
        )
        tutor["subjects"].append(row["subject_name"])
    response = jsonify(tutors=list(tutors.values()))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/tutors/<int:tutor_id>")
def public_tutor_profile(tutor_id):
    conn = get_db()
    tutor = conn.execute(
        """SELECT id, full_name, profile_photo FROM users
           WHERE id = ? AND role IN ('tutor', 'both')""",
        (tutor_id,),
    ).fetchone()
    if not tutor:
        conn.close()
        return fail(404, "Tutor profile not found")
    subjects = conn.execute(
        """SELECT subjects.id, subjects.subject_name
           FROM tutor_subjects
           JOIN subjects ON subjects.id = tutor_subjects.subject_id
           WHERE tutor_subjects.tutor_id = ?
           ORDER BY subjects.subject_name COLLATE NOCASE""",
        (tutor_id,),
    ).fetchall()
    availability = conn.execute(
        """SELECT id, subject_id, day, start_time, end_time FROM availability
           WHERE tutor_id = ?
           ORDER BY CASE day
               WHEN 'Monday' THEN 1 WHEN 'Tuesday' THEN 2
               WHEN 'Wednesday' THEN 3 WHEN 'Thursday' THEN 4
               WHEN 'Friday' THEN 5 WHEN 'Saturday' THEN 6
               WHEN 'Sunday' THEN 7 ELSE 8 END, start_time""",
        (tutor_id,),
    ).fetchall()
    profile = dict(tutor)
    profile["has_profile_photo"] = profile.pop("profile_photo") is not None
    profile["subjects"] = [row["subject_name"] for row in subjects]
    profile["subject_options"] = [dict(row) for row in subjects]
    profile["availability"] = [dict(slot) for slot in availability]
    profile["effectiveness"] = effectiveness_summary(conn, tutor_id)
    profile.update(tutor_rate_data(conn, tutor_id))
    conn.close()
    response = jsonify(profile)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/register")
def register():
    d = request.get_json(silent=True) or {}
    keys = ["full_name", "email", "student_id", "course", "year_level", "password", "role"]
    if any(d.get(k) is None or str(d.get(k)).strip() == "" for k in keys):
        return fail(400, "All fields are required")
    email = str(d["email"]).strip().lower()
    if not EMAIL_RE.match(email):
        return fail(400, "Invalid email format")
    password = str(d["password"])
    if not password_meets_policy(password):
        return fail(
            400,
            "Password must be 8+ characters and include an uppercase letter, a number, and a special character",
        )
    if d["role"] not in ("tutor", "learner"):
        return fail(400, "Invalid role")
    try:
        year = int(d["year_level"])
        assert 1 <= year <= 6
    except (ValueError, TypeError, AssertionError):
        return fail(400, "Invalid year level")

    conn = get_db()
    try:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            return fail(409, "Email is already registered")
        conn.execute(
            """INSERT INTO users (full_name, email, student_id, course, year_level, password_hash, role)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (str(d["full_name"]).strip(), email, str(d["student_id"]).strip(),
             str(d["course"]).strip(), year, generate_password_hash(password), d["role"]),
        )
        conn.commit()
    except IntegrityError:
        return fail(409, "Email is already registered")
    finally:
        conn.close()
    return jsonify(message="Registered successfully"), 201


@app.post("/login")
def login():
    d = request.get_json(silent=True) or {}
    email, password = str(d.get("email", "")).strip().lower(), str(d.get("password", ""))
    if not email or not password:
        return fail(400, "Email and password are required")
    conn = get_db()
    user = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()
    if not user or not check_password_hash(user["password_hash"], password):
        return fail(401, "Invalid email or password")
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    return jsonify(message="Logged in")


@app.post("/password-reset/request")
def request_password_reset():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        return fail(400, "Enter a valid email address")

    mail_config = password_reset_email_config()
    if not mail_config:
        app.logger.error("Password reset email configuration is incomplete")
        return fail(
            503,
            "Password reset email is not configured. Please contact the system administrator.",
        )

    now = datetime.now(timezone.utc)
    now_text = now.isoformat(timespec="seconds")
    window_start = (now - timedelta(hours=1)).isoformat(timespec="seconds")
    cleanup_before = (now - timedelta(days=1)).isoformat(timespec="seconds")
    email_hash = hmac.new(
        app.secret_key.encode("utf-8"),
        b"password-reset:" + email.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    conn = get_db()
    user_id = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM password_reset_attempts WHERE created_at < ?",
            (cleanup_before,),
        )
        conn.execute(
            "DELETE FROM password_reset_tokens WHERE expires_at <= ?",
            (now_text,),
        )
        attempts = conn.execute(
            """SELECT COUNT(*) AS count FROM password_reset_attempts
               WHERE email_hash = ? AND created_at >= ?""",
            (email_hash, window_start),
        ).fetchone()["count"]
        if attempts >= PASSWORD_RESET_EMAIL_LIMIT_PER_HOUR:
            conn.rollback()
            return fail(429, "Too many reset requests. Please try again later.")
        conn.execute(
            "INSERT INTO password_reset_attempts (email_hash, created_at) VALUES (?, ?)",
            (email_hash, now_text),
        )
        user = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
        if user:
            user_id = user["id"]
            conn.execute(
                "DELETE FROM password_reset_tokens WHERE user_id = ?", (user_id,)
            )
            conn.execute(
                """INSERT INTO password_reset_tokens
                   (token_hash, user_id, expires_at, created_at)
                   VALUES (?, ?, ?, ?)""",
                (
                    token_hash,
                    user_id,
                    (now + PASSWORD_RESET_TOKEN_LIFETIME).isoformat(timespec="seconds"),
                    now_text,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    reset_url = (
        f"{mail_config['base_url']}/#reset_token={quote(token, safe='')}"
    )
    try:
        send_password_reset_email(email, reset_url, mail_config)
    except (OSError, smtplib.SMTPException, ValueError):
        if user_id is not None:
            conn = get_db()
            try:
                conn.execute(
                    "DELETE FROM password_reset_tokens WHERE token_hash = ?",
                    (token_hash,),
                )
                conn.commit()
            finally:
                conn.close()
        app.logger.exception("Password reset email delivery failed")
        return fail(
            503,
            "Could not send a password reset email right now. Please try again later.",
        )
    response = jsonify(
        message="If an account exists for this address, a password reset email has been sent."
    )
    response.status_code = 202
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/password-reset/confirm")
def confirm_password_reset():
    data = request.get_json(silent=True) or {}
    token = str(data.get("token", "")).strip()
    password = str(data.get("password", ""))
    if not token or len(token) > 128:
        return fail(400, "This reset link is invalid or expired. Request a new one.")
    if not password_meets_policy(password):
        return fail(
            400,
            "Password must be 8+ characters and include an uppercase letter, a number, and a special character",
        )

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now_text = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        reset = conn.execute(
            """SELECT user_id FROM password_reset_tokens
               WHERE token_hash = ? AND expires_at > ?""",
            (token_hash, now_text),
        ).fetchone()
        if not reset:
            conn.rollback()
            return fail(400, "This reset link is invalid or expired. Request a new one.")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(password), reset["user_id"]),
        )
        conn.execute(
            "DELETE FROM password_reset_tokens WHERE user_id = ?",
            (reset["user_id"],),
        )
        conn.commit()
    finally:
        conn.close()
    session.clear()
    response = jsonify(message="Password updated. You can now sign in.")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/dashboard")
def dashboard():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    user = conn.execute(
        """SELECT id, full_name, email, student_id, course, year_level, role,
                  profile_photo, phone_number, sms_notifications_enabled,
                  created_at
           FROM users WHERE id = ?""", (uid,)).fetchone()
    if not user:
        conn.close()
        session.clear()
        return fail(401, "Not authenticated")
    subjects = conn.execute(
        """SELECT subjects.subject_name
           FROM tutor_subjects
           JOIN subjects ON subjects.id = tutor_subjects.subject_id
           WHERE tutor_subjects.tutor_id = ?
           ORDER BY subjects.subject_name COLLATE NOCASE""",
        (uid,),
    ).fetchall()
    user_data = dict(user)
    user_data["has_profile_photo"] = user_data.pop("profile_photo") is not None
    user_data["sms_notifications_enabled"] = bool(
        user_data["sms_notifications_enabled"]
    )
    user_data["subjects"] = [subject["subject_name"] for subject in subjects]
    if user["role"] in ("tutor", "both"):
        user_data.update(tutor_rate_data(conn, uid))
        user_data["has_rate_configured"] = conn.execute(
            "SELECT 1 FROM tutor_rates WHERE tutor_id = ?", (uid,)
        ).fetchone() is not None
        user_data["effectiveness"] = effectiveness_summary(conn, uid)
    conn.close()
    resp = jsonify(user_data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/profile")
def update_profile():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Profile update must be a JSON object")

    field_limits = {
        "full_name": 120,
        "email": 254,
        "student_id": 100,
        "course": 120,
    }
    values = {}
    for field, max_length in field_limits.items():
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            return fail(400, f"{field.replace('_', ' ').capitalize()} is required")
        value = value.strip()
        if len(value) > max_length:
            return fail(400, f"{field.replace('_', ' ').capitalize()} must be {max_length} characters or fewer")
        values[field] = value

    values["email"] = values["email"].lower()
    if not EMAIL_RE.match(values["email"]):
        return fail(400, "Invalid email format")

    year_level = data.get("year_level")
    if isinstance(year_level, bool) or not isinstance(year_level, (str, int)):
        return fail(400, "Invalid year level")
    try:
        year_level = int(year_level)
    except (ValueError, TypeError):
        return fail(400, "Invalid year level")
    if not 1 <= year_level <= 6:
        return fail(400, "Invalid year level")

    phone_number = data.get("phone_number")
    if phone_number is not None:
        if not isinstance(phone_number, str):
            return fail(400, "Phone number must be text")
        phone_number = phone_number.strip()
        if phone_number and not PHONE_RE.fullmatch(phone_number):
            return fail(400, "Enter a phone number in international format, such as +15551234567")
    sms_notifications_enabled = data.get("sms_notifications_enabled")
    if sms_notifications_enabled is not None and not isinstance(
        sms_notifications_enabled, bool
    ):
        return fail(400, "SMS notification consent must be true or false")
    if sms_notifications_enabled and not phone_number:
        conn = get_db()
        existing_phone = conn.execute(
            "SELECT phone_number FROM users WHERE id = ?", (uid,)
        ).fetchone()
        conn.close()
        if not existing_phone or not existing_phone["phone_number"]:
            return fail(400, "Add a phone number before enabling SMS notifications")

    conn = get_db()
    try:
        current_user = conn.execute(
            "SELECT phone_number, sms_notifications_enabled FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
        if not current_user:
            session.clear()
            return fail(401, "Not authenticated")
        if phone_number is None:
            phone_number = current_user["phone_number"]
        if sms_notifications_enabled is None:
            sms_notifications_enabled = bool(current_user["sms_notifications_enabled"])
        if sms_notifications_enabled and not phone_number:
            return fail(400, "Add a phone number before enabling SMS notifications")
        cursor = conn.execute(
            """UPDATE users
               SET full_name = ?, email = ?, student_id = ?, course = ?, year_level = ?,
                   phone_number = ?, sms_notifications_enabled = ?
               WHERE id = ?""",
            (
                values["full_name"], values["email"], values["student_id"],
                values["course"], year_level, phone_number,
                int(sms_notifications_enabled), uid,
            ),
        )
        if cursor.rowcount == 0:
            session.clear()
            return fail(401, "Not authenticated")
        conn.commit()
    except IntegrityError:
        return fail(409, "Email is already registered")
    finally:
        conn.close()

    response = jsonify(
        message="Profile updated successfully",
        profile={
            **values,
            "year_level": year_level,
            "phone_number": phone_number,
            "sms_notifications_enabled": sms_notifications_enabled,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/profile/photo")
def get_profile_photo():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    user = conn.execute(
        "SELECT profile_photo FROM users WHERE id = ?", (uid,)
    ).fetchone()
    conn.close()
    if not user:
        session.clear()
        return fail(401, "Not authenticated")
    response = profile_photo_response(user["profile_photo"])
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/api/tutors/<int:tutor_id>/photo")
def public_tutor_photo(tutor_id):
    conn = get_db()
    tutor = conn.execute(
        """SELECT profile_photo FROM users
           WHERE id = ? AND role IN ('tutor', 'both')""",
        (tutor_id,),
    ).fetchone()
    conn.close()
    if not tutor:
        return fail(404, "Tutor profile not found")
    response = profile_photo_response(tutor["profile_photo"])
    response.headers["Cache-Control"] = "no-store"
    return response


def profile_photo_response(filename):
    def not_found(message):
        response = make_response(jsonify(error=message), 404)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    if not filename or not re.fullmatch(
        r"[0-9a-f]{32}\.(?:png|jpg|webp)", filename
    ):
        return not_found("No profile photo has been uploaded")
    extension = os.path.splitext(filename)[1]
    mimetype = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(
        extension
    )
    if not mimetype:
        return not_found("Profile photo not found")
    photo_path = os.path.join(app.config["PROFILE_PHOTO_DIR"], filename)
    if not os.path.isfile(photo_path):
        return not_found("Profile photo not found")
    with open(photo_path, "rb") as stored_photo:
        photo_contents = stored_photo.read()
    response = send_file(
        io.BytesIO(photo_contents),
        mimetype=mimetype,
        max_age=0,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.post("/profile/photo")
def upload_profile_photo():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return fail(400, "Choose a profile photo to upload")
    with photo.stream as upload_stream:
        contents = upload_stream.read(MAX_PROFILE_PHOTO_SIZE + 1)
    if len(contents) > MAX_PROFILE_PHOTO_SIZE:
        return fail(413, "Profile photos must be 5 MB or smaller")
    photo_type = next(
        (
            (mimetype, extension)
            for mimetype, (extension, is_valid) in PROFILE_PHOTO_TYPES.items()
            if is_valid(contents)
        ),
        None,
    )
    if photo_type is None:
        return fail(400, "Choose a PNG, JPEG, or WebP image")
    mimetype, extension = photo_type
    filename = f"{uuid.uuid4().hex}{extension}"
    upload_dir = app.config["PROFILE_PHOTO_DIR"]
    os.makedirs(upload_dir, exist_ok=True)
    photo_path = os.path.join(upload_dir, filename)
    with open(photo_path, "wb") as stored_photo:
        stored_photo.write(contents)

    conn = get_db()
    try:
        user = conn.execute(
            "SELECT profile_photo FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if not user:
            session.clear()
            os.remove(photo_path)
            return fail(401, "Not authenticated")
        old_filename = user["profile_photo"]
        conn.execute(
            "UPDATE users SET profile_photo = ? WHERE id = ?", (filename, uid)
        )
        conn.commit()
    except DatabaseError:
        conn.rollback()
        os.remove(photo_path)
        raise
    finally:
        conn.close()
    if old_filename:
        old_path = os.path.join(upload_dir, old_filename)
        if os.path.isfile(old_path):
            os.remove(old_path)
    response = jsonify(message="Profile photo updated", mimetype=mimetype)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.delete("/profile/photo")
def delete_profile_photo():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    user = conn.execute(
        "SELECT profile_photo FROM users WHERE id = ?", (uid,)
    ).fetchone()
    if not user:
        conn.close()
        session.clear()
        return fail(401, "Not authenticated")
    filename = user["profile_photo"]
    conn.execute("UPDATE users SET profile_photo = NULL WHERE id = ?", (uid,))
    conn.commit()
    conn.close()
    if filename:
        photo_path = os.path.join(app.config["PROFILE_PHOTO_DIR"], filename)
        if os.path.isfile(photo_path):
            os.remove(photo_path)
    response = jsonify(message="Profile photo removed")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/tutor/subjects")
def tutor_subjects():
    uid, error = require_tutor()
    if error:
        return error
    conn = get_db()
    assigned = conn.execute(
        """SELECT subjects.id, subjects.subject_name
           FROM tutor_subjects
           JOIN subjects ON subjects.id = tutor_subjects.subject_id
           WHERE tutor_subjects.tutor_id = ?
           ORDER BY subjects.subject_name COLLATE NOCASE""",
        (uid,),
    ).fetchall()
    available = conn.execute(
        """SELECT id, subject_name FROM subjects
           ORDER BY subject_name COLLATE NOCASE"""
    ).fetchall()
    conn.close()
    return jsonify(
        subjects=[dict(subject) for subject in assigned],
        available_subjects=[dict(subject) for subject in available],
    )


@app.get("/tutor/rate")
def get_tutor_rate():
    uid, error = require_tutor()
    if error:
        return error
    conn = get_db()
    rate = tutor_rate_data(conn, uid)
    conn.close()
    return jsonify(rate)


@app.post("/tutor/subjects")
def add_tutor_subject():
    uid, error = require_tutor()
    if error:
        return error
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Subject must be a JSON object")
    subject_name = data.get("subject_name")
    if not isinstance(subject_name, str) or not subject_name.strip():
        return fail(400, "Subject name is required")
    subject_name = subject_name.strip()
    if len(subject_name) > 100:
        return fail(400, "Subject name must be 100 characters or fewer")

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        subject = conn.execute(
            "SELECT id FROM subjects WHERE subject_name = ? COLLATE NOCASE",
            (subject_name,),
        ).fetchone()
        if subject:
            subject_id = subject["id"]
        else:
            cursor = conn.execute(
                "INSERT INTO subjects (subject_name) VALUES (?)",
                (subject_name,),
            )
            subject_id = cursor.lastrowid
        already_assigned = conn.execute(
            """SELECT 1 FROM tutor_subjects
               WHERE tutor_id = ? AND subject_id = ?""",
            (uid, subject_id),
        ).fetchone()
        if already_assigned:
            conn.rollback()
            return jsonify(message="Subject is already on your profile")
        conn.execute(
            "INSERT INTO tutor_subjects (tutor_id, subject_id) VALUES (?, ?)",
            (uid, subject_id),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Subject added"), 201


@app.put("/tutor/subjects")
def update_tutor_subject():
    uid, error = require_tutor()
    if error:
        return error
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Subject update must be a JSON object")
    subject_id = data.get("subject_id")
    subject_name = data.get("subject_name")
    if isinstance(subject_id, bool) or not isinstance(subject_id, int) or subject_id < 1:
        return fail(400, "A valid subject_id is required")
    if not isinstance(subject_name, str) or not subject_name.strip():
        return fail(400, "Subject name is required")
    subject_name = subject_name.strip()
    if len(subject_name) > 100:
        return fail(400, "Subject name must be 100 characters or fewer")

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        assignment = conn.execute(
            """SELECT 1 FROM tutor_subjects
               WHERE tutor_id = ? AND subject_id = ?""",
            (uid, subject_id),
        ).fetchone()
        if not assignment:
            conn.rollback()
            return fail(404, "Subject not found in your profile")
        subject = conn.execute(
            "SELECT id FROM subjects WHERE subject_name = ? COLLATE NOCASE",
            (subject_name,),
        ).fetchone()
        if subject:
            replacement_id = subject["id"]
        else:
            replacement_id = conn.execute(
                "INSERT INTO subjects (subject_name) VALUES (?)",
                (subject_name,),
            ).lastrowid
        if replacement_id != subject_id:
            existing_assignment = conn.execute(
                """SELECT 1 FROM tutor_subjects
                   WHERE tutor_id = ? AND subject_id = ?""",
                (uid, replacement_id),
            ).fetchone()
            if existing_assignment:
                conn.rollback()
                return fail(409, "Subject is already on your profile")
            conn.execute(
                """UPDATE tutor_subjects SET subject_id = ?
                   WHERE tutor_id = ? AND subject_id = ?""",
                (replacement_id, uid, subject_id),
            )
            conn.execute(
                """UPDATE availability SET subject_id = ?
                   WHERE tutor_id = ? AND subject_id = ?""",
                (replacement_id, uid, subject_id),
            )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Subject updated")


@app.delete("/tutor/subjects")
@app.delete("/tutor/subjects/<int:subject_id>")
def remove_tutor_subject(subject_id=None):
    uid, error = require_tutor()
    if error:
        return error
    if subject_id is None:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return fail(400, "A subject_id is required")
        subject_id = data.get("subject_id")
        if isinstance(subject_id, bool) or not isinstance(subject_id, int) or subject_id < 1:
            return fail(400, "A valid subject_id is required")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        assignment = conn.execute(
            """SELECT 1 FROM tutor_subjects
               WHERE tutor_id = ? AND subject_id = ?""",
            (uid, subject_id),
        ).fetchone()
        if not assignment:
            conn.rollback()
            return fail(404, "Subject not found in your profile")
        count = conn.execute(
            "SELECT COUNT(*) FROM tutor_subjects WHERE tutor_id = ?",
            (uid,),
        ).fetchone()[0]
        if count <= 1:
            conn.rollback()
            return fail(400, "Tutors must have at least one subject")
        conn.execute(
            "DELETE FROM tutor_subjects WHERE tutor_id = ? AND subject_id = ?",
            (uid, subject_id),
        )
        conn.execute(
            """UPDATE availability SET subject_id = NULL
               WHERE tutor_id = ? AND subject_id = ?""",
            (uid, subject_id),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Subject removed")


@app.put("/tutor/rate")
def update_tutor_rate():
    uid, error = require_tutor()
    if error:
        return error
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get("is_free")) is not bool:
        return fail(400, "Choose whether your sessions are free or paid")
    rate = None
    if not data["is_free"]:
        value = data.get("rate_per_hour")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return fail(400, "Enter a numeric rate greater than 0")
        if not math.isfinite(value) or value <= 0:
            return fail(400, "Enter a numeric rate greater than 0")
        rate = value

    conn = get_db()
    try:
        conn.execute(
            """INSERT INTO tutor_rates (tutor_id, rate_per_hour) VALUES (?, ?)
               ON CONFLICT(tutor_id) DO UPDATE SET rate_per_hour = excluded.rate_per_hour""",
            (uid, rate),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Session rate saved", is_free=rate is None, rate_per_hour=rate)


@app.get("/tutor/availability")
def tutor_availability():
    uid, error = require_tutor()
    if error:
        return error
    conn = get_db()
    slots = conn.execute(
        """SELECT availability.id, availability.subject_id, subjects.subject_name,
                  availability.day, availability.start_time, availability.end_time
           FROM availability
           LEFT JOIN subjects ON subjects.id = availability.subject_id
           WHERE availability.tutor_id = ?
           ORDER BY CASE day
               WHEN 'Monday' THEN 1 WHEN 'Tuesday' THEN 2
               WHEN 'Wednesday' THEN 3 WHEN 'Thursday' THEN 4
               WHEN 'Friday' THEN 5 WHEN 'Saturday' THEN 6
               WHEN 'Sunday' THEN 7 ELSE 8 END, start_time""",
        (uid,),
    ).fetchall()
    conn.close()
    return jsonify(availability=[dict(slot) for slot in slots])


@app.post("/tutor/teaching-profile")
def add_tutor_teaching_profile():
    uid, error = require_tutor()
    if error:
        return error
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Teaching profile must be a JSON object")
    subject_name = data.get("subject_name")
    if not isinstance(subject_name, str) or not subject_name.strip():
        return fail(400, "Subject name is required")
    subject_name = subject_name.strip()
    if len(subject_name) > 100:
        return fail(400, "Subject name must be 100 characters or fewer")
    parsed, error = parse_availability(data)
    if error:
        return fail(400, error)
    day, start_time, end_time = parsed

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if has_availability_overlap(conn, uid, day, start_time, end_time):
            conn.rollback()
            return fail(409, "This time overlaps another slot on that day")
        subject = conn.execute(
            "SELECT id FROM subjects WHERE subject_name = ? COLLATE NOCASE",
            (subject_name,),
        ).fetchone()
        if subject:
            subject_id = subject["id"]
        else:
            subject_id = conn.execute(
                "INSERT INTO subjects (subject_name) VALUES (?)",
                (subject_name,),
            ).lastrowid
        conn.execute(
            """INSERT OR IGNORE INTO tutor_subjects (tutor_id, subject_id)
               VALUES (?, ?)""",
            (uid, subject_id),
        )
        conn.execute(
            """INSERT INTO availability
               (tutor_id, subject_id, day, start_time, end_time)
               VALUES (?, ?, ?, ?, ?)""",
            (uid, subject_id, day, start_time, end_time),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Subject and availability saved"), 201


@app.post("/tutor/availability")
def add_tutor_availability():
    uid, error = require_tutor()
    if error:
        return error
    parsed, error = parse_availability(request.get_json(silent=True) or {})
    if error:
        return fail(400, error)
    day, start_time, end_time = parsed
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if has_availability_overlap(conn, uid, day, start_time, end_time):
            conn.rollback()
            return fail(409, "This time overlaps another slot on that day")
        conn.execute(
            """INSERT INTO availability (tutor_id, day, start_time, end_time)
               VALUES (?, ?, ?, ?)""",
            (uid, day, start_time, end_time),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Availability added"), 201


@app.put("/tutor/availability")
@app.put("/tutor/availability/<int:slot_id>")
def update_tutor_availability(slot_id=None):
    uid, error = require_tutor()
    if error:
        return error
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Availability update must be a JSON object")
    if slot_id is None:
        slot_id = data.get("slot_id")
        if isinstance(slot_id, bool) or not isinstance(slot_id, int) or slot_id < 1:
            return fail(400, "A valid slot_id is required")
    parsed, error = parse_availability(data)
    if error:
        return fail(400, error)
    day, start_time, end_time = parsed
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        slot = conn.execute(
            "SELECT subject_id FROM availability WHERE id = ? AND tutor_id = ?",
            (slot_id, uid),
        ).fetchone()
        if not slot:
            conn.rollback()
            return fail(404, "Availability slot not found")
        if has_availability_overlap(conn, uid, day, start_time, end_time, slot_id):
            conn.rollback()
            return fail(409, "This time overlaps another slot on that day")
        subject_id = slot["subject_id"]
        if "subject_id" in data:
            subject_id = data["subject_id"]
            if (
                isinstance(subject_id, bool)
                or not isinstance(subject_id, int)
                or subject_id < 1
            ):
                conn.rollback()
                return fail(400, "A valid subject_id is required")
            assignment = conn.execute(
                """SELECT 1 FROM tutor_subjects
                   WHERE tutor_id = ? AND subject_id = ?""",
                (uid, subject_id),
            ).fetchone()
            if not assignment:
                conn.rollback()
                return fail(400, "Choose a subject from your teaching profile")
        conn.execute(
            """UPDATE availability
               SET subject_id = ?, day = ?, start_time = ?, end_time = ?
               WHERE id = ? AND tutor_id = ?""",
            (subject_id, day, start_time, end_time, slot_id, uid),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Availability updated")


@app.delete("/tutor/availability")
@app.delete("/tutor/availability/<int:slot_id>")
def delete_tutor_availability(slot_id=None):
    uid, error = require_tutor()
    if error:
        return error
    if slot_id is None:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return fail(400, "A slot_id is required")
        slot_id = data.get("slot_id")
        if isinstance(slot_id, bool) or not isinstance(slot_id, int) or slot_id < 1:
            return fail(400, "A valid slot_id is required")
    conn = get_db()
    try:
        cursor = conn.execute(
            "DELETE FROM availability WHERE id = ? AND tutor_id = ?",
            (slot_id, uid),
        )
        if cursor.rowcount == 0:
            return fail(404, "Availability slot not found")
        conn.commit()
    finally:
        conn.close()
    return jsonify(message="Availability removed")


@app.post("/logout")
def logout():
    session.clear()
    return jsonify(message="Logged out")


@app.get("/api/push/config")
def push_config():
    public_key, private_key, subject = push_configuration()
    configured = bool(public_key and private_key and subject)
    response = jsonify(
        configured=configured,
        public_key=public_key if configured else "",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/push/subscription")
def get_push_subscription_status():
    user_id = session.get("uid")
    if not user_id:
        return fail(401, "Not authenticated")
    conn = get_db()
    subscription = conn.execute(
        "SELECT 1 FROM push_subscriptions WHERE user_id = ? LIMIT 1",
        (user_id,),
    ).fetchone()
    conn.close()
    return jsonify(enabled=subscription is not None)


@app.post("/api/push/subscription")
def save_push_subscription():
    user_id = session.get("uid")
    if not user_id:
        return fail(401, "Not authenticated")
    public_key, private_key, subject = push_configuration()
    if not all((public_key, private_key, subject)):
        return fail(503, "Browser push notifications are not configured")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Push subscription must be a JSON object")
    endpoint = data.get("endpoint")
    keys = data.get("keys")
    try:
        parsed_endpoint = urlsplit(endpoint) if isinstance(endpoint, str) else None
        endpoint_port = parsed_endpoint.port if parsed_endpoint else None
    except ValueError:
        parsed_endpoint = None
        endpoint_port = None
    endpoint_host = parsed_endpoint.hostname if parsed_endpoint else None
    trusted_push_host = bool(
        endpoint_host
        and (
            endpoint_host == "fcm.googleapis.com"
            or endpoint_host.endswith(
                (".push.services.mozilla.com", ".notify.windows.com")
            )
            or endpoint_host == "web.push.apple.com"
        )
    )
    if (
        not isinstance(endpoint, str)
        or len(endpoint) > 2048
        or not parsed_endpoint
        or parsed_endpoint.scheme != "https"
        or not parsed_endpoint.path
        or parsed_endpoint.username is not None
        or parsed_endpoint.password is not None
        or parsed_endpoint.fragment
        or endpoint_port not in (None, 443)
        or not trusted_push_host
        or not isinstance(keys, dict)
        or not isinstance(keys.get("p256dh"), str)
        or not keys["p256dh"]
        or len(keys["p256dh"]) > 256
        or not isinstance(keys.get("auth"), str)
        or not keys["auth"]
        or len(keys["auth"]) > 256
    ):
        return fail(400, "Invalid browser push subscription")
    conn = get_db()
    user = conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        conn.close()
        session.clear()
        return fail(401, "Not authenticated")
    conn.execute(
        """INSERT INTO push_subscriptions (user_id, endpoint, subscription_json)
           VALUES (?, ?, ?)
           ON CONFLICT(endpoint) DO UPDATE SET
               user_id = excluded.user_id,
               subscription_json = excluded.subscription_json""",
        (user_id, endpoint, json.dumps(data)),
    )
    conn.commit()
    conn.close()
    response = jsonify(message="Browser notifications enabled")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.delete("/api/push/subscription")
def delete_push_subscription():
    user_id = session.get("uid")
    if not user_id:
        return fail(401, "Not authenticated")
    conn = get_db()
    conn.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    response = jsonify(message="Browser notifications disabled")
    response.headers["Cache-Control"] = "no-store"
    return response


@sock.route("/ws/chat")
def realtime_chat(websocket):
    user_id = session.get("uid")
    if not user_id:
        websocket.close(reason="Authentication required")
        return
    conn = get_db()
    user = conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    if not user:
        session.clear()
        websocket.close(reason="Authentication required")
        return

    add_client(user_id, websocket)
    try:
        websocket.send(json.dumps({"type": "connected"}))
        while websocket.receive() is not None:
            pass
    except Exception:
        app.logger.warning(
            "Realtime chat connection ended for user %s", user_id, exc_info=True
        )
    finally:
        remove_client(user_id, websocket)


@app.get("/api/session-requests/<int:request_id>/video-config")
def video_call_configuration(request_id):
    user_id = session.get("uid")
    if not user_id:
        return fail(401, "Not authenticated")
    conn = get_db()
    session_request = get_accepted_session_request(conn, request_id, user_id)
    conn.close()
    if not session_request:
        return fail(404, "Accepted session not found")
    stun_urls = [
        value.strip()
        for value in os.environ.get("STUN_URLS", "").split(",")
        if value.strip()
    ]
    turn_urls = [
        value.strip()
        for value in os.environ.get("TURN_URLS", "").split(",")
        if value.strip()
    ]
    turn_secret = os.environ.get("TURN_SHARED_SECRET", "").strip()
    if turn_urls and not turn_secret:
        return fail(503, "TURN_URLS is configured without TURN_SHARED_SECRET")
    ice_servers = []
    if stun_urls:
        ice_servers.append({"urls": stun_urls})
    if turn_urls:
        expires = int(datetime.now(timezone.utc).timestamp()) + 600
        username = f"{expires}:{user_id}:{request_id}"
        credential = base64.b64encode(
            hmac.new(
                turn_secret.encode("utf-8"),
                username.encode("utf-8"),
                hashlib.sha1,
            ).digest()
        ).decode("ascii")
        ice_servers.append(
            {
                "urls": turn_urls,
                "username": username,
                "credential": credential,
            }
        )
    response = jsonify(
        ice_servers=ice_servers,
        turn_configured=bool(turn_urls),
        is_tutor=session_request["tutor_id"] == user_id,
        peer_id=(
            session_request["learner_id"]
            if session_request["tutor_id"] == user_id
            else session_request["tutor_id"]
        ),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/session-requests/<int:request_id>/call-messages")
def list_video_call_messages(request_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    if not get_accepted_session_request(conn, request_id, uid):
        conn.close()
        return fail(404, "Accepted session not found")
    rows = conn.execute(
        """SELECT call_messages.id, call_messages.sender_id,
                  CASE WHEN call_messages.sender_id = ? THEN 1 ELSE 0 END AS is_own,
                  users.full_name AS sender_name, call_messages.content,
                  call_messages.sent_at
           FROM call_messages
           JOIN users ON users.id = call_messages.sender_id
           WHERE call_messages.session_request_id = ?
           ORDER BY call_messages.sent_at, call_messages.id""",
        (uid, request_id),
    ).fetchall()
    conn.close()
    response = jsonify(messages=[dict(row) for row in rows])
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/session-requests/<int:request_id>/call-messages")
def send_video_call_message(request_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Message must be a JSON object")
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return fail(400, "Message cannot be empty")
    content = content.strip()
    if len(content) > MAX_MESSAGE_LENGTH:
        return fail(400, f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer")
    conn = get_db()
    session_request = get_accepted_session_request(conn, request_id, uid)
    if not session_request:
        conn.close()
        return fail(404, "Accepted session not found")
    cursor = conn.execute(
        """INSERT INTO call_messages (session_request_id, sender_id, content)
           VALUES (?, ?, ?)""",
        (request_id, uid, content),
    )
    conn.commit()
    row = conn.execute(
        """SELECT call_messages.id, call_messages.sender_id,
                  CASE WHEN call_messages.sender_id = ? THEN 1 ELSE 0 END AS is_own,
                  users.full_name AS sender_name, call_messages.content,
                  call_messages.sent_at
           FROM call_messages
           JOIN users ON users.id = call_messages.sender_id
           WHERE call_messages.id = ?""",
        (uid, cursor.lastrowid),
    ).fetchone()
    conn.close()
    response = jsonify(message=dict(row))
    response.status_code = 201
    response.headers["Cache-Control"] = "no-store"
    return response


@sock.route("/ws/calls/<int:request_id>")
def realtime_video_call(websocket, request_id):
    user_id = session.get("uid")
    if not user_id:
        websocket.close(reason="Authentication required")
        return
    origin = request.headers.get("Origin")
    if origin:
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme not in ("http", "https")
            or parsed_origin.netloc.casefold() != request.host.casefold()
            or parsed_origin.username is not None
            or parsed_origin.password is not None
        ):
            websocket.close(reason="Origin not allowed")
            return
    conn = get_db()
    session_request = get_accepted_session_request(conn, request_id, user_id)
    conn.close()
    if not session_request:
        websocket.close(reason="Accepted session required")
        return
    peer_id = (
        session_request["learner_id"]
        if session_request["tutor_id"] == user_id
        else session_request["tutor_id"]
    )
    peer_present = add_call_client(request_id, user_id, websocket)
    try:
        websocket.send(
            json.dumps(
                {
                    "type": "connected",
                    "is_tutor": session_request["tutor_id"] == user_id,
                    "peer_present": peer_present,
                }
            )
        )
        while True:
            raw_message = websocket.receive()
            if raw_message is None:
                break
            if not isinstance(raw_message, str) or len(raw_message) > 16000:
                websocket.close(reason="Invalid signaling message")
                break
            try:
                message = json.loads(raw_message)
            except json.JSONDecodeError:
                websocket.close(reason="Invalid signaling message")
                break
            if not isinstance(message, dict):
                websocket.close(reason="Invalid signaling message")
                break
            event_type = message.get("type")
            payload = message.get("payload")
            if event_type in ("offer", "answer"):
                if (
                    not isinstance(payload, dict)
                    or not isinstance(payload.get("sdp"), str)
                    or len(payload["sdp"]) > 12000
                    or payload.get("type") != event_type
                ):
                    websocket.close(reason="Invalid session description")
                    break
            elif event_type == "ice-candidate":
                if payload is not None and (
                    not isinstance(payload, dict)
                    or not isinstance(payload.get("candidate"), str)
                    or len(payload["candidate"]) > 5000
                ):
                    websocket.close(reason="Invalid ICE candidate")
                    break
            elif event_type != "hangup":
                websocket.close(reason="Unsupported signaling message")
                break
            send_call_signal(
                request_id,
                user_id,
                peer_id,
                {"type": event_type, "payload": payload},
            )
    except Exception:
        app.logger.warning(
            "Video call signaling connection ended for user %s",
            user_id,
            exc_info=True,
        )
    finally:
        remove_call_client(request_id, user_id, websocket)


@app.post("/conversations")
def create_conversation():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return fail(400, "Conversation must be a JSON object")
    other_user_id = data.get("other_user_id")
    if isinstance(other_user_id, bool) or not isinstance(other_user_id, int) or other_user_id < 1:
        return fail(400, "A valid other_user_id is required")
    if other_user_id == uid:
        return fail(400, "You cannot start a conversation with yourself")

    user_1_id, user_2_id = sorted((uid, other_user_id))
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        other_user = conn.execute(
            "SELECT id FROM users WHERE id = ?", (other_user_id,)
        ).fetchone()
        if not other_user:
            conn.rollback()
            return fail(404, "User not found")
        insert_cursor = conn.execute(
            """INSERT OR IGNORE INTO conversations (user_1_id, user_2_id)
               VALUES (?, ?)""",
            (user_1_id, user_2_id),
        )
        created = insert_cursor.rowcount == 1
        conversation = conn.execute(
            """SELECT id, user_1_id, user_2_id, created_at
               FROM conversations WHERE user_1_id = ? AND user_2_id = ?""",
            (user_1_id, user_2_id),
        ).fetchone()
        conn.commit()
    finally:
        conn.close()
    response = jsonify(
        id=conversation["id"],
        user_1_id=conversation["user_1_id"],
        user_2_id=conversation["user_2_id"],
        created_at=conversation["created_at"],
    )
    response.status_code = 201 if created else 200
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/conversations")
def list_conversations():
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    rows = conn.execute(
        """SELECT conversations.id, conversations.created_at,
                  other_user.id AS other_user_id,
                  other_user.full_name AS other_user_name,
                  other_user.profile_photo AS other_user_profile_photo,
                  substr(latest.content, 1, 160) AS latest_message,
                  latest.sent_at AS latest_sent_at,
                  (SELECT COUNT(*) FROM messages AS unread
                   WHERE unread.conversation_id = conversations.id
                     AND unread.sender_id != ?
                     AND unread.read_at IS NULL) AS unread_count
           FROM conversations
           JOIN users AS other_user
             ON other_user.id = CASE
                 WHEN conversations.user_1_id = ? THEN conversations.user_2_id
                 ELSE conversations.user_1_id END
           LEFT JOIN messages AS latest
             ON latest.id = (
                 SELECT message.id FROM messages AS message
                 WHERE message.conversation_id = conversations.id
                 ORDER BY message.sent_at DESC, message.id DESC LIMIT 1
             )
           WHERE conversations.user_1_id = ? OR conversations.user_2_id = ?
           ORDER BY COALESCE(latest.sent_at, conversations.created_at) DESC,
                    latest.id DESC, conversations.id DESC""",
        (uid, uid, uid, uid),
    ).fetchall()
    conn.close()
    response = jsonify(
        conversations=[
            {
                "id": row["id"],
                "other_user_id": row["other_user_id"],
                "other_user_name": row["other_user_name"],
                "has_profile_photo": row["other_user_profile_photo"] is not None,
                "latest_message": row["latest_message"],
                "latest_sent_at": row["latest_sent_at"],
                "created_at": row["created_at"],
                "unread_count": row["unread_count"],
            }
            for row in rows
        ]
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/users/<int:user_id>/photo")
def conversation_user_photo(user_id):
    viewer_id = session.get("uid")
    conn = get_db()
    user = conn.execute(
        "SELECT id, role, profile_photo FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if not user:
        conn.close()
        return fail(404, "User profile not found")

    is_public_tutor = user["role"] in ("tutor", "both")
    if not is_public_tutor:
        if not viewer_id:
            conn.close()
            return fail(401, "Not authenticated")
        is_conversation_participant = conn.execute(
            """SELECT 1 FROM conversations
               WHERE (user_1_id = ? AND user_2_id = ?)
                  OR (user_1_id = ? AND user_2_id = ?)""",
            (viewer_id, user_id, user_id, viewer_id),
        ).fetchone()
        can_view_requested_learner = conn.execute(
            """SELECT 1 FROM session_requests
               WHERE tutor_id = ? AND learner_id = ?""",
            (viewer_id, user_id),
        ).fetchone()
        if not is_conversation_participant and not can_view_requested_learner:
            conn.close()
            return fail(404, "User profile not found")
    conn.close()
    response = profile_photo_response(user["profile_photo"])
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/conversations/<int:conversation_id>/messages")
def list_messages(conversation_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    conversation = get_user_conversation(conn, conversation_id, uid)
    if not conversation:
        conn.close()
        return fail(404, "Conversation not found")
    rows = conn.execute(
        """SELECT messages.id, messages.sender_id,
                  CASE WHEN messages.sender_id = ? THEN 1 ELSE 0 END AS is_own,
                  users.full_name AS sender_name,
                  CASE WHEN messages.image_mime_type IS NOT NULL AND messages.content = '[Image]'
                       THEN '' ELSE messages.content END AS content,
                  messages.image_mime_type IS NOT NULL AS has_image,
                  messages.sent_at, messages.read_at
           FROM messages JOIN users ON users.id = messages.sender_id
           WHERE messages.conversation_id = ?
           ORDER BY messages.sent_at, messages.id""",
        (uid, conversation_id),
    ).fetchall()
    conn.close()
    response = jsonify(messages=[dict(row) for row in rows])
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/conversations/<int:conversation_id>/messages/<int:message_id>/image")
def get_message_image(conversation_id, message_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    if not get_user_conversation(conn, conversation_id, uid):
        conn.close()
        return fail(404, "Conversation not found")
    image = conn.execute(
        """SELECT image_data, image_mime_type FROM messages
           WHERE id = ? AND conversation_id = ? AND image_data IS NOT NULL""",
        (message_id, conversation_id),
    ).fetchone()
    conn.close()
    if not image:
        return fail(404, "Image not found")
    response = send_file(io.BytesIO(image["image_data"]), mimetype=image["image_mime_type"])
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.post("/conversations/<int:conversation_id>/messages")
def send_message(conversation_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    image_file = None
    if request.is_json:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return fail(400, "Message must be a JSON object")
        content = data.get("content", "")
    else:
        content = request.form.get("content", "")
        image_file = request.files.get("image")
    if not isinstance(content, str):
        return fail(400, "Message text must be a string")
    content = content.strip()
    if len(content) > MAX_MESSAGE_LENGTH:
        return fail(400, f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer")
    image_data = None
    image_mime_type = None
    if image_file and image_file.filename:
        image_data = image_file.read(MAX_CHAT_IMAGE_BYTES + 1)
        if not image_data:
            return fail(400, "The selected image is empty")
        if len(image_data) > MAX_CHAT_IMAGE_BYTES:
            return fail(413, "Images must be 4 MB or smaller")
        image_mime_type = detect_chat_image_mime(image_data)
        if not image_mime_type:
            return fail(400, "Choose a JPEG, PNG, or WebP image")
    if not content and not image_data:
        return fail(400, "Write a message or choose an image")
    stored_content = content or "[Image]"

    conn = get_db()
    conversation = get_user_conversation(conn, conversation_id, uid)
    if not conversation:
        conn.close()
        return fail(404, "Conversation not found")
    cursor = conn.execute(
        """INSERT INTO messages
           (conversation_id, sender_id, content, image_data, image_mime_type)
           VALUES (?, ?, ?, ?, ?)""",
        (conversation_id, uid, stored_content, image_data, image_mime_type),
    )
    conn.commit()
    row = conn.execute(
        """SELECT messages.id, messages.sender_id,
                  CASE WHEN messages.sender_id = ? THEN 1 ELSE 0 END AS is_own,
                  users.full_name AS sender_name,
                  CASE WHEN messages.image_mime_type IS NOT NULL AND messages.content = '[Image]'
                       THEN '' ELSE messages.content END AS content,
                  messages.image_mime_type IS NOT NULL AS has_image,
                  messages.sent_at, messages.read_at
           FROM messages JOIN users ON users.id = messages.sender_id
           WHERE messages.id = ?""",
        (uid, cursor.lastrowid),
    ).fetchone()
    conn.close()
    recipient_id = (
        conversation["user_2_id"]
        if conversation["user_1_id"] == uid
        else conversation["user_1_id"]
    )
    send_to_user(
        recipient_id,
        {"type": "new_message", "conversation_id": conversation_id},
    )
    Thread(
        target=send_message_notifications,
        args=(recipient_id, row["id"]),
        daemon=True,
    ).start()
    response = jsonify(message=dict(row))
    response.status_code = 201
    response.headers["Cache-Control"] = "no-store"
    return response


@app.put("/conversations/<int:conversation_id>/read")
def mark_conversation_read(conversation_id):
    uid = session.get("uid")
    if not uid:
        return fail(401, "Not authenticated")
    conn = get_db()
    conversation = get_user_conversation(conn, conversation_id, uid)
    if not conversation:
        conn.close()
        return fail(404, "Conversation not found")
    cursor = conn.execute(
        """UPDATE messages SET read_at = strftime('%Y-%m-%d %H:%M:%f', 'now')
           WHERE conversation_id = ? AND sender_id != ? AND read_at IS NULL""",
        (conversation_id, uid),
    )
    conn.commit()
    updated_count = cursor.rowcount
    conn.close()
    response = jsonify(message="Conversation marked as read", updated_count=updated_count)
    response.headers["Cache-Control"] = "no-store"
    return response


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", 3000))
    # Listen on the local network so the development app can be opened from a
    # phone or tablet on the same Wi-Fi network.
    app.run(
        host=host,
        port=port,
        debug=bool(os.environ.get("FLASK_DEBUG")),
    )
