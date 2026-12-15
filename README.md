# Project C.R.A.I. — Peer Tutoring

Role-based peer tutoring with tutor discovery, availability, private subject resources, source-grounded quiz drafts, session requests, messaging, and optional browser-based video calls.
Stack: Python + Flask, SQLite by default with an optional MariaDB backend for XAMPP, hashed passwords (Werkzeug), signed httpOnly session cookie, and a plain HTML/CSS/JS frontend.

Tutors manage subjects and their weekly availability together in one Tutor Workspace list. Adding a subject and its first availability slot uses one save action; existing subjects can be selected to add more slots. Subjects and slots can still be removed or edited separately. A tutor must keep at least one subject.

## Run locally

Requires Python 3.9+.

```bash
python -m venv venv
venv\Scripts\activate          # Windows   (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
python seed.py                 # optional: sample users and subjects
python app.py                  # http://localhost:3000
```

The database file `crai.db` and all tables are created automatically from `schema.sql`.
Messages and conversations are stored locally in SQLite.
New resource, quiz, assignment, attempt, and focus-indicator tables are created additively by the existing idempotent schema initialization; existing account and tutoring data is not dropped.

### Use the transferred database in XAMPP

SQLite remains the default for local development and automated tests. The XAMPP setup uses a separate MariaDB database so the imported `crai_local` database and original SQLite file remain unchanged.

1. Start **MySQL** from the XAMPP Control Panel and make sure `.env` has the MariaDB connection values (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`). The default target database is `crai_mariadb`.
2. From this project folder, run `.\.venv\Scripts\python.exe migrate_mysql.py`. This copies the transferred `crai_local` records into a new database with the MariaDB schema; it refuses to overwrite a non-empty target.
3. Run `.\start_xampp.ps1` to launch the app against MariaDB on `http://127.0.0.1:45`. Keep XAMPP's MySQL service running. The regular `start_demo.ps1` and SQLite tests continue to use SQLite.

The MariaDB schema retains the SQLite checks and defaults, and represents the SQLite partial unique index for pending session times with a generated column and unique index. Set `DB_ENGINE=mysql` and `MYSQL_DATABASE=crai_mariadb` when configuring another launcher; otherwise the application uses SQLite.

For a class demo, start the app and enter `45` in VS Code's **Ports** view. Set the forwarded port visibility to **Public** to share its HTTPS Dev Tunnel address. Keep VS Code and the app running while classmates use the link. A public tunnel link is accessible to anyone who has it and is for demonstrations, not permanent production hosting.

Tutors manage weekly availability by subject and time. Learners choose a subject, then select a future occurrence of one of that tutor's weekly slots. Any accepted session blocks that tutor's time slot across subjects; tutors see accepted sessions and open slots in a month calendar.

At the bottom of the tutor’s **My Profile** page, a subject-per-row table shows each subject, its available days and times, and a **My learning materials** button for that subject. The button opens the subject’s materials and upload/management controls. Public tutor profiles group shared PDFs by subject. Tutor resources accept UTF-8 TXT, Markdown, PDF, and DOCX uploads up to 5 MB. Files are stored outside `public/`, use generated storage names, and are served only through permission-checked download routes. Quiz generation currently extracts readable text from TXT, Markdown, and DOCX; PDF files remain downloadable but are not supported as generation sources.

Sample logins after seeding (password `password123`): `ana@example.com` (tutor), `ben@example.com` (learner), `cara@example.com` (both).

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `3000` | Server port |
| `APP_ENV` | `development` | Set to `production` to enable production configuration checks |
| `SECRET_KEY` | Development-only key | Signs the session cookie. Required when `APP_ENV=production`; keep it private |
| `DB_FILE` | `./crai.db` | SQLite file path |
| `DB_ENGINE` | `sqlite` | Database backend: `sqlite` or `mysql` |
| `MYSQL_HOST` | `127.0.0.1` | MariaDB host when `DB_ENGINE=mysql` |
| `MYSQL_PORT` | `3306` | MariaDB port |
| `MYSQL_USER` | `root` | MariaDB user |
| `MYSQL_PASSWORD` | empty | MariaDB password |
| `MYSQL_DATABASE` | `crai_mariadb` | MariaDB database used by the app |
| `RESOURCE_STORAGE_DIR` | `./uploads/resources` | Private resource upload directory. Required to point to persistent storage in production and must not be under `public/` |
| `PROFILE_PHOTO_DIR` | `./uploads/profile_photos` in development; defaults to `RESOURCE_STORAGE_DIR/profile_photos` in production | Profile photo directory; use persistent storage in production |
| `GEMINI_API_KEY` | unset | Server-side Google Gemini API key. Quiz generation returns unavailable when unset |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model name used by the server |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Used if the primary model remains overloaded after retries |
| `STUN_URLS` | unset | Optional comma-separated STUN URLs used for WebRTC connectivity |
| `TURN_URLS` | unset | Optional comma-separated TURN URLs. Configure this for networks that need TURN relay |
| `TURN_SHARED_SECRET` | unset | Coturn REST shared secret used to create short-lived TURN credentials; required with `TURN_URLS` |
| `VAPID_PUBLIC_KEY` | unset | Public VAPID key used by browser push |
| `VAPID_PRIVATE_KEY` | unset | Path to the PEM-encoded VAPID private key |
| `VAPID_SUBJECT` | unset | VAPID contact URI, such as `mailto:admin@example.com` |
| `SMS_ENABLED` | `false` | Set to `true` to allow Twilio SMS delivery |
| `TWILIO_ACCOUNT_SID` | unset | Twilio account SID |
| `TWILIO_AUTH_TOKEN` | unset | Twilio auth token; keep it private |
| `TWILIO_FROM_NUMBER` | unset | Twilio phone number in E.164 format |
| `PUBLIC_BASE_URL` | unset | Public HTTPS origin used in password reset links |
| `SMTP_HOST` | unset | SMTP server used to send password reset emails |
| `SMTP_PORT` | `587` | SMTP port; use `465` for implicit TLS |
| `SMTP_USERNAME` | unset | Optional SMTP username; required with `SMTP_PASSWORD` |
| `SMTP_PASSWORD` | unset | Optional SMTP password; keep it private |
| `SMTP_FROM_EMAIL` | unset | Sender email address for reset emails |

For local Gemini setup, copy `.env.example` to `.env`, then set `GEMINI_API_KEY` in `.env`. The server loads this file at startup. `.env` is excluded from Git; keep the key there and never put it in browser code or commit it. Restart the app after changing the key. Create or manage a key in [Google AI Studio](https://aistudio.google.com/app/apikey).

Password reset uses the configured SMTP server to email a single-use link that expires after 30 minutes. Configure `PUBLIC_BASE_URL`, `SMTP_HOST`, and `SMTP_FROM_EMAIL`; add SMTP credentials if your provider requires authentication. For production, `PUBLIC_BASE_URL` must be the public HTTPS origin. Gmail users should use an app password, not their normal account password. Without valid mail settings, the reset form reports that email delivery is unavailable.

The built-in secret is for local development only. Before deployment, configure a strong random `SECRET_KEY`; the app refuses to start in production without one. Production with SQLite requires `DB_FILE`, and all production configurations require `RESOURCE_STORAGE_DIR` to point to persistent storage. For MariaDB, configure `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_DATABASE`. Mount persistent storage for uploaded files so they survive redeployments. Profile photos use `PROFILE_PHOTO_DIR` when configured; otherwise they are stored under `RESOURCE_STORAGE_DIR/profile_photos` in production.

In development, profile photos are stored locally in `uploads/profile_photos/` and excluded from Git. In production, store them on the same persistent volume as the database and resources.

## Tutor resources and quizzes

Tutors can upload a resource under a subject they currently teach, keep it private, or explicitly publish it for learners. Learners browse by subject and can download only published resources from tutors who still list that subject. The server validates file size and content, stores random private filenames, and never exposes the storage directory as static content.

Quiz generation is disabled unless `GEMINI_API_KEY` is configured. Before generation or regeneration, the tutor must explicitly authorize sending the selected resource’s extracted text to Google Gemini. Only the extracted source text and requested question counts are sent; credentials stay server-side. Review each generated question, answer key, and source excerpt before publishing. The server verifies each answer against the source and stores an exact source excerpt; it fails clearly when the material is unreadable, unsupported, insufficient, or an answer cannot be verified. It does not provide fake fallback questions.

Each quiz has Test 1 multiple-choice and Test 2 identification questions. Tutors can edit drafts, review answer keys, regenerate, publish, and assign to a learner by account ID. Learners see questions without answer keys, can submit answers, and see their score and submission time afterward. Answer keys remain tutor-only. Identification answers are checked case-insensitively with whitespace normalized.

Focus-event monitoring is optional per quiz and off by default. When a tutor enables it, the learner sees what is recorded and must explicitly opt in to monitoring; declining allows an unmonitored attempt. Only quiz-page hidden/focus-loss event types and server timestamps are stored. Tutors see these as review indicators, not proof of cheating. No external tabs, applications, browsing history, outside keystrokes, or screen contents are collected; events never cause automatic penalties.

Accepted session requests include a dedicated session room. Learners join the call and take quizzes prepared specifically for that session. For monitored attempts, tutors in the room see focus indicators within a few seconds; browser focus events indicate that the quiz page became hidden or lost focus, but do not identify which tab or application was opened.

During an accepted session, the tutor can upload private lesson notes, ask Gemini to draft a quiz, review and edit it, and prepare it for that learner. The learner marks when they are ready; the tutor starts the quiz after the call connects. The call stays in a compact pinned panel while the quiz is open. Learners may separately consent to focus-event monitoring and AI-assisted grading of typed answers. AI grading uses the question, tutor-reviewed answer, and source excerpt; if Gemini is unavailable or the learner does not consent, identification answers use exact answer-key matching. Results remain hidden from the learner until the tutor reviews and shares them. Focus-event monitoring can report page-hidden or focus changes, but browser code cannot prevent Alt+Tab or identify another tab or application.

## Video calls

Video calls are offered only for accepted session requests. The browser requests camera/microphone permission after the learner or tutor joins; the app provides mute, video-disable, and leave controls. Calls are not recorded, and audio/video media is not sent through the Flask server. Signaling is authenticated and limited to the two participants in the accepted request.

Production calls require HTTPS/WSS. WebRTC connectivity depends on the participants’ networks and ICE configuration; peer-to-peer calls will not work across every network. Configure `STUN_URLS` and a TURN service using `TURN_URLS` plus a compatible Coturn REST `TURN_SHARED_SECRET` for reliable connectivity. TURN credentials are short-lived but are necessarily provided to authorized browsers. No STUN or TURN service is enabled by default.

The chat and call WebSocket registries are process-local. Run one app process/instance for this implementation; multiple workers or instances require shared pub/sub signaling. Use a production WSGI server that supports Flask-Sock, with enough threads for expected concurrent WebSocket connections (for example: `gunicorn --bind 0.0.0.0:$PORT --worker-class gthread --workers 1 --threads 100 app:app`). Keep WebSocket connections on HTTPS/WSS and configure the host/proxy to pass upgrades.

## Deploy to Render

The repository includes a `render.yaml` Blueprint for a single-instance Python web service with HTTPS/WebSocket support and a persistent disk for the SQLite database and uploaded files. Render requires a paid web-service plan to attach a persistent disk; review the plan and disk charges in your Render account before creating the service. This single-instance setup matches the app's process-local WebSocket registries and SQLite storage.

1. Push the project repository to a Git provider account you control, without `.env`, `crai.db`, or uploaded files. They are excluded by `.gitignore`; do not add them to the repository.
2. In Render, create a new Blueprint from your repository and review the service plan, persistent disk, and generated `SECRET_KEY` before applying it.
3. If you want Gemini quiz generation, add `GEMINI_API_KEY` in the Render service's environment settings. Do not put it in `render.yaml`, source code, or browser code.
4. Deploy and test registration, login, tutoring requests, uploads, chat, and calls using the generated HTTPS URL. WebRTC calls across restrictive networks may also need a separately configured TURN service.

The deployed database starts empty; local accounts and data are not deployed. Keep a separate backup of important production data. A persistent disk protects files across deploys and restarts, but it does not replace a tested backup/restore process.

## Optional live chat and notifications

Chat updates use an authenticated WebSocket at `/ws/chat`, with periodic HTTP polling retained as a fallback. The WebSocket client registry is process-local, so run a single app process; multiple workers require a shared pub/sub service.

Browser push is off until all three VAPID variables are configured and a signed-in user enables it in **My Profile**. The browser asks for notification permission only after that explicit action. `localhost` is treated as a secure context by modern browsers; deployments need HTTPS. If push is not configured, the setting remains unavailable and chat still works.

SMS is also off by default. To enable it, configure the Twilio variables above and set `SMS_ENABLED=true`. Users must separately enter an international phone number (E.164, for example `+15551234567`) and opt in under **My Profile**. SMS may incur Twilio and carrier charges; never enable it without appropriate account setup, user consent, and cost controls. No phone number, VAPID key, or Twilio credential is required for local chat.

The app sends notifications for new messages and session request creation or status updates. Push subscriptions and phone/SMS consent are stored per user; a user's browser push subscription can be disabled from their profile.

## Search engine indexing

The `public/robots.txt` and `public/sitemap.xml` files are static so they can be served directly by Vercel. The sitemap currently includes the homepage. The Flask app also generates a sitemap of tutor profiles with subjects and profile-specific metadata when its routes are used. Set `PUBLIC_BASE_URL` to the canonical public HTTPS origin (without a trailing slash) for Flask-generated URLs.

To request indexing, add the public site URL as a URL-prefix property in Google Search Console, verify ownership using the provided HTML verification file or tag, and submit `/sitemap.xml`. Keep the deployment reachable for Google to crawl it. Search Console verification and indexing are separate from making the site publicly reachable, and Google decides whether and when to show pages in results.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| POST | `/register` | Validates input, rejects duplicate email, stores a password hash |
| POST | `/login` | Starts a session, or `{ "error": "Invalid email or password" }` |
| POST | `/password-reset/request` | Sends a rate-limited, single-use reset link without revealing whether the email has an account |
| POST | `/password-reset/confirm` | Validates an unexpired reset token and updates the password |
| GET | `/dashboard` | Protected; returns the logged-in user (no password hash) |
| PUT | `/profile` | Updates the logged-in user's profile fields, phone number, and SMS consent |
| GET | `/api/push/config` | Indicates whether browser push is configured and, if so, returns the public VAPID key |
| GET | `/api/push/subscription` | Returns the signed-in user's browser push setting |
| POST/DELETE | `/api/push/subscription` | Adds or removes the signed-in user's browser push subscription |
| WebSocket | `/ws/chat` | Authenticated realtime chat event connection |
| GET | `/profile/photo` | Returns the logged-in user's uploaded profile photo |
| GET | `/api/tutors/<id>/photo` | Returns the public profile photo for a tutor or responds with 404 when unavailable |
| POST | `/profile/photo` | Uploads a PNG, JPEG, or WebP profile photo (up to 5 MB) |
| DELETE | `/profile/photo` | Removes the logged-in user's photo and restores the default avatar |
| POST | `/conversations` | Starts or returns a conversation with `{ "other_user_id": 2 }` |
| GET | `/conversations` | Lists the logged-in user's conversations, latest-message previews, and unread counts |
| GET | `/api/users/<id>/photo` | Returns a tutor's public photo or a learner photo to an authorized conversation partner or requesting tutor |
| GET | `/conversations/<id>/messages` | Lists messages in a conversation the logged-in user participates in |
| POST | `/conversations/<id>/messages` | Sends a non-empty message (up to 2,000 characters) in a conversation |
| PUT | `/conversations/<id>/read` | Marks incoming messages in a participant's conversation as read |
| GET | `/api/tutors/<id>/session-slots?subject_id=<id>&timezone_offset_minutes=<offset>` | Lists the next 90 days of matching weekly tutor slots and marks any accepted tutor slot as booked |
| POST | `/session-requests` | Learner requests a tutor session for a selected subject, availability slot, and future date/time |
| GET | `/session-requests` | Lists requests involving the logged-in user, with sent/received direction and status |
| GET | `/session-requests/<id>/learner-profile` | Returns the learner's name, email, student number, course, year level, and photo availability to the tutor who received that request |
| PUT | `/session-requests/<id>` | Tutor accepts/declines a pending request, or the learner cancels it |
| GET | `/api/resources?subject=<name>` | Learner browses published resources for a selected subject; tutors list their own resources without a subject |
| POST | `/api/resources` | Tutor uploads a private or published TXT, Markdown, PDF, or DOCX resource |
| PUT/DELETE | `/api/resources/<id>` | Tutor updates their own resource metadata/visibility or deletes it |
| GET | `/api/resources/<id>/download` | Permission-checked resource download; learner requests must include the matching `subject` |
| GET | `/api/quizzes?subject=<name>` | Lists published quizzes for a learner-selected subject; tutors list their own drafts and published quizzes |
| POST | `/api/resources/<id>/quizzes/generate` | Tutor generates a draft from their resource; requires counts, explicit Google Gemini processing consent, and server configuration |
| POST | `/api/quizzes/<id>/regenerate` | Tutor regenerates a draft after confirming external processing again |
| GET/PUT | `/api/quizzes/<id>` | Tutor reviews/edits a draft or answer key; learners get published questions without answer keys |
| POST | `/api/quizzes/<id>/publish` | Publishes a reviewed two-part quiz |
| POST | `/api/quizzes/<id>/assign` | Assigns a published quiz to a learner account ID |
| POST | `/api/quizzes/<id>/attempts` | Authorized learner starts an attempt and sets focus-event consent |
| POST | `/api/quiz-attempts/<id>/focus-events` | Records only consented hidden/blur event types with server timestamps |
| POST | `/api/quiz-attempts/<id>/submit` | Saves answers and submission time; returns the score, not the answer key |
| GET | `/api/quizzes/<id>/attempts` | Tutor sees learner answers, results, and non-proof focus indicators |
| GET | `/api/session-requests/<id>/quiz-runs` | Lists session-only quizzes, learner readiness, progress, focus indicators, and results |
| POST | `/api/session-requests/<id>/quiz-runs` | Prepares a reviewed quiz draft for an accepted session |
| POST | `/api/session-quiz-runs/<id>/ready` | Learner confirms readiness and monitoring/grading preferences |
| POST | `/api/session-quiz-runs/<id>/start` | Tutor starts the quiz after the learner is ready |
| POST | `/api/session-quiz-runs/<id>/release` | Tutor shares a submitted result with the learner |
| GET | `/api/session-requests/<id>/video-config` | ICE configuration for a participant in an accepted request |
| WebSocket | `/ws/calls/<id>` | Authenticated WebRTC signaling for accepted-request participants only |
| GET | `/tutors/search?subject=<name>&name=<partial>` | Searches tutors by case-insensitive subject and/or partial tutor name; when both are supplied, both must match |
| GET | `/api/tutors?subject=<name>&name=<partial>` | Alias for tutor search; at least one of `subject` or `name` is required |
| GET | `/api/resources?subject=<name>&tutor_id=<id>` | Lists published resources relevant to a subject, optionally limited to one tutor |
| GET | `/tutor/subjects` | Lists a tutor's subjects and the shared subject catalog |
| POST | `/tutor/subjects` | Adds a listed or newly entered subject to the logged-in tutor |
| PUT | `/tutor/subjects` | Replaces one assigned subject using `{ "subject_id": 1, "subject_name": "Biology" }` |
| DELETE | `/tutor/subjects` | Removes an assigned subject using `{ "subject_id": 1 }`; the last subject cannot be removed |
| DELETE | `/tutor/subjects/<id>` | Removes a subject from the logged-in tutor; the last subject cannot be removed |
| GET | `/tutors/<id>` | Public-facing tutor profile page |
| GET | `/tutors/<id>/profile` | Full tutor profile with published learning materials for learners |
| GET | `/sessions/<session-request-id>` | Dedicated session room for an accepted request; shows the tutor profile, call controls, and the tutor's published quizzes |
| GET | `/api/tutors/<id>` | Public tutor name, subjects, weekly availability, and session rate |
| GET | `/tutor/rate` | Returns whether the logged-in tutor offers free sessions or their hourly rate |
| PUT | `/tutor/rate` | Saves `{ "is_free": true }` or `{ "is_free": false, "rate_per_hour": 25 }` |
| GET | `/tutor/availability` | Lists the logged-in tutor's weekly slots by day and start time |
| POST | `/tutor/teaching-profile` | Atomically adds a tutor subject and a weekly availability slot |
| POST | `/tutor/availability` | Adds a weekly slot; overlapping slots on the same day are rejected |
| PUT | `/tutor/availability` | Edits a slot using `{ "slot_id": 1, "day": "Monday", "start_time": "09:00", "end_time": "10:00" }` |
| DELETE | `/tutor/availability` | Removes a slot using `{ "slot_id": 1 }` |
| PUT | `/tutor/availability/<id>` | Edits one of the logged-in tutor's slots |
| DELETE | `/tutor/availability/<id>` | Removes one of the logged-in tutor's slots |
| POST | `/logout` | Ends the session |

Learners confirm the selected subject and date/time before sending a session request. The tutor can accept or decline it. Accepting reserves that tutor's time so another learner cannot book the same slot, even for a different subject. The app does not process payments.

## Structure

```
app.py          Flask API + serves the frontend
session_requests.py  isolated session-request API blueprint
resource_library.py  private tutor resource routes and upload validation
quizzes.py      Gemini generation, review/publish, submissions, and focus-event routes
call_realtime.py  process-local WebRTC signaling registry
db.py           database connection + schema setup
seed.py         sample data
schema.sql      existing tables plus resources, quizzes, assignments, attempts, and focus events
public/index.html   login, register, dashboard
public/default-avatar.svg   fallback avatar when a user has not uploaded a photo
```

## Out of scope (later sprints)

Ratings and payments. Tutor discovery currently supports name and subject search only.
