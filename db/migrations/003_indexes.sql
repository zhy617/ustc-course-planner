-- C / 08：详情页、首屏及锁课列表按一组 section_id 读取时段。
-- 仅索引过滤列。多班次仍需排序，追加排序列会增加索引体积和扫描成本。
CREATE INDEX idx_section_meetings_section_id ON section_meetings (section_id);
