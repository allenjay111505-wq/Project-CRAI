import io
import json
import os
import re
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import quizzes


SOURCE_TEXT = (
    "Photosynthesis converts light energy into chemical energy in plants. "
    "Chlorophyll absorbs light, primarily in the blue and red wavelengths."
)
MC_EVIDENCE = (
    "Photosynthesis converts light energy into chemical energy in plants."
)
ID_EVIDENCE = (
    "Chlorophyll absorbs light, primarily in the blue and red wavelengths."
)


def provider_response(request, **kwargs):
    request_payload = json.loads(request.data)
    prompt = request_payload["contents"][0]["parts"][0]["text"]
    counts = re.search(
        r"Create exactly (\d+) Test 1 multiple-choice questions and "
        r"(\d+) Test 2 identification questions",
        prompt,
    )
    multiple_choice_count, identification_count = map(int, counts.groups())
    generated = {
        "test1": [
            {
                "question": "What does photosynthesis convert light energy into?",
                "options": [
                    "chemical energy",
                    "thermal energy",
                    "sound energy",
                    "electrical energy",
                ],
                "answer": 0,
                "evidence": MC_EVIDENCE,
            }
            for _ in range(multiple_choice_count)
        ],
        "test2": [
            {
                "question": "Which pigment absorbs light?",
                "answer": "Chlorophyll",
                "evidence": ID_EVIDENCE,
            }
            for _ in range(identification_count)
        ],
    }
    return io.BytesIO(
        json.dumps(
            {"candidates": [{"content": {"parts": [{"text": json.dumps(generated)}]}}]}
        ).encode("utf-8")
    )


class QuizEvidenceTests(unittest.TestCase):
    def test_bad_model_quote_is_replaced_with_exact_source_sentence(self):
        evidence = quizzes._require_source_evidence(
            "chemical energy", "A paraphrased but inaccurate quote.", SOURCE_TEXT
        )
        self.assertIn(evidence, SOURCE_TEXT)
        self.assertIn("chemical energy", evidence)

    def test_answer_not_found_in_source_is_rejected(self):
        with self.assertRaises(quizzes.QuizGenerationError):
            quizzes._require_source_evidence(
                "invented answer", "invented answer", SOURCE_TEXT
            )


class QuizGenerationBatchTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_six_questions_use_one_request_and_keep_positions(self):
        with patch("quizzes.urlopen", side_effect=provider_response) as provider:
            questions = quizzes.generate_questions(SOURCE_TEXT, 3, 3)

        self.assertEqual(provider.call_count, 1)
        self.assertEqual(len([q for q in questions if q["test_number"] == 1]), 3)
        self.assertEqual(len([q for q in questions if q["test_number"] == 2]), 3)
        self.assertEqual(
            [q["position"] for q in questions if q["test_number"] == 1],
            [1, 2, 3],
        )
        self.assertEqual(
            [q["position"] for q in questions if q["test_number"] == 2],
            [1, 2, 3],
        )

    def test_five_of_each_type_generate_in_two_batches(self):
        with patch("quizzes.urlopen", side_effect=provider_response) as provider:
            questions = quizzes.generate_questions(SOURCE_TEXT, 5, 5)

        self.assertEqual(provider.call_count, 2)
        batch_counts = []
        for call in provider.call_args_list:
            prompt = json.loads(call.args[0].data)["contents"][0]["parts"][0]["text"]
            counts = re.search(
                r"Create exactly (\d+) Test 1 multiple-choice questions and "
                r"(\d+) Test 2 identification questions",
                prompt,
            )
            batch_counts.append(tuple(map(int, counts.groups())))
        self.assertEqual(batch_counts, [(3, 3), (2, 2)])
        for test_number in (1, 2):
            test_questions = [q for q in questions if q["test_number"] == test_number]
            self.assertEqual(len(test_questions), 5)
            self.assertEqual([q["position"] for q in test_questions], list(range(1, 6)))

    def test_request_timeout_falls_back_to_the_faster_model(self):
        requests = []

        def timeout_once(request, timeout):
            requests.append(request)
            if len(requests) == 1:
                raise URLError(TimeoutError("request timed out"))
            return provider_response(request)

        with patch("quizzes.urlopen", side_effect=timeout_once) as provider:
            questions = quizzes.generate_questions(SOURCE_TEXT, 3, 3)

        self.assertEqual(len(questions), 6)
        self.assertEqual(provider.call_count, 2)
        self.assertIn("gemini-3.8-flash", requests[0].full_url)
        self.assertIn(
            "gemini-3.5-flash-lite", requests[1].full_url
        )

    def test_rate_limit_error_explains_quota(self):
        rate_limited = HTTPError(
            "https://generativelanguage.googleapis.com/",
            429,
            "Resource exhausted",
            {},
            io.BytesIO(b"{}"),
        )
        with patch("quizzes.urlopen", side_effect=rate_limited):
            with self.assertRaises(quizzes.QuizGenerationUnavailable) as context:
                quizzes.generate_questions(SOURCE_TEXT, 3, 3)

        self.assertIn("rate limit or usage quota", str(context.exception))

    def test_primary_model_rate_limit_falls_back_to_available_model(self):
        requests = []

        def rate_limit_primary(request, timeout):
            requests.append(request)
            if len(requests) == 1:
                raise HTTPError(
                    request.full_url,
                    429,
                    "Resource exhausted",
                    {},
                    io.BytesIO(b"{}"),
                )
            return provider_response(request)

        with patch("quizzes.urlopen", side_effect=rate_limit_primary):
            questions = quizzes.generate_questions(SOURCE_TEXT, 3, 3)

        self.assertEqual(len(questions), 6)
        self.assertEqual(len(requests), 2)
        self.assertIn("gemini-3.8-flash", requests[0].full_url)
        self.assertIn("gemini-3.5-flash-lite", requests[1].full_url)

    def test_larger_quizzes_are_generated_in_three_question_batches(self):
        with patch("quizzes.urlopen", side_effect=provider_response) as provider:
            questions = quizzes.generate_questions(SOURCE_TEXT, 7, 7)

        self.assertEqual(provider.call_count, 3)
        self.assertEqual(
            [
                tuple(
                    map(
                        int,
                        re.search(
                            r"Create exactly (\d+) Test 1 multiple-choice questions and "
                            r"(\d+) Test 2 identification questions",
                            json.loads(call.args[0].data)["contents"][0]["parts"][0]["text"],
                        ).groups(),
                    )
                )
                for call in provider.call_args_list
            ],
            [(3, 3), (3, 3), (1, 1)],
        )
        for test_number in (1, 2):
            test_questions = [q for q in questions if q["test_number"] == test_number]
            self.assertEqual(len(test_questions), 7)
            self.assertEqual([q["position"] for q in test_questions], list(range(1, 8)))

    def test_generation_counts_are_limited_to_ten_total(self):
        counts, error = quizzes._parse_question_counts(
            {"multiple_choice_count": 5, "identification_count": 5}
        )
        self.assertEqual(counts, (5, 5))
        self.assertIsNone(error)

        for multiple_choice_count, identification_count in ((6, 5), (10, 1)):
            counts, error = quizzes._parse_question_counts(
                {
                    "multiple_choice_count": multiple_choice_count,
                    "identification_count": identification_count,
                }
            )
            self.assertIsNone(counts)
            self.assertEqual(
                error,
                "A quiz can contain at most 10 questions total across both types",
            )
