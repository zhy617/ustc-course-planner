# B 交接单

基线：`37285211d00d236cebd21b74fb168c0281e2e406`，2026-12-14。
设计分支：`task/02-b-db-design`；实现分支：`task/05-b-db-constraints`。
两个分支都以本次 main 基线为起点；先审查设计再审约束。具体提交号以对应 PR 为准。

## 交付

设计 PR 包含 15 张表的 ER 图源及 PNG/SVG、键/关系/范式和业务约束说明。
实现 PR 包含 002 迁移、SQL 反例、独立验证器、纳入 pytest 的 6 个测试用例、个人报告草稿、清单和实测记录。

上传前对照新 main 检查到统一迁移入口已由 A 实现，因此去掉旧本机版本 002 中的 BEGIN/COMMIT，交由 app.db.run_migrations 管理事务。新增“003 失败时 001/002 整批回滚”测试，防止迁移意外提交调用方事务。没有修改 A 的应用实现和 001。

## 接口与迁移

- 锁课新增自动派生 semester；A 现有 INSERT 显式列出三个字段，因此保持兼容。
- 日期/周次导入生成 min/max 的闭区间，符合 002 对实际周集合与包络的检查。
- 通过 `python -m flask --app app init-db` 按序迁移；无新增文件时再次执行应不重复运行。
- 直接用 psql 执行 002 时加 `-X -v ON_ERROR_STOP=1 --single-transaction`，先执行 001；不要逐语句提交。
- 非法旧数据升级失败会整体回滚；由来源负责人核对并修正，不静默删数据。
- 课程池/继承仍依赖现有 JSON 契约验证；002 不把时间冲突变成一律禁止写入的数据库规则。

## 验证与接手

安装 requirements.txt，设置专用测试库 DATABASE_URL，执行 `python scripts/verify_b_constraints.py` 和 `python -m pytest tests -q`。注意仓库原有集成测试会重建测试库 public schema，必须用专用测试库。新增 B 测试只创建随机 schema。结果详见 b-verification.md。

尚未代替队友完成 PR 审查、真实来源数据验收、真实浏览器双窗口演示、C 的索引审查；报告个人信息待本人核对。

**接手后的第一步：A 在设计 PR 核对 ER/范式，在实现 PR 核对事务与新列；D 用团队环境复跑上述命令并在 PR 留下实测结果。两者通过后由 A 合入，补齐任务关闭证据。**
