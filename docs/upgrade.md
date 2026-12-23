# 从 v0.1.0 升级到 v0.2.0

适用于已经用 PostgreSQL 保存计划、锁课或自定义规则的用户。版本差异见[更新记录](../CHANGELOG.md)。首次体验请看 [README](../README.md#start)。

**本次无需重建数据库。** 与 `v0.1.0` 相比，编号迁移仍是 001–003。新增的培养方案通过 `sync-rules` 写入。只更新代码，数据库的可选方案列表不会自动补齐。

## 1. 停止写入并备份

停止 Flask 和其他写入进程，记下 `git rev-parse HEAD`、数据库名和一个已有计划的锁定班次。另存自己改过的规则 JSON。建议先在恢复出来的副本上试升级。

以下命令使用 PostgreSQL 客户端工具，示例使用默认本地账号。按实际连接修改主机、端口、用户名和库名。`pg_dump` 不会读取应用的 `.env`。将备份存在仓库外私有目录，换用未占用的文件名。

```sh
pg_dump -h localhost -p 5432 -U ustc -d ustc_planner -Fc -f ../planner-before-upgrade.dump
pg_restore --list ../planner-before-upgrade.dump
```

确认备份成功，目录中能看到 `shared_plans` 和 `rule_templates` 等对象。要验证数据可以恢复，按文末步骤恢复到一个独立空库。

## 2. 更新代码和规则

先在 [Releases](https://github.com/zhy617/ustc-course-planner/releases) 确认 `v0.2.0` 已发布。以下命令假设工作区干净，`origin` 指向本仓库。获取标签并切换到固定版本，不会更新本地 `main`。若标签不存在或切换失败，请停止升级。

```sh
git fetch origin tag v0.2.0
git switch --detach v0.2.0
```

已下载该版本源码包的用户可跳过 Git 命令，在解压后的项目根目录恢复本地配置。激活虚拟环境，确认 `DATABASE_URL` 仍指向目标库。

```sh
python -m pip install -r requirements.txt
python scripts/validate_rules.py
python -m flask --app app init-db
python -m flask --app app sync-rules
```

> [!WARNING]
> 不要使用 `--reset`、`--seed`、`seed-demo` 或页面上的重置演示操作。它们会删除已有数据。也不要在这个库里运行集成测试。

- `init-db` 仅应用未记录的迁移。完整的 v0.1.0 库应显示「无新增迁移」。
- `sync-rules` 按模板 ID 更新定义，并重建对应的课程池和约束。直接在数据库里修改的同名模板会被覆盖。计划、锁课和已修课程无需重新导入。
- 真实开课与评课快照可独立更新，升级无需再次抓取。旧数据库不会因此自动获得新的评课数据。

## 3. 核对结果

运行 `python -m flask --app app run`，在同一个实例中检查以下内容。

| 核对项 | 预期结果 |
| --- | --- |
| [健康检查](http://127.0.0.1:5000/api/health) | HTTP 200，返回 PostgreSQL 版本 |
| [可选方案](http://127.0.0.1:5000/api/rules) | 仅含仓库默认模板时，CLI 同步 12 份，接口返回 9 份可选方案。另 3 份是继承基线 |
| 原有计划 | 用原地址打开，成员、锁定班次和已修记录与备份前一致。核对学分缺口和自定义门槛 |
| 顾问 | 不勾选云端选项，按当前列表分析。可查看已确认、待核实、已排除三组，分析后锁定班次保持不变 |

## 需要回退时

停止服务，保留升级后的库用于排查。用具备建库权限的账号新建空库，恢复升级前的备份。示例中的 `ustc_planner_restore` 必须是新库名。任一步失败就停止，不要向已有业务库覆盖恢复。

```sh
createdb -h localhost -p 5432 -U ustc ustc_planner_restore
pg_restore --exit-on-error --no-owner -h localhost -p 5432 -U ustc -d ustc_planner_restore ../planner-before-upgrade.dump
```

切回之前记下的提交，按旧版 `requirements.txt` 安装依赖。将 `DATABASE_URL` 的库名改为 `ustc_planner_restore`，再启动服务核对原计划。环境变量优先于 `.env`。恢复出的库只包含备份时的数据，升级后新增的记录需要另行核对。
