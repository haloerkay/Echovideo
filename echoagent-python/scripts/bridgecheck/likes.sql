CREATE TABLE feedback_reaction(source VARCHAR(12),item_id BIGINT,user_id BIGINT,PRIMARY KEY(source,item_id,user_id));
INSERT INTO feedback_reaction VALUES('COMMENT',1,56),('COMMENT',1,43),('DANMAKU',1,43),('COMMENT',9007199254740993,56);
