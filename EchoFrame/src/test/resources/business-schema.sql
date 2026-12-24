CREATE TABLE IF NOT EXISTS user (
  user_id BIGINT PRIMARY KEY, nickname VARCHAR(255) NOT NULL DEFAULT '', state VARCHAR(32) NOT NULL, role VARCHAR(32) NOT NULL DEFAULT 'user', is_delete INT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS video (
  video_id BIGINT PRIMARY KEY, user_id BIGINT NOT NULL, title VARCHAR(255) NOT NULL DEFAULT '',
  duration DOUBLE DEFAULT 180, cover_url VARCHAR(2048), status INT NOT NULL DEFAULT 1, is_delete INT NOT NULL DEFAULT 0,
  create_time TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_video_owner(user_id,is_delete)
);
CREATE TABLE IF NOT EXISTS bullet (
  bullet_id BIGINT PRIMARY KEY, video_id BIGINT NOT NULL, user_id BIGINT NOT NULL, content VARCHAR(255) NOT NULL,
  color VARCHAR(16), playback_time DOUBLE NOT NULL, create_time TIMESTAMP(3) NOT NULL,
  INDEX idx_bullet_video_created(video_id,create_time)
);
CREATE TABLE IF NOT EXISTS video_stats (
  video_id BIGINT PRIMARY KEY, view_count INT NOT NULL DEFAULT 0, bullet_count INT NOT NULL DEFAULT 0, bullet_revision BIGINT NOT NULL DEFAULT 0,
  like_count INT NOT NULL DEFAULT 0, coin_count INT NOT NULL DEFAULT 0, favorite_count INT NOT NULL DEFAULT 0,
  comment_count INT NOT NULL DEFAULT 0, create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, is_delete INT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS comment (
  comment_id BIGINT PRIMARY KEY, video_id BIGINT NOT NULL, user_id BIGINT,
  parent_comment_id BIGINT, content VARCHAR(4096) NOT NULL, create_time TIMESTAMP(3) NOT NULL,
  INDEX idx_comment_video_created(video_id,create_time)
);

CREATE TABLE IF NOT EXISTS deleted_bullet (
  bullet_id BIGINT PRIMARY KEY,
  video_id BIGINT NOT NULL,
  user_id BIGINT NOT NULL,
  payload_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  deleted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
