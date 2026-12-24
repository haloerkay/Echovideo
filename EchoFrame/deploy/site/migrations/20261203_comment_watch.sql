CREATE TABLE IF NOT EXISTS comment_watch_plan (
  video_id BIGINT PRIMARY KEY,
  owner_id BIGINT NOT NULL,
  state VARCHAR(12) NOT NULL,
  started_at DATETIME(3) NOT NULL,
  ends_at DATETIME(3) NOT NULL,
  next_run_at DATETIME(3) NOT NULL,
  INDEX idx_comment_watch_due (state, next_run_at, video_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS comment_watch_item (
  comment_id BIGINT PRIMARY KEY,
  video_id BIGINT NOT NULL,
  state VARCHAR(12) NOT NULL DEFAULT 'PENDING',
  category VARCHAR(16),
  draft VARCHAR(500),
  approved_text VARCHAR(500),
  reply_id BIGINT UNIQUE,
  send_after DATETIME(3),
  send_attempts INT NOT NULL DEFAULT 0,
  INDEX idx_comment_watch_listing (video_id, comment_id),
  INDEX idx_comment_watch_batch (video_id, state, comment_id),
  INDEX idx_comment_watch_send (state, send_after, comment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
