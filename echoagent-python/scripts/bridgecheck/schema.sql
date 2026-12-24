SET time_zone='+00:00';
SET NAMES utf8mb4;
SET @day=DATE(UTC_TIMESTAMP()+INTERVAL 8 HOUR)-INTERVAL 1 DAY;
SET @lower_utc=TIMESTAMP(@day)-INTERVAL 8 HOUR;
CREATE TABLE video(video_id BIGINT PRIMARY KEY,user_id BIGINT,duration DOUBLE,status INT,is_delete INT,title VARCHAR(80),cover_url VARCHAR(200),create_time DATETIME(6));
CREATE TABLE bullet(bullet_id BIGINT PRIMARY KEY,video_id BIGINT,user_id BIGINT,content TEXT,playback_time DOUBLE,create_time TIMESTAMP(6));
CREATE TABLE comment(comment_id BIGINT PRIMARY KEY,video_id BIGINT,user_id BIGINT,content TEXT,parent_comment_id BIGINT,create_time DATETIME(6));
CREATE TABLE user(user_id BIGINT PRIMARY KEY,nickname VARCHAR(80));
INSERT INTO user VALUES(43,'作者'),(55,'观众 test@example.com'),(56,'观众乙'),(88,'外部');
INSERT INTO video VALUES(1001,43,60,2,0,'字幕示例','',@day),(1002,88,30,2,0,'外部','',@day),(1003,43,10,2,1,'已删除','',@day),(1004,43,20,2,0,'空视频','',@day),(1005,43,30,2,0,'循环','',@day),(1006,43,10,2,0,'分页','',@day);
INSERT INTO bullet VALUES(1,1001,55,'字幕太小',0,@lower_utc),
(2,1001,43,'谢谢建议',12.345,@lower_utc+INTERVAL 2 HOUR),
(3,1001,55,'字幕不错',60,@lower_utc+INTERVAL 1 DAY-INTERVAL 1 MICROSECOND),
(4,1001,NULL,'匿名弹幕',-1,@lower_utc+INTERVAL 1 HOUR),
(5,1001,56,'排除上界',10,@lower_utc+INTERVAL 1 DAY),
(6,1001,56,'排除左邻',10,@lower_utc-INTERVAL 1 MICROSECOND),
(7,1002,55,'排除别人的视频',10,@lower_utc),
(8,1001,56,'观众反馈🌟',1.232,@lower_utc-INTERVAL 1 DAY);
INSERT INTO comment VALUES(1,1001,55,'建议放大字幕 😀',NULL,@day),
(2,1001,43,'感谢反馈',1,@day+INTERVAL 6 HOUR),
(3,1001,56,'也希望放大。请联系 13800000000 或者 demo@example.com',5,@day+INTERVAL 1 HOUR),
(4,1001,56,'父评论不在本视频',7,@day+INTERVAL 8 HOUR),
(5,1001,55,'区间外上级',NULL,@day-INTERVAL 1 MICROSECOND),
(6,1001,56,'排除上界',NULL,@day+INTERVAL 1 DAY),
(7,1002,88,'另一条视频的父评论',NULL,@day),
(8,1005,55,'循环一',9,@day),(9,1005,56,'循环二',8,@day),
(9007199254740993,1001,55,'大整数主键',2,@day+INTERVAL 1 DAY-INTERVAL 1 MICROSECOND);
INSERT INTO comment (comment_id,video_id,user_id,content,parent_comment_id,create_time)
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<501)
SELECT n+100,1006,55,CONCAT('分页',n),IF(n=501,101,NULL),@day FROM seq;
