-- Fresh dedicated business database only; this is not an upgrade migration.

-- Character set and timezone must match the deployment configuration.

SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS `bullet` (
  `bullet_id` BIGINT PRIMARY KEY,
  `video_id` BIGINT NOT NULL DEFAULT 0,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  `content` VARCHAR(4096) NOT NULL DEFAULT '',
  `color` VARCHAR(255) NOT NULL DEFAULT '',
  `playback_time` DOUBLE NOT NULL DEFAULT 0,
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_bullet_video_created(video_id,create_time),
  INDEX idx_bullet_video_playback(video_id,playback_time,bullet_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `category` (
  `category_id` INT AUTO_INCREMENT PRIMARY KEY,
  `category_name` VARCHAR(255) NOT NULL DEFAULT '',
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `coin` (
  `coin_id` BIGINT PRIMARY KEY,
  `video_id` BIGINT NOT NULL DEFAULT 0,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  UNIQUE KEY uq_coin_user_video (`user_id`, `video_id`),
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `comment` (
  `comment_id` BIGINT PRIMARY KEY,
  `video_id` BIGINT NOT NULL DEFAULT 0,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  `parent_comment_id` BIGINT NOT NULL DEFAULT 0,
  `content` VARCHAR(4096) NOT NULL DEFAULT '',
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_comment_video_parent_user (`video_id`, `parent_comment_id`, `user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `favorite` (
  `favorite_id` BIGINT PRIMARY KEY,
  `video_id` BIGINT NOT NULL DEFAULT 0,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  UNIQUE KEY uq_favorite_user_video (`user_id`, `video_id`),
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `file` (
  `file_id` BIGINT PRIMARY KEY,
  `file_hash` VARCHAR(255) NOT NULL DEFAULT '',
  `file_url` VARCHAR(2048) NOT NULL DEFAULT '',
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `update_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `is_delete` INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `follow` (
  `follow_id` BIGINT PRIMARY KEY,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  `creator_id` BIGINT NOT NULL DEFAULT 0,
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `like` (
  `like_id` BIGINT PRIMARY KEY,
  `video_id` BIGINT NOT NULL DEFAULT 0,
  `user_id` BIGINT NOT NULL DEFAULT 0,
  UNIQUE KEY uq_like_user_video (`user_id`, `video_id`),
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `user` (
  `user_id` BIGINT PRIMARY KEY,
  `phone` VARCHAR(255) NOT NULL DEFAULT '',
  `email` VARCHAR(255) NOT NULL DEFAULT '',
  `password` VARCHAR(255) NOT NULL DEFAULT '',
  `nickname` VARCHAR(255) NOT NULL DEFAULT '',
  `avatar` VARCHAR(2048) NOT NULL DEFAULT '',
  `gender` INT NOT NULL DEFAULT 0,
  `description` VARCHAR(4096) NOT NULL DEFAULT '',
  `state` VARCHAR(32) NOT NULL DEFAULT 'normal',
  `role` VARCHAR(32) NOT NULL DEFAULT 'user',
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `update_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `is_delete` INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `user_stats` (
  `user_id` BIGINT PRIMARY KEY,
  `followers` INT NOT NULL DEFAULT 0,
  `following` INT NOT NULL DEFAULT 0,
  `video_count` INT NOT NULL DEFAULT 0,
  `coin_count` INT NOT NULL DEFAULT 0,
  `last_online_reward_date` DATE NULL DEFAULT NULL,
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `update_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `is_delete` INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `video` (
  `video_id` BIGINT PRIMARY KEY,
  `file_url` VARCHAR(2048) NOT NULL DEFAULT '',
  `cover_url` VARCHAR(2048) NOT NULL DEFAULT '',
  `user_id` BIGINT NOT NULL DEFAULT 0,
  `title` VARCHAR(255) NOT NULL DEFAULT '',
  `type` INT NOT NULL DEFAULT 0,
  `duration` DOUBLE NOT NULL DEFAULT 0,
  `category_id` INT NOT NULL DEFAULT 0,
  `tags` VARCHAR(2048) NOT NULL DEFAULT '[]',
  `description` VARCHAR(4096) NOT NULL DEFAULT '',
  `status` INT NOT NULL DEFAULT 0,
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `update_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `is_delete` INT NOT NULL DEFAULT 0,
  INDEX idx_video_owner(user_id,is_delete)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS `video_stats` (
  `video_id` BIGINT PRIMARY KEY,
  `view_count` INT NOT NULL DEFAULT 0,
  `bullet_count` INT NOT NULL DEFAULT 0,
  `bullet_revision` BIGINT NOT NULL DEFAULT 0,
  `like_count` INT NOT NULL DEFAULT 0,
  `coin_count` INT NOT NULL DEFAULT 0,
  `favorite_count` INT NOT NULL DEFAULT 0,
  `comment_count` INT NOT NULL DEFAULT 0,
  `create_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `update_time` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  `is_delete` INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Apply before the new backend/frontend. Existing published media is unchanged.
CREATE TABLE IF NOT EXISTS upload_session (
    upload_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    owner_id BIGINT NOT NULL,
    file_hash CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    size_bytes BIGINT NOT NULL,
    file_type VARCHAR(8) NOT NULL,
    status VARCHAR(16) NOT NULL,
    fence BIGINT NOT NULL DEFAULT 0,
    lease_until DATETIME(6) NULL,
    file_url VARCHAR(2048) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    expires_at DATETIME(6) NOT NULL,
    cleaned_at DATETIME(6) NULL,
    KEY ix_upload_owner(owner_id, file_hash, created_at),
    KEY ix_upload_cleanup(expires_at, cleaned_at),
    CONSTRAINT ck_upload_status CHECK (status IN ('UPLOADING','MERGING','COMPLETE')),
    CONSTRAINT ck_upload_size CHECK (size_bytes BETWEEN 1 AND 3221225472)
);

CREATE TABLE IF NOT EXISTS user_video_history (
  user_id BIGINT NOT NULL,
  video_id BIGINT NOT NULL,
  position_seconds DOUBLE NOT NULL DEFAULT 0,
  watched_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY(user_id,video_id),
  INDEX ix_history_recent(user_id,watched_at,video_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS deleted_bullet (
  bullet_id BIGINT PRIMARY KEY,
  video_id BIGINT NOT NULL,
  user_id BIGINT NOT NULL,
  payload_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  deleted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS comment_watch_plan (
  video_id BIGINT PRIMARY KEY,
  owner_id BIGINT NOT NULL,
  state VARCHAR(12) NOT NULL,
  started_at DATETIME(3) NOT NULL,
  ends_at DATETIME(3) NOT NULL,
  next_run_at DATETIME(3) NOT NULL,
  video_stance VARCHAR(24) NULL,
  video_context_note VARCHAR(160) NULL,
  video_ban_words VARCHAR(300) NULL,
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
  primary_reason VARCHAR(24) NULL,
  secondary_reason VARCHAR(24) NULL,
  INDEX idx_comment_watch_listing (video_id, comment_id),
  INDEX idx_comment_watch_batch (video_id, state, comment_id),
  INDEX idx_comment_watch_send (state, send_after, comment_id),
  INDEX idx_comment_watch_reason (video_id, state, category, primary_reason)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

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
