import os
import tempfile
import unittest
import uuid
from xml.etree import ElementTree

_database_dir = tempfile.TemporaryDirectory()
os.environ["DB_FILE"] = os.path.join(_database_dir.name, "test.db")

from app import app
from db import get_db


class PublicTutorProfileTestCase(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        conn = get_db()
        conn.execute("DELETE FROM tutor_rates")
        conn.execute("DELETE FROM availability")
        conn.execute("DELETE FROM tutor_subjects")
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM subjects")
        conn.commit()
        conn.close()

    def create_user(self, role="tutor", email=None):
        email = email or f"{role}@example.com"
        response = self.client.post(
            "/register",
            json={
                "full_name": "Public Tutor",
                "email": email,
                "student_id": "TEST-1",
                "course": "BSCS",
                "year_level": 1,
                "password": "Password123!",
                "role": role,
            },
        )
        self.assertEqual(response.status_code, 201)
        conn = get_db()
        user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        conn.close()
        return user["id"]

    def test_profile_page_is_available_by_tutor_id(self):
        tutor_id = self.create_user()
        response = self.client.get(f"/tutors/{tutor_id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"publicTutorSubjects", response.data)
        self.assertIn(b"publicTutorDays", response.data)
        self.assertIn(b"publicTutorTimes", response.data)
        self.assertIn(b"openPublicTutorMaterials", response.data)
        self.assertIn(b"tutorProfileTableSection", response.data)
        self.assertIn(b"profileTutorTableBody", response.data)
        self.assertIn(b"<th scope=\"col\">Subject</th>", response.data)
        self.assertIn(b"<th scope=\"col\">Day of week</th>", response.data)
        self.assertIn(b"<th scope=\"col\">Specific time</th>", response.data)
        self.assertIn(b"<th scope=\"col\">Learning materials</th>", response.data)
        self.assertIn(b"resourceUploadForm", response.data)
        self.assertIn(b'Save subject and availability', response.data)
        self.assertNotIn(b'tutorSubjectForm', response.data)
        tutor_profile_close = response.data.index(b'id="tutorPublicProfile"')
        materials_dialog = response.data.index(b'id="learningMaterialsDialog"')
        self.assertLess(tutor_profile_close, materials_dialog)
        self.assertRegex(
            response.data,
            rb'</section>\s*</div>\s*<div id="learningMaterialsDialog"',
        )
        self.assertIn(b"tutorSearchName", response.data)
        self.assertNotIn(b"tutorSearchDay", response.data)
        self.assertNotIn(b"tutorSearchRate", response.data)
        self.assertIn(b"Message tutor", response.data)
        response.close()

    def test_empty_tutor_profile_returns_empty_lists_and_free_rate(self):
        tutor_id = self.create_user()
        response = self.client.get(f"/api/tutors/{tutor_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "id": tutor_id,
                "full_name": "Public Tutor",
                "has_profile_photo": False,
                "subjects": [],
                "availability": [],
                "is_free": True,
                "rate_per_hour": None,
            },
        )

    def test_profile_contains_sorted_public_details_without_private_data(self):
        tutor_id = self.create_user("both")
        conn = get_db()
        calculus_id = conn.execute(
            "INSERT INTO subjects (subject_name) VALUES ('Calculus')"
        ).lastrowid
        algebra_id = conn.execute(
            "INSERT INTO subjects (subject_name) VALUES ('Algebra')"
        ).lastrowid
        conn.executemany(
            "INSERT INTO tutor_subjects (tutor_id, subject_id) VALUES (?, ?)",
            [(tutor_id, calculus_id), (tutor_id, algebra_id)],
        )
        conn.executemany(
            """INSERT INTO availability (tutor_id, day, start_time, end_time)
               VALUES (?, ?, ?, ?)""",
            [
                (tutor_id, "Wednesday", "13:00", "14:00"),
                (tutor_id, "Monday", "10:00", "11:00"),
                (tutor_id, "Monday", "09:00", "10:00"),
            ],
        )
        conn.execute(
            "INSERT INTO tutor_rates (tutor_id, rate_per_hour) VALUES (?, ?)",
            (tutor_id, 22.5),
        )
        conn.commit()
        conn.close()

        response = self.client.get(f"/api/tutors/{tutor_id}")
        self.assertEqual(response.status_code, 200)
        profile = response.get_json()
        self.assertEqual(profile["subjects"], ["Algebra", "Calculus"])
        self.assertEqual(
            [(slot["day"], slot["start_time"]) for slot in profile["availability"]],
            [("Monday", "09:00"), ("Monday", "10:00"), ("Wednesday", "13:00")],
        )
        self.assertEqual(profile["rate_per_hour"], 22.5)
        self.assertFalse(profile["is_free"])
        self.assertNotIn("email", profile)
        self.assertNotIn("student_id", profile)
        self.assertNotIn("password_hash", profile)

    def test_public_tutor_profile_reports_and_serves_profile_photo(self):
        tutor_id = self.create_user()
        filename = f"{uuid.uuid4().hex}.png"
        image = b"\x89PNG\r\n\x1a\npublic tutor photo"
        with tempfile.TemporaryDirectory() as upload_dir:
            previous_dir = app.config["PROFILE_PHOTO_DIR"]
            app.config["PROFILE_PHOTO_DIR"] = upload_dir
            try:
                with open(os.path.join(upload_dir, filename), "wb") as photo:
                    photo.write(image)
                conn = get_db()
                conn.execute(
                    "UPDATE users SET profile_photo = ? WHERE id = ?",
                    (filename, tutor_id),
                )
                conn.commit()
                conn.close()

                profile = self.client.get(f"/api/tutors/{tutor_id}").get_json()
                self.assertTrue(profile["has_profile_photo"])
                public_client = app.test_client()
                response = public_client.get(f"/api/tutors/{tutor_id}/photo")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, image)
                self.assertEqual(response.mimetype, "image/png")
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertEqual(
                    response.headers["X-Content-Type-Options"], "nosniff"
                )
            finally:
                app.config["PROFILE_PHOTO_DIR"] = previous_dir

    def test_public_tutor_photo_rejects_missing_photo_and_non_tutors(self):
        tutor_id = self.create_user()
        learner_id = self.create_user("learner", "learner@example.com")
        self.assertEqual(
            self.client.get(f"/api/tutors/{tutor_id}/photo").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/tutors/{learner_id}/photo").status_code, 404
        )

    def test_missing_or_non_tutor_profiles_return_not_found(self):
        learner_id = self.create_user("learner")
        self.assertEqual(self.client.get(f"/api/tutors/{learner_id}").status_code, 404)
        self.assertEqual(self.client.get("/api/tutors/99999").status_code, 404)
        self.assertEqual(
            self.client.get(f"/tutors/{learner_id}/profile").status_code, 404
        )
        self.assertEqual(
            self.client.get("/tutors/99999/profile").status_code, 404
        )

    def test_homepage_has_search_metadata(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"<title>C.R.A.I. \xe2\x80\x94 Peer Tutoring</title>",
            response.data,
        )
        self.assertIn(b'<meta name="description"', response.data)
        self.assertIn(b'<link rel="canonical" href="', response.data)

    def test_public_tutor_page_has_profile_specific_search_metadata(self):
        tutor_id = self.create_user()
        response = self.client.get(f"/tutors/{tutor_id}/profile")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"<title>Public Tutor | C.R.A.I. Peer Tutoring</title>",
            response.data,
        )
        self.assertIn(
            b"Explore Public Tutor&#x27;s peer tutoring profile on C.R.A.I.",
            response.data,
        )
        self.assertIn(
            f"/tutors/{tutor_id}/profile".encode(),
            response.data,
        )

    def test_public_sitemap_lists_tutors_with_subjects_only(self):
        tutor_id = self.create_user()
        self.create_user("tutor", "incomplete@example.com")
        self.create_user("learner", "learner@example.com")
        conn = get_db()
        subject_id = conn.execute(
            "INSERT INTO subjects (subject_name) VALUES ('Mathematics')"
        ).lastrowid
        conn.execute(
            "INSERT INTO tutor_subjects (tutor_id, subject_id) VALUES (?, ?)",
            (tutor_id, subject_id),
        )
        conn.commit()
        conn.close()

        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        namespace = {"sitemap": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        sitemap = ElementTree.fromstring(response.data)
        locations = [
            node.text
            for node in sitemap.findall("sitemap:url/sitemap:loc", namespace)
        ]
        self.assertEqual(len(locations), 2)
        self.assertTrue(any(location.endswith("/") for location in locations))
        self.assertTrue(
            any(f"/tutors/{tutor_id}/profile" in location for location in locations)
        )

    def test_robots_txt_points_to_sitemap_and_excludes_private_routes(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertIn(b"Disallow: /sessions/", response.data)
        self.assertIn(b"Sitemap: ", response.data)
        self.assertIn(b"/sitemap.xml", response.data)

    def test_google_site_verification_file_is_served_from_site_root(self):
        response = self.client.get("/google0cc86cfbda2ba8dc.html")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_data(as_text=True).strip(),
            "google-site-verification: google0cc86cfbda2ba8dc.html",
        )
        response.close()

    def test_vercel_static_sitemap_and_robots_files_are_valid(self):
        robots_path = os.path.join(app.static_folder, "robots.txt")
        sitemap_path = os.path.join(app.static_folder, "sitemap.xml")
        with open(robots_path, encoding="utf-8") as robots_file:
            robots = robots_file.read()
        sitemap = ElementTree.parse(sitemap_path).getroot()
        namespace = {"sitemap": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locations = [
            node.text
            for node in sitemap.findall("sitemap:url/sitemap:loc", namespace)
        ]
        self.assertIn(
            "Sitemap: https://crai-sooty.vercel.app/sitemap.xml",
            robots,
        )
        self.assertEqual(locations, ["https://crai-sooty.vercel.app/"])


if __name__ == "__main__":
    unittest.main()
