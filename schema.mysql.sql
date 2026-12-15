CREATE TABLE IF NOT EXISTS users (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  full_name TEXT NOT NULL,
  email VARCHAR(320) NOT NULL UNIQUE,
  student_id TEXT NOT NULL,
  course TEXT NOT NULL,
  year_level INTEGER NOT NULL,
  password_hash TEXT NOT NULL,
  role VARCHAR(16) NOT NULL CHECK (role IN ('tutor', 'learner', 'both')),
  profile_photo TEXT,
  phone_number VARCHAR(32),
  sms_notifications_enabled TINYINT NOT NULL DEFAULT 0 CHECK (sms_notifications_enabled IN (0, 1)),
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS push_subscriptions (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_id BIGINT NOT NULL,
  endpoint VARCHAR(768) NOT NULL UNIQUE,
  subscription_json LONGTEXT NOT NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_push_subscriptions_user (user_id),
  CONSTRAINT fk_push_subscriptions_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS subjects (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  subject_name VARCHAR(191) NOT NULL UNIQUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tutor_subjects (
  tutor_id BIGINT NOT NULL,
  subject_id BIGINT NOT NULL,
  PRIMARY KEY (tutor_id, subject_id),
  CONSTRAINT fk_tutor_subjects_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_tutor_subjects_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS availability (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  tutor_id BIGINT NOT NULL,
  subject_id BIGINT,
  day VARCHAR(16) NOT NULL,
  start_time VARCHAR(8) NOT NULL,
  end_time VARCHAR(8) NOT NULL,
  INDEX idx_availability_tutor (tutor_id),
  CONSTRAINT fk_availability_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_availability_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tutor_rates (
  tutor_id BIGINT PRIMARY KEY,
  rate_per_hour DOUBLE,
  CONSTRAINT fk_tutor_rates_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS conversations (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_1_id BIGINT NOT NULL,
  user_2_id BIGINT NOT NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  CONSTRAINT chk_conversations_user_order CHECK (user_1_id < user_2_id),
  UNIQUE KEY uq_conversations_users (user_1_id, user_2_id),
  CONSTRAINT fk_conversations_user_1 FOREIGN KEY (user_1_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_conversations_user_2 FOREIGN KEY (user_2_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS messages (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  conversation_id BIGINT NOT NULL,
  sender_id BIGINT NOT NULL,
  content TEXT NOT NULL CHECK (CHAR_LENGTH(TRIM(content)) > 0),
  image_data LONGBLOB,
  image_mime_type VARCHAR(128),
  sent_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  read_at DATETIME(3),
  INDEX idx_messages_conversation_sent (conversation_id, sent_at, id),
  INDEX idx_messages_unread (conversation_id, sender_id, read_at),
  CONSTRAINT fk_messages_conversation FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
  CONSTRAINT fk_messages_sender FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS session_requests (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  tutor_id BIGINT NOT NULL,
  learner_id BIGINT NOT NULL,
  requested_subject_id BIGINT,
  scheduled_for DATETIME(3),
  timezone_offset_minutes INTEGER,
  note VARCHAR(500) NOT NULL DEFAULT '',
  status VARCHAR(16) NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled')),
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  pending_scheduled_for DATETIME(3) GENERATED ALWAYS AS
    (CASE WHEN status = 'pending' THEN scheduled_for ELSE NULL END) PERSISTENT,
  UNIQUE KEY idx_session_requests_pending_time (tutor_id, learner_id, pending_scheduled_for),
  INDEX idx_session_requests_tutor_status (tutor_id, status, created_at),
  INDEX idx_session_requests_learner_status (learner_id, status, created_at),
  CONSTRAINT chk_session_requests_distinct_users CHECK (tutor_id <> learner_id),
  CONSTRAINT fk_session_requests_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_session_requests_learner FOREIGN KEY (learner_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_session_requests_subject FOREIGN KEY (requested_subject_id) REFERENCES subjects(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tutor_evaluations (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  session_request_id BIGINT NOT NULL UNIQUE,
  tutor_id BIGINT NOT NULL,
  learner_id BIGINT NOT NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_tutor_evaluations_tutor (tutor_id, created_at),
  CONSTRAINT fk_tutor_evaluations_request FOREIGN KEY (session_request_id) REFERENCES session_requests(id) ON DELETE CASCADE,
  CONSTRAINT fk_tutor_evaluations_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_tutor_evaluations_learner FOREIGN KEY (learner_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tutor_evaluation_responses (
  evaluation_id BIGINT NOT NULL,
  category_key VARCHAR(191) NOT NULL,
  question_key VARCHAR(191) NOT NULL,
  rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
  PRIMARY KEY (evaluation_id, question_key),
  CONSTRAINT fk_tutor_evaluation_responses_evaluation FOREIGN KEY (evaluation_id) REFERENCES tutor_evaluations(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS call_messages (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  session_request_id BIGINT NOT NULL,
  sender_id BIGINT NOT NULL,
  content TEXT NOT NULL CHECK (CHAR_LENGTH(TRIM(content)) > 0),
  sent_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_call_messages_session_sent (session_request_id, sent_at, id),
  CONSTRAINT fk_call_messages_session FOREIGN KEY (session_request_id) REFERENCES session_requests(id) ON DELETE CASCADE,
  CONSTRAINT fk_call_messages_sender FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS learning_resources (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  tutor_id BIGINT NOT NULL,
  subject_id BIGINT NOT NULL,
  storage_key VARCHAR(255) NOT NULL UNIQUE,
  title VARCHAR(255) NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  file_name VARCHAR(255) NOT NULL,
  file_type VARCHAR(100) NOT NULL,
  file_size BIGINT NOT NULL CHECK (file_size > 0),
  is_published TINYINT NOT NULL DEFAULT 0 CHECK (is_published IN (0, 1)),
  uploaded_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_learning_resources_subject (subject_id, is_published, uploaded_at),
  INDEX idx_learning_resources_tutor (tutor_id, uploaded_at),
  CONSTRAINT fk_learning_resources_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_learning_resources_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quizzes (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  tutor_id BIGINT NOT NULL,
  resource_id BIGINT NOT NULL,
  title VARCHAR(255) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published')),
  focus_monitoring_enabled TINYINT NOT NULL DEFAULT 0
    CHECK (focus_monitoring_enabled IN (0, 1)),
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  published_at DATETIME(3),
  INDEX idx_quizzes_resource_status (resource_id, status, created_at),
  CONSTRAINT fk_quizzes_tutor FOREIGN KEY (tutor_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_quizzes_resource FOREIGN KEY (resource_id) REFERENCES learning_resources(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quiz_questions (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  quiz_id BIGINT NOT NULL,
  test_number INTEGER NOT NULL CHECK (test_number IN (1, 2)),
  position INTEGER NOT NULL CHECK (position > 0),
  question TEXT NOT NULL,
  options_json LONGTEXT NOT NULL DEFAULT '[]',
  answer_key TEXT NOT NULL,
  source_excerpt TEXT NOT NULL,
  UNIQUE KEY uq_quiz_questions_position (quiz_id, test_number, position),
  CONSTRAINT fk_quiz_questions_quiz FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quiz_assignments (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  quiz_id BIGINT NOT NULL,
  learner_id BIGINT NOT NULL,
  assigned_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uq_quiz_assignments_learner (quiz_id, learner_id),
  CONSTRAINT fk_quiz_assignments_quiz FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_quiz_assignments_learner FOREIGN KEY (learner_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quiz_attempts (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  quiz_id BIGINT NOT NULL,
  learner_id BIGINT NOT NULL,
  started_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  submitted_at DATETIME(3),
  focus_monitoring_enabled TINYINT NOT NULL DEFAULT 0 CHECK (focus_monitoring_enabled IN (0, 1)),
  focus_consent TINYINT NOT NULL DEFAULT 0 CHECK (focus_consent IN (0, 1)),
  ai_grading_consent TINYINT NOT NULL DEFAULT 0 CHECK (ai_grading_consent IN (0, 1)),
  grading_method VARCHAR(32) NOT NULL DEFAULT 'answer_key',
  answers_json LONGTEXT NOT NULL DEFAULT '{}',
  score INTEGER,
  total_questions INTEGER,
  INDEX idx_quiz_attempts_tutor_results (quiz_id, submitted_at, learner_id),
  CONSTRAINT fk_quiz_attempts_quiz FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_quiz_attempts_learner FOREIGN KEY (learner_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quiz_focus_events (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  attempt_id BIGINT NOT NULL,
  event_type VARCHAR(16) NOT NULL CHECK (event_type IN ('hidden', 'blur')),
  occurred_at DATETIME(3) NOT NULL,
  INDEX idx_quiz_focus_events_attempt (attempt_id, occurred_at),
  CONSTRAINT fk_quiz_focus_events_attempt FOREIGN KEY (attempt_id) REFERENCES quiz_attempts(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS session_quiz_runs (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  session_request_id BIGINT NOT NULL,
  quiz_id BIGINT NOT NULL,
  attempt_id BIGINT UNIQUE,
  status VARCHAR(16) NOT NULL DEFAULT 'waiting'
    CHECK (status IN ('waiting', 'started', 'submitted', 'released')),
  learner_ready TINYINT NOT NULL DEFAULT 0 CHECK (learner_ready IN (0, 1)),
  focus_consent TINYINT NOT NULL DEFAULT 0 CHECK (focus_consent IN (0, 1)),
  ai_grading_consent TINYINT NOT NULL DEFAULT 0 CHECK (ai_grading_consent IN (0, 1)),
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uq_session_quiz_runs_session_quiz (session_request_id, quiz_id),
  INDEX idx_session_quiz_runs_session (session_request_id, created_at),
  CONSTRAINT fk_session_quiz_runs_request FOREIGN KEY (session_request_id) REFERENCES session_requests(id) ON DELETE CASCADE,
  CONSTRAINT fk_session_quiz_runs_quiz FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_session_quiz_runs_attempt FOREIGN KEY (attempt_id) REFERENCES quiz_attempts(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS password_reset_tokens (
  token_hash VARCHAR(64) PRIMARY KEY,
  user_id BIGINT NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_password_reset_tokens_user (user_id),
  CONSTRAINT fk_password_reset_tokens_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS password_reset_attempts (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  email_hash VARCHAR(128) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_password_reset_attempts_email_time (email_hash, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
