-- MySQL 8 additive upgrade migration for Comment Watch P1-B.
-- Run after 20261203_comment_watch.sql; safe to re-run after partial failure.
-- Fresh installs use deploy/site/business-schema.sql, which already includes all columns, tables, and indexes.
DELIMITER $$
DROP PROCEDURE IF EXISTS migrate_comment_watch_p1$$
CREATE PROCEDURE migrate_comment_watch_p1()
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.tables
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_item'
  ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Missing table comment_watch_item in target database';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.tables
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_plan'
  ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Missing table comment_watch_plan in target database';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.tables
    WHERE table_schema = DATABASE()
      AND table_name = 'comment'
  ) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Missing table comment in target database';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_item'
      AND column_name = 'primary_reason'
  ) THEN
    ALTER TABLE comment_watch_item ADD COLUMN primary_reason VARCHAR(24) NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_item'
      AND column_name = 'secondary_reason'
  ) THEN
    ALTER TABLE comment_watch_item ADD COLUMN secondary_reason VARCHAR(24) NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_item'
      AND index_name = 'idx_comment_watch_reason'
  ) THEN
    ALTER TABLE comment_watch_item
      ADD INDEX idx_comment_watch_reason (video_id, state, category, primary_reason),
      ALGORITHM=INPLACE, LOCK=NONE;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_plan'
      AND column_name = 'video_stance'
  ) THEN
    ALTER TABLE comment_watch_plan ADD COLUMN video_stance VARCHAR(24) NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_plan'
      AND column_name = 'video_context_note'
  ) THEN
    ALTER TABLE comment_watch_plan ADD COLUMN video_context_note VARCHAR(160) NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'comment_watch_plan'
      AND column_name = 'video_ban_words'
  ) THEN
    ALTER TABLE comment_watch_plan ADD COLUMN video_ban_words VARCHAR(300) NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'comment'
      AND index_name = 'idx_comment_video_parent_user'
  ) THEN
    ALTER TABLE `comment`
      ADD INDEX idx_comment_video_parent_user (video_id, parent_comment_id, user_id),
      ALGORITHM=INPLACE, LOCK=NONE;
  END IF;
END$$
CALL migrate_comment_watch_p1()$$
DROP PROCEDURE migrate_comment_watch_p1$$
DELIMITER ;

CREATE TABLE IF NOT EXISTS comment_watch_creator_config (
  user_id BIGINT PRIMARY KEY,
  domain_template VARCHAR(24) NULL,
  tone_style VARCHAR(24) NOT NULL DEFAULT 'NEUTRAL',
  self_call VARCHAR(20) NULL,
  audience_call VARCHAR(20) NULL,
  style_flags VARCHAR(120) NULL,
  extra_habit VARCHAR(80) NULL,
  risk_pack_flags VARCHAR(120) NULL,
  custom_ban_words VARCHAR(600) NULL,
  fast_praise_mode VARCHAR(24) NOT NULL DEFAULT 'PHRASE_POOL',
  fast_praise_whitelist_disabled VARCHAR(600) NULL,
  fast_praise_custom_words VARCHAR(300) NULL,
  fast_praise_reply_pool VARCHAR(600) NULL,
  auto_filter_at_chat TINYINT NOT NULL DEFAULT 0,
  auto_enable_new_video TINYINT NOT NULL DEFAULT 0,
  auto_enable_since DATETIME(3) NULL,
  preview_count_today INT NOT NULL DEFAULT 0,
  preview_date DATE NULL,
  last_preview_at DATETIME(3) NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS comment_watch_usage_log (
  id BIGINT PRIMARY KEY,
  video_id BIGINT NOT NULL,
  owner_id BIGINT NOT NULL,
  batch_size INT NOT NULL,
  prompt_tokens INT NOT NULL DEFAULT 0,
  completion_tokens INT NOT NULL DEFAULT 0,
  duration_ms INT NOT NULL DEFAULT 0,
  fallback_used TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_watch_usage_created (created_at, owner_id),
  INDEX idx_watch_usage_video (video_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
