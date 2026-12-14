# C · 2026 秋季开课查询优化（任务 07 / 08）

基线为 `main@3728521`。目标是让工作台少读重复数据，同时保留同一课程的不同班次、准确时段、学分判定和候选顺序。A 可核对查询和页面结果，B 可核对索引及约束。每轮耗时和计划树见 [query-plans.txt](query-plans.txt)。

## 数据与方法

2026-12-14 从[中国科大教务处秋季学期接口](https://catalog.ustc.edu.cn/api/teach/lesson/list-for-teach/461)取得 2,886 条原始记录。沿用仓库清洗器，跳过 4 条，得到 2,882 个不同教务班次、1,397 门课和 5,786 个时段。443 个班次没有解析出时段，仍参与课程列表。未混入演示数据。校验和针对清洗后的 sections 数组，见实测记录。线上数据可能变化，数量不符会停止基准测试。

本次使用 Windows、PostgreSQL 16.16、UTF-8、C 排序规则、128 MiB shared_buffers。在全新 schema 应用 001，保留主键与唯一索引，导入后执行 ANALYZE。对同一份数据分别测无新增索引、四列索引和 003 单列索引，各阶段使用独立保存点。按班次列表实际顺序取前 N 个 ID，30 条首屏多读 1 条判断是否还有下一页。固定使用自定义计划，未禁用顺序扫描。每组预热 2 次，取 11 次 `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` 的 Execution Time 中位数。计时不含规划、Python 或浏览器渲染。逐行对比所有返回列与顺序。

## 实测结果

| 场景 | 行数 | 原始 / ms | 四列索引 / ms | 最终 / ms | 原始 → 最终共享块命中 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 学期课程列表 | 1,397 | 4.576 | — | 2.763 | 159 → 159 |
| 单班次时段 | 4 | 0.543 | 0.027 | 0.030 | 93 → 3 |
| 首屏 31 个班次 | 98 | 0.640 | 0.634 | 0.130 | 93 → 67 |
| 201 个班次 | 594 | 1.093 | 1.048 | 1.050 | 93 → 93 |
| 全学期 2,882 个班次 | 5,786 | 5.416 | 5.350 | 5.318 | 93 → 93 |

- **课程列表**。原查询连接得到 2,882 行后按七列 DISTINCT。改用 EXISTS 后，本次计划先按课程号聚合成 1,397 行再连接。聚合节点预计行宽从 115 降至 8 字节，峰值内存从 577 降至 193 KiB，耗时下降 39.6%。仅课程列表去重，班次列表仍按 section_id 区分。
- **时段读取**。原首屏顺序扫描排除 5,688 行。四列 B-tree `(section_id, weekday, start_period, meeting_id)` 占 272 KiB，首屏仍走顺序扫描。003 只对 section_id 建 B-tree，占 136 KiB，首屏改走 Bitmap Index Scan 和 Bitmap Heap Scan 后排序，耗时下降 79.7%。单班次也受益。201 个及全量班次仍顺序扫描，微小差异不视为稳定收益。热缓存中共享块读取均为零，命中次数不等于磁盘读取量。
- **取舍**。001 的唯一约束已覆盖 `sections(semester, course_code, section_no)`。当前冲突判定在 Python 中完成，时段 SQL 没有周次交集谓词。未重复建索引，也未给本次查询增加 GIN 或 GiST 写入成本。

## 工作台与回归

页面与独立候选接口共用候选计算。页面将本次已加载的班次、锁课、占位及已修记录交给计算函数，未引入跨请求缓存。实测在相同真实开课表上加两名无模板测试成员，甲锁定 001101.01。用计数游标调用 `get_plan_page_data`，排除准备数据和建索引的命令。忽略两次初始化产生的锁记录 ID 与时间戳后，以下页面数据逐项一致。

| 输入 | 候选数 | 原版 SQL 次数 | 优化后 |
| --- | ---: | ---: | ---: |
| 全部，默认上限 | 30 | 19 | 12 |
| FS1001 | 235 | 19 | 12 |
| 搜索“计算机” | 30 | 19 | 12 |
| 搜索 no-such-course | 0 | 13 | 10 |

回归测试覆盖迁移重跑、基准 SQL 与仓储查询一致、同课程多班次、空结果、分页、冲突和重复读取。反例是把单课程候选截到首屏上限，或把 X01、X02 合并，两者均应失败。

## 复现

从仓库根目录运行。使用 requirements.txt 的依赖，DATABASE_URL 指向有建 schema 权限的独立 PostgreSQL 测试库。已有相同快照时跳过抓取。基准脚本在随机 schema 内运行并回滚，完整 JSON 默认保存在被忽略的 data 目录。

```powershell
python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall
python scripts/benchmark_queries.py data/catalog-2026-fall.json --runs 11
```

也可对只应用 001、已导入同一快照且完成 ANALYZE 的独立库运行 `psql -X -f scripts/explain_bench.sql`（用 PGHOST、PGPORT、PGUSER、PGDATABASE 选库）。该脚本输出单次文本计划，在事务中创建并回滚 003。优化器可能因统计信息、可见性映射或硬件选择不同计划。

**回归测试会重建 public schema，务必使用可清空的专用测试库。** 在单独的 PowerShell 会话中关闭外部 AI 调用，使用本地规则解析。

```powershell
$env:DEEPSEEK_API_KEY = ' '
python -m pytest -q -p no:cacheprovider
```

在应用库部署时，`flask --app app init-db` 按文件名应用未执行的迁移，无需 reset 或 seed。003 只增加一个普通索引，建索引期间会阻塞该表写入。
