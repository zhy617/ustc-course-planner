-- 成员可以删除后用同一编号重新加入。序列使新成员不会复用旧页面的版本。
-- 只比较相等性，不假设连续。序列上限为 JavaScript 的最大安全整数。
CREATE SEQUENCE member_schedule_version_seq MAXVALUE 9007199254740991;

ALTER TABLE plan_members
    ADD COLUMN schedule_version BIGINT NOT NULL DEFAULT nextval('member_schedule_version_seq')
    CHECK (schedule_version > 0);
