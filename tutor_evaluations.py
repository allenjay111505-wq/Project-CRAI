from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request, session

from db import get_db
from session_requests import _slot_datetime

tutor_evaluations_bp = Blueprint("tutor_evaluations", __name__)

EVALUATION_CATEGORIES = [
    {
        "key": "subject_knowledge",
        "label": "Subject Knowledge",
        "description": "Accuracy, understanding, and confidence with the subject.",
        "questions": [
            "Does the tutor demonstrate a strong understanding of the subject?",
            "Does the tutor provide accurate and relevant information?",
            "Can the tutor answer questions related to the subject confidently?",
        ],
    },
    {
        "key": "teaching_effectiveness",
        "label": "Teaching Effectiveness",
        "description": "Clear explanations, helpful examples, and checking your understanding.",
        "questions": [
            "Does the tutor explain concepts in a clear and understandable manner?",
            "Does the tutor provide helpful examples when explaining difficult topics?",
            "Does the tutor ensure that you understand the lesson before moving forward?",
        ],
    },
    {
        "key": "communication_skills",
        "label": "Communication Skills",
        "description": "Clear communication, listening, and learner participation.",
        "questions": [
            "Does the tutor communicate ideas clearly?",
            "Does the tutor actively listen to your questions and concerns?",
            "Does the tutor encourage you to participate in discussions?",
        ],
    },
    {
        "key": "patience_approachability",
        "label": "Patience and Approachability",
        "description": "Patience, comfort asking questions, and willingness to explain again.",
        "questions": [
            "Does the tutor remain patient when you have difficulty understanding a lesson?",
            "Does the tutor make you feel comfortable asking questions?",
            "Does the tutor willingly explain concepts again when needed?",
        ],
    },
    {
        "key": "punctuality_professionalism",
        "label": "Punctuality and Professionalism",
        "description": "Punctuality, preparedness, and respectful conduct.",
        "questions": [
            "Does the tutor arrive on time for scheduled sessions?",
            "Does the tutor demonstrate preparedness for the tutoring session?",
            "Does the tutor maintain respectful and professional behavior throughout the session?",
        ],
    },
]
RATING_LABELS = {
    "5": "Strongly agree",
    "4": "Agree",
    "3": "Neutral",
    "2": "Disagree",
    "1": "Strongly disagree",
}
SESSION_DURATION = timedelta(hours=1)


def effectiveness_summary(conn, tutor_id):
    rows = conn.execute(
        """SELECT responses.category_key, AVG(responses.rating) AS average_rating,
                  COUNT(DISTINCT evaluations.id) AS evaluation_count
           FROM tutor_evaluation_responses AS responses
           JOIN tutor_evaluations AS evaluations ON evaluations.id = responses.evaluation_id
           WHERE evaluations.tutor_id = ?
           GROUP BY responses.category_key""",
        (tutor_id,),
    ).fetchall()
    category_averages = {row["category_key"]: row["average_rating"] for row in rows}
    evaluation_count = max((row["evaluation_count"] for row in rows), default=0)
    overall = (
        round(sum(category_averages.values()) / len(category_averages) / 5 * 100, 2)
        if category_averages else None
    )
    return {
        "evaluation_count": evaluation_count,
        "overall_percent": overall,
        "categories": [
            {
                "key": category["key"],
                "label": category["label"],
                "description": category["description"],
                "percentage": round(category_averages[category["key"]] / 5 * 100, 2)
                if category["key"] in category_averages else None,
            }
            for category in EVALUATION_CATEGORIES
        ],
    }


def _evaluation_context(conn, request_id, learner_id):
    row = conn.execute(
        """SELECT id, tutor_id, learner_id, requested_subject_id, status, scheduled_for,
                  timezone_offset_minutes
           FROM session_requests WHERE id = ? AND learner_id = ?""",
        (request_id, learner_id),
    ).fetchone()
    if not row or row["status"] != "accepted":
        return None, None
    existing = conn.execute(
        "SELECT id, created_at FROM tutor_evaluations WHERE session_request_id = ?",
        (request_id,),
    ).fetchone()
    offset = row["timezone_offset_minutes"]
    offset = -480 if offset is None else offset
    start = _slot_datetime(row["scheduled_for"], offset)
    eligible_at = None
    if start:
        eligible_at = start + SESSION_DURATION
        local_start = start.astimezone(timezone(timedelta(minutes=-offset)))
        slot = conn.execute(
            """SELECT end_time FROM availability
               WHERE tutor_id = ? AND subject_id = ? AND day = ? AND start_time = ?
               ORDER BY id LIMIT 1""",
            (
                row["tutor_id"], row["requested_subject_id"],
                local_start.strftime("%A"), local_start.strftime("%H:%M"),
            ),
        ).fetchone()
        if slot:
            local_end = datetime.combine(
                local_start.date(), datetime.strptime(slot["end_time"], "%H:%M").time()
            )
            if local_end <= local_start:
                local_end += timedelta(days=1)
            eligible_at = _slot_datetime(local_end.strftime("%Y-%m-%dT%H:%M"), offset)
    eligible = bool(eligible_at and datetime.now(timezone.utc) >= eligible_at)
    return row, {
        "eligible": eligible,
        "submitted": existing is not None,
        "submitted_at": existing["created_at"] if existing else None,
        "eligible_at": eligible_at.isoformat() if eligible_at else None,
        "ratings": RATING_LABELS,
        "categories": EVALUATION_CATEGORIES,
    }


@tutor_evaluations_bp.get("/api/session-requests/<int:request_id>/evaluation")
def get_session_evaluation(request_id):
    learner_id = session.get("uid")
    if not learner_id:
        return jsonify(error="Not authenticated"), 401
    conn = get_db()
    row, evaluation = _evaluation_context(conn, request_id, learner_id)
    conn.close()
    if not row:
        return jsonify(error="Only the learner in an accepted session can evaluate its tutor"), 403
    response = jsonify(evaluation)
    response.headers["Cache-Control"] = "no-store"
    return response


@tutor_evaluations_bp.post("/api/session-requests/<int:request_id>/evaluation")
def submit_session_evaluation(request_id):
    learner_id = session.get("uid")
    if not learner_id:
        return jsonify(error="Not authenticated"), 401
    data = request.get_json(silent=True)
    ratings = data.get("ratings") if isinstance(data, dict) else None
    required_keys = {
        f"{category['key']}_{index}"
        for category in EVALUATION_CATEGORIES
        for index in range(1, len(category["questions"]) + 1)
    }
    if not isinstance(ratings, dict) or set(ratings) != required_keys:
        return jsonify(error="Please answer all 15 evaluation questions"), 400
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value not in range(1, 6)
        for value in ratings.values()
    ):
        return jsonify(error="Choose a rating from 1 to 5 for every question"), 400

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row, evaluation = _evaluation_context(conn, request_id, learner_id)
        if not row:
            conn.rollback()
            return jsonify(error="Only the learner in an accepted session can evaluate its tutor"), 403
        if evaluation["submitted"]:
            conn.rollback()
            return jsonify(error="You have already evaluated this session"), 409
        if not evaluation["eligible"]:
            conn.rollback()
            return jsonify(error="The evaluation opens after the scheduled session has ended"), 409
        cursor = conn.execute(
            """INSERT INTO tutor_evaluations (session_request_id, tutor_id, learner_id)
               VALUES (?, ?, ?)""",
            (request_id, row["tutor_id"], learner_id),
        )
        evaluation_id = cursor.lastrowid
        for category in EVALUATION_CATEGORIES:
            for index in range(1, len(category["questions"]) + 1):
                question_key = f"{category['key']}_{index}"
                conn.execute(
                    """INSERT INTO tutor_evaluation_responses
                       (evaluation_id, category_key, question_key, rating)
                       VALUES (?, ?, ?, ?)""",
                    (evaluation_id, category["key"], question_key, ratings[question_key]),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return jsonify(message="Thank you for sharing your evaluation."), 201
