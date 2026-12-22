# B 上传前验证记录

> 本页保留历史结果；最新收尾复测见文末。历史段落中的“未提交”不代表当前状态。

日期：2026-12-14（Asia/Shanghai）。基线：`37285211d00d236cebd21b74fb168c0281e2e406`。

环境：Windows，Python **3.12.10**，PostgreSQL **17.7**；使用仓库 requirements.txt：Flask 3.1.0、psycopg 3.2.3、python-dotenv 1.0.1、pytest 8.3.4。使用仅监听本机的专用临时数据库，无生产数据参与。

## 结果

`python -m pytest tests -q`：**44 passed in 13.05s，0 failed，0 skipped**。
原有 38 项覆盖规则、候选查询、接口、个人档案、事务回滚和 HTML 页面；新增 B 的 6 项测试覆盖以下情况：

| 检查 | 结果 |
|---|---|
| 真实 run_migrations 入口依次执行 001、002，再次调用不重复执行 | 通过 |
| SQL 29 类非法写入、合法边界、第 8/9 周、半途回滚和级联删除 | 通过 |
| 故障 003 使 001/002 整批回滚，包括账本和函数 | 通过 |
| 旧数据非法周次、跨学期锁课、错误资格课程各自阻止升级 | 通过 |
| 失败升级保留原记录，新增列回滚，修正后能重试 | 通过 |
| 独立验证器在空库与升级后各执行 29 类错误断言，共 58 次 | 通过 |
| 旧锁课学期回填；两个连接的父班次修改受 FK 锁阻挡 | 通过 |

上表按覆盖点列出，不代表 pytest 用例数量。SQL 反例已纳入 pytest。原始日志见 [b-evidence/](b-evidence/)。

## 复现

在 Python 3.12 的仓库根目录执行：

```powershell
python -m pip install -r requirements.txt
$env:DATABASE_URL='postgresql://测试用户:密码@localhost:5432/专用测试库'
python scripts/verify_b_constraints.py
python -m pytest tests -q
```

**仓库原有集成测试会重建测试库 public schema，必须使用专用测试库。** B 新测试和独立验证器只创建与清理自己的随机 schema。数据库不可用时 pytest 会跳过数据库测试，独立验证器直接失败；本次无跳过。

## 审查发现与修复

原本地交付基于 3ab2bf5，002 自带 BEGIN/COMMIT。最新 A 代码已经由 run_migrations 管理事务。上传前移除 002 的事务控制语句，新增故障 003 反例，验证不会提前提交调用方事务。A 的应用实现和 001 未修改。

本机默认 Python 3.11 无法解析最新应用中的 3.12 f-string 语法；改用项目规定的 Python 3.12.10 后完成全部 44 项测试，没有改写应用语法来规避环境要求。

ER 图覆盖 15 张表，依据 001 与 002；PNG/SVG 已导出并目视检查。db-design.md 说明 JSONB/数组的范式折中，未将课程池 JSON 选择器误称为强外键关系。

## 未验证项

实际双浏览器窗口操作、真实教务数据升级、其他 PostgreSQL 版本、队友独立复现、C 尚未提交的性能索引。接口测试中新 Flask 实例的验证不等同于实际浏览器演示。

## 2026-12-17：合并 C 变更后的复测

实测代码：`5d87a97ada96e673dce376d487ff549e45b7b49b`，包含 B #10/#11 及 C #12/#13。本轮分支仅修改文档和证据，没有改变被测应用、SQL 或测试代码。

环境：Windows、Python 3.12.10、PostgreSQL 17.7、requirements.txt 固定版本。专用临时 PostgreSQL 只监听 127.0.0.1:55439，无业务数据。DEEPSEEK_API_KEY 设置为单个空格，使用本地解析路径，不验证外部 AI 服务可用性。

工作区实际执行：

```powershell
$env:DATABASE_URL='postgresql://postgres@127.0.0.1:55439/postgres'
$env:DEEPSEEK_API_KEY=' '
& work/py312/python.exe -m pytest work/publish-repo/tests -q -p no:cacheprovider
& work/py312/python.exe work/publish-repo/scripts/verify_b_constraints.py
```

| 验证 | 实际结果 | 原始输出 |
|---|---|---|
| 全量 pytest | **49 passed in 15.19s，0 failed，0 skipped** | [pytest-followup.txt](b-evidence/pytest-followup.txt) |
| B 独立验证器 | **ALL B CONSTRAINT CHECKS PASSED**；两轮各 29 类错误、合法边界、旧库拒绝/修复/升级、并发父表 FK 锁等待 | [constraints-followup.txt](b-evidence/constraints-followup.txt) |

较 12/14 的 44 项，新增覆盖来自 C 的三项查询/工作台测试和两个参数化并发分支。本轮未新增测试。B 成功迁移期望已包括 003，失败迁移整体回滚断言保留。

本轮完成 C 索引与查询结构/语义复核，详见 [b-review-c.md](b-review-c.md)。官方快照接口返回 HTTP 401，未独立重跑 C 原性能基准。真实双窗口、真实教务数据升级及 D 独立验收仍未完成，不因 49 项通过而标为完成。

## 2026-12-22：最终数据库收尾复测

应用基线 `5ce1511e15f3cdb91ff94150ab125f44fc7efd84`。本分支增加 6 个 expect_error 判错用例；生产应用、迁移 SQL 不变。环境为 Windows、Python 3.12.10、PostgreSQL 17.7，requirements.txt 固定依赖，专用本机库。

```powershell
$env:DATABASE_URL='postgresql://postgres@127.0.0.1:55439/postgres'
$env:DEEPSEEK_API_KEY=' '
& work/py312/python.exe -m pytest work/publish-repo/tests -q -p no:cacheprovider
& work/py312/python.exe work/publish-repo/scripts/verify_b_constraints.py
```

| 检查 | 结果 | 日志 |
|---|---|---|
| 12/21 原基线全量 | 55 passed in 24.32s | [pytest-baseline-final.txt](b-evidence/pytest-baseline-final.txt) |
| 12/22 新增用例后全量 | 61 passed in 20.19s，0 failed，0 skipped | [pytest-final.txt](b-evidence/pytest-final.txt) |
| 12/22 独立约束验证 | ALL B CONSTRAINT CHECKS PASSED | [constraints-final.txt](b-evidence/constraints-final.txt) |

中间一次因临时数据库未运行而产生 12 skipped，独立验证器同时连接失败；没有计为通过。启动专用库后重跑得到上表结果。新版 SQLSTATE 注入用例不能代替实际 PG18/19 的版本验收。D 待审分支和真实教务快照未纳入本次代码基线；其完整数据库验收仍待团队补充。
