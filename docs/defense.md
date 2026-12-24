# 五分钟答辩与数据库实验

**两个同学都能选《数据科学导论》，为什么却不能同班？** 以这次改课为例，说明系统如何核对成员资格、时段和学分，以及数据库如何保证改课失败时仍留住原课表。系统只做选课前规划，实际报名和学分认定由教务及院系确认。

## 上台前准备

按 [README](../README.md#start) 安装依赖，激活虚拟环境。准备一个已创建、允许建 schema 的 PostgreSQL 专用演示库。下面示例使用本地默认开发账号，数据库名为 `ustc_planner_demo`。脚本只接受 `DEFENSE_DATABASE_URL`，请按实际环境修改。无需另跑 `init-db` 或 `--seed`。

Windows PowerShell

```powershell
$env:DEFENSE_DATABASE_URL = 'postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner_demo'
python scripts/defense_demo.py --serve
```

macOS / Linux

```sh
export DEFENSE_DATABASE_URL='postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner_demo'
python scripts/defense_demo.py --serve
```

[演示脚本](../scripts/defense_demo.py)先运行真实数据库实验，核对结果并恢复演示课表，再启动仅监听本机的工作台。默认不使用环境中的 DeepSeek 密钥。端口占用时可加 `--port 5051`，使用终端打印的地址。只跑实验可省略 `--serve`。

- 打开[甲的课程 X](http://127.0.0.1:5050/plans/demo-plan?course=X&member=A)和[乙的实变函数](http://127.0.0.1:5050/plans/demo-plan?member=B&course=MATH301)。两个窗口共享同一个计划，分别选中甲、乙。
- 保留终端的五行实验结果，放大字体，供演示结束后展示。现场不依赖外网、模型或实时抓取。
- 迁移、模拟数据和网页写入都在唯一的 `defense_…` schema 中。按 Ctrl+C 正常退出，或脚本遇到普通异常时，会清理这个 schema。强制结束进程可能留下临时 schema。请使用直连 PostgreSQL 的专用演示库，避免与日常数据混用。

## 四页 PPT 和一次现场演示

| 时间 | 屏幕 | 操作与讲解 |
| --- | --- | --- |
| 0:00–0:25 | 选题背景 | 甲读人工智能，乙读计算机技术。两人想上同一个班，还要分别核实 3 学分如何认定。 |
| 0:25–1:05 | [四层架构图](layered-architecture.md) | 浏览器提交班次，Flask 组织业务判断，psycopg 执行参数化 SQL，PostgreSQL 持久化共享计划。强调一门课有多个班次，一个班次可以有多段上课时间。 |
| 1:05–2:35 | 双窗口工作台 | 甲展开 X02 的「学分与报名依据」。乙加入 `MATH301-01`，甲刷新。乙再移除，甲刷新，共同班次数应为 **1 → 0 → 1**。 |
| 2:35–3:50 | 事务时序及终端实测 | 展示下面的独立实验，解释计划行锁、读已提交和外键失败回滚。 |
| 3:50–4:40 | 查询计划对比 | 说明首屏为什么只给 `section_id` 建索引，以及全量扫描为什么仍然合理。 |

剩余 20 秒用于切屏。时间充足时，在恢复初始课表后打开[全部课程](http://127.0.0.1:5050/plans/demo-plan?member=A&course=ALL)，用本地顾问核对 3 个已确认、5 个待核实、2 个已排除。这个分布只对应 10 个演示班次。[系统模块图](system-modules.md)、[完整 ER 图](er-diagram.svg)和[接口清单](api-reference.md)供追问时查阅。

### 备用页 · 甲乙各有一个班可上，交集却为空

以下截图来自 v0.2.0 的固定演示数据。实变函数用于模拟课表占用，将它加入计划并不表示取得了报名资格。

| 乙加课前，甲乙都可上 X02 | 乙加课后，甲只能上 X02，乙只能上 X01 |
| --- | --- |
| ![加课前的两个班次和双方学分依据](screenshots/demo-before.png) | ![加课后两个班次分别与甲乙冲突](screenshots/demo-after.png) |

## 如何证明第二次改课确实等待并回滚？

先区分两次演示。页面执行单班加退。以下是单独的三连接实验，通过[计划服务](../app/services/plan_service.py)整组替换乙的锁课，故意在第二条记录制造外键失败。

| 步骤 | 数据库观察 | 说明 |
| --- | --- | --- |
| 1 | 乙先锁定 `SEM101-W8`，T1 在外层事务里换成 `SEM101-W9`，暂不提交 | X02 覆盖第 1–8 周。两次讲座的星期和节次相同，只有第 8 周冲突。 |
| 2 | T2 尝试写入 `MATH301-01` 和不存在的班次。`pg_blocking_pids(T2 的进程号)` 包含 T1 的进程号 | 两个写连接都用 `FOR UPDATE OF p` 锁同一条计划记录。即使原课表为空，也有一行可以锁。 |
| 3 | 第三个连接仍读到第 8 周讲座 | T1 的修改尚未提交。READ COMMITTED 下，每条普通查询只看到该语句开始时已经提交的数据。 |
| 4 | T1 提交。T2 获锁后第二次插入违反外键，SQLSTATE 为 `23503` | 删除旧记录和插入第一条合法记录都随 T2 一起回滚。 |
| 5 | 重读得到第 9 周讲座，X02 恢复可选。计划更新时间与 T1 的写入值一致 | 失败的 T2 没有破坏 T1 的结果。脚本核对完成后移除讲座，恢复双窗口演示条件。 |

演示脚本观察真实阻塞关系，不靠固定延时猜测。进程号每次不同。未观察到等待、未触发预期外键错误或结果不符时，脚本以非零状态退出。行锁只解决同时执行的写入排序，旧页面稍后提交时还需要单独的版本校验。

## 性能对照 · 首屏为什么多读一个班次？

页面显示 30 个班次，多读第 31 个用于判断下一页。下表来自 [2026-12-14 的执行计划](query-plans.txt)，PostgreSQL 16.16，2,882 个班次，5,786 条时段。每组预热 2 次、采样 11 次。仅比较数据库执行时间中位数，不含规划、网络和页面渲染。

| 查询范围 | 无新增索引 | 四列 B-tree | 单列 B-tree |
| --- | ---: | ---: | ---: |
| 首屏 31 个班次，98 条时段 | 0.640 ms | 0.634 ms | **0.130 ms** |
| 全学期 2,882 个班次 | 5.416 ms | 5.350 ms | 5.318 ms |
| 新增索引大小 | 0 KiB | 272 KiB | 136 KiB |

- 首屏按 `section_id` 过滤。四列索引下仍走顺序扫描。采用[单列索引](../db/migrations/003_indexes.sql)后改走位图索引扫描和位图堆扫描，查询中位耗时下降约 **79.7%**。
- 全量查询需要读大部分行，三组均选择顺序扫描。这里的微小耗时差不足以证明稳定收益。
- 实际周次保存在 `SMALLINT[]` 中。奇偶周的起止范围可能重叠，实际周集合仍然错开。服务在 Python 中求交集，当前时段 SQL 没有周次交集条件。

### 使用自己的快照

按[查询基准说明](query-optimization.md)在独立测试库中配置 `DATABASE_URL` 并提前准备教务快照。以下第二行只读 JSON，无需连接数据库，适合在现场投影。文件名请按实际路径替换。

```sh
python scripts/benchmark_queries.py data/catalog-2026-fall.json --mode current --runs 11 --out data/plans-current.json
python scripts/defense_demo.py --plans data/plans-current.json
```

讲解时保留报告中的抓取日期、班次规模、摘要和数据库版本。[12 月 21 日的质量核验](data-quality-report.md)有 2,883 个班次，不能与上表 2,882 个班次的耗时直接比较。新测结果以本机同一份快照的前后对照为准。
