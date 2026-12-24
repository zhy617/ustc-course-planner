# 3.3 科大选课助手接口清单

[Flask 路由](../app/views.py) 注册了 22 个 JSON 接口和 6 个页面、表单或下载入口。以下对应当前主线，顾问接口与 `v0.1.0` 的差异单独标注。默认本地地址为 `http://127.0.0.1:5000`。系统使用本地共享演示身份，没有账号登录或成员级鉴权。

- 花括号表示路径变量。示例计划为 `demo-plan`，成员为 `A`、`B`，课程号 `X` 对应具体班次 `X01` 和 `X02`。
- GET 的输入是查询参数。除最后一节的表单外，POST 请求正文使用 `application/json`。字段后的 `?` 表示可省略，`[]` 表示数组。DELETE 无需请求体。
- 成功通常为 HTTP 200 和 `ok: true`，表内列出其余关键字段。档案导出直接返回对象，AI 接口返回嵌套结构。常见失败为 400（参数或约束）、404（资源不存在），正文一般含 `ok: false` 和 `error`。只有明确返回 `rolled_back: true` 的响应才带回滚标记。

> **演示库专用**　初始化、重置及带 `--seed` 的初始化命令都会调用[演示种子](../app/services/demo_seed.py)，清空多张业务表再重建。重置并不限于路径中的单个计划。请勿对含有个人数据的库调用。

## 数据、规则与环境

| 方法与路径 | 输入 | 输出与作用 |
| --- | --- | --- |
| `GET /api/health` | 无 | `database`、`pg_version`，数据库不可达时返回 503 |
| `GET /api/rules` | `include_abstract?`，设为 `true` 包含抽象模板 | `count`、`templates[]` |
| `GET /api/rules/{template_id}` | 模板路径可含斜杠，如 `ustc/grad/0854/085404-cs-2025` | `rule_profile`，包含展开的课程池和规则 |
| `POST /api/import/catalog` | [开课快照](../examples/catalog-2026-fall.sample.json) | `imported` 对象含 `courses`、`sections`、`meetings` 三个计数 |
| `POST /api/import/reviews` | [评课快照](../examples/reviews-2026-fall.sample.json) | `imported_reviews` 条数 |
| `POST /api/demo/reset` | 无，重建演示库 | `plan_id`、`rule_templates`、`catalog`、`reviews` |

## 计划与学分

| 方法与路径 | 输入 | 输出与作用 |
| --- | --- | --- |
| `GET /api/plans/{plan_id}/candidates` | `course?`，省略或 `ALL` 查询全部课程 | `plan_id`、`semester`、`course`、`counts`、`candidates[]`、`individual_options[]`、`divergence_notice` |
| `GET /api/plans/{plan_id}/audits` | 无 | `audits` 按成员 ID 索引。未绑定模板时对应值为 `null`，否则读取 `rule_results[]` |
| `GET /api/plans/{plan_id}/members/{member_id}/locks` | 无 | 同一条 SQL 读取 `schedule_version` 和 `locked_section_ids[]`，不存在返回 404 |
| `POST /api/plans/{plan_id}/locks` | `member_id`、`expected_version`、`section_ids[]`、`deduplicate?`（默认 true） | **整组替换**，空数组清空。返回 `plan_id`、`member_id`、`locked_section_ids[]`、`schedule_version`。外键异常回滚 |
| `POST /api/plans/{plan_id}/members/{member_id}/locks/toggle` | `section_id`、`expected_version`、`action?` | 单班次操作，返回 `section_id`、`locked`、`locked_section_ids[]`、`schedule_version` |
| `POST /api/plans/{plan_id}/members/{member_id}/completed/toggle` | `course_code`、`course_name?`、`credits?`、`action?` | 按课程切换已修状态，返回 `course_code`、`completed` |
| `POST /api/plans/{plan_id}/members/{member_id}/template` | `rule_template_id`（传 `null` 或省略解除绑定）、`nickname?` | `member_id`、`nickname`、`rule_template_id` |
| `POST /api/plans/{plan_id}/members/{member_id}/rule-overrides` | `rule_overrides[]`，每项含 `rule_id` 及相应的 `min_credits`、`max_credits`、`min_courses` 或 `max_courses` | 返回保存的 `rule_overrides[]`。整组替换，传空数组恢复默认 |

两条 `toggle` 路由的 `action` 可取 `add` 或 `remove`。省略时翻转当前状态，重试可能撤销第一次操作。需要重复提交时请明确指定动作。

### 怎样读候选结果

- `candidates[].status` 为 `available`（可共同选修）、`pending`（时段或资格待核实）或 `blocked`（时间冲突或禁报）。用 `status_reason` 展示原因。禁报或硬冲突优先。否则，缺时段或缺资格依据的班次均进入待核实组，原因可同时列出。个人可选列表只包含该成员资格明确允许、时段已知且无硬冲突的班次。
- `candidates[].members[]` 中的 `eligibility`、`eligibility_source`、`conflicts` 和 `credit_module_display` 分别给出报名资格、依据、硬冲突和学分归类。`credit_impact.fills_rule_ids` 列出可补的规则。
- `audits.A.rule_results[]` 中的 `current_value`、`min_required`、`max_allowed`、`gap` 按 `metric` 解释。`credits` 的单位是学分，`courses` 是门数。保存回显不能替代重新查询审计结果。

## 好友、档案与占位

| 方法与路径 | 输入 | 输出与作用 |
| --- | --- | --- |
| `POST /api/plans/{plan_id}/members` | `nickname`、`rule_template_id?`，或传 `profile_json` 对象导入好友 | 新建返回 `member_id`、`nickname`、`rule_template_id`。导入时自动分配 ID 并返回下述导入统计 |
| `DELETE /api/plans/{plan_id}/members/{member_id}` | 路径中的成员 ID | `removed_member_id`，至少保留一名成员 |
| `GET /api/plans/{plan_id}/members/{member_id}/export` | 无 | 直接返回 [StudentProfile](../examples/student-profile-ai.sample.json)，包含个人规则与课表，分享前请核对内容 |
| `POST /api/plans/{plan_id}/members/{member_id}/import` | StudentProfile 原文，覆盖已有成员须传 `X-Schedule-Version` 请求头 | 按路径中的成员 ID 导入，返回 `plan_id`、`member_id`、`schedule_version` 与 `completed_courses`、`locked_sections`、`busy_slots` 计数 |
| `POST /api/plans/{plan_id}/members/{member_id}/busy-slots` | `label`、`weekday?`（1–7）、`start_period?`、`end_period?`（1–13）、`weeks?`（周次数组）、`hard?` | `slot` 含 `slot_id` 及占位字段。默认周一第 1–2 节、第 1–16 周，计入硬冲突 |
| `DELETE /api/plans/{plan_id}/members/{member_id}/busy-slots/{slot_id}` | 整数 `slot_id` | `deleted_slot_id`，回显请求的 ID，不提供实际删除行数 |

## 顾问与规则草案

| 方法与路径 | 输入 | 输出与作用 |
| --- | --- | --- |
| `POST /api/plans/{plan_id}/ai-advice` | `question?`、`course?`、`api_key?` | `request.allowed_section_ids`、`response.mode`、`response.recommendations[]`、`response.markdown_summary`、`response.error`。建议不写入课表 |
| `POST /api/ai/parse-rules` | `raw_text`、`base_rule_template_id?`、`api_key?` | `response` 含 `proposed_rule_overrides`、`proposed_custom_rules`、`confidence`、`ambiguities`。`requires_user_confirmation` 为 true，不自动应用 |

密钥建议只在服务端设置。配置密钥后请求可能发送到外部模型服务。未配置密钥时使用本地规则推荐或正则解析。自然语言解析产生的 `id/min/max` 草案须先人工确认，再按单位映射到个人门槛接口。

**[主线已合入的顾问增强](https://github.com/zhy617/ustc-course-planner/pull/19)**　顾问接口增加 `local_only`、`q`、`dept`、`level`、`limit`、`section_ids[]`。传 `local_only: true` 仅使用本地分析。可见班次号只缩小候选范围，问题上限 600 字。云端无法给出有效建议时可返回 `local_fallback`，应检查 `response.mode` 和 `response.error`。`v0.1.0` 不识别这些字段，不能依赖它们控制调用。

当前顾问返回 [`response.groups` 三组班次](model-5-ai-contract.md)，`available`、`pending`、`blocked` 分别表示已确认、待核实和已排除。`recommendations` 是已确认组的优先子集，空数组时仍可查看其他两组的依据。

<a id="schedule-version"></a>
## 课表写入协议

与 v0.2.0 相比，锁课写入新增必填版本。旧客户端请先升级。按计划和成员区分版本，适用于成员锁定班次，不能据此判断其他成员、已修记录或个人规则有没有变化。

1. 编辑前读取 `GET /api/plans/demo-plan/members/B/locks`。保存响应中的 `schedule_version` 和同一响应的班次列表。
2. 整组替换和单班加退在 JSON 中传 `expected_version`，取上一步的正整数。表单使用同名字段。覆盖已有成员档案时用 `X-Schedule-Version` 请求头传目标成员的版本，以保持便携档案格式不变。首次创建成员无需版本。
3. 成功后使用服务器返回的 `schedule_version`。版本由 PostgreSQL 序列分配，允许跳号，不能自行加一。整组保存、实际加退和档案覆盖会换版本。显式重复添加已锁定班次不会换版本。
4. 缺少版本返回 428，格式错误返回 400，版本冲突返回 409。先重新读取课表，请用户核对后再提交，不要替换版本号自动重试旧列表。服务在持有计划行锁时校验版本，写入失败时原课表和原版本一起保留。

## 可复现的请求与响应

在刚初始化的专用演示库执行以下 HTTP 请求，下面的 POST 会修改乙的本地课表。

```http
GET /api/plans/demo-plan/candidates?course=X HTTP/1.1
Host: 127.0.0.1:5000
```

响应的 `counts` 应为 `{"available":1,"pending":0,"blocked":1}`，共同可选班次为 X02。

先读取乙的课表。以下假设读到版本 2，保存后返回 3，请使用实际返回值。

```http
GET /api/plans/demo-plan/members/B/locks HTTP/1.1
Host: 127.0.0.1:5000
```

```http
POST /api/plans/demo-plan/locks HTTP/1.1
Host: 127.0.0.1:5000
Content-Type: application/json

{"member_id":"B","expected_version":2,"section_ids":["MATH301-01"]}
```

```json
{"ok":true,"plan_id":"demo-plan","member_id":"B","schedule_version":3,"locked_section_ids":["MATH301-01"]}
```

再次执行第一步，`available` 应降为 0，`divergence_notice` 说明甲乙的可选班次错开。若用保存成功后的新版本再传 `["MATH301-01","NON_EXISTENT_999"]`，请求返回 400，`rolled_back` 为 true。此前乙锁定的班次保留。相关测试见[后端集成用例](../tests/test_backend_pg_integration.py)。

## 页面、表单与下载

| 方法与路径 | 输入 | 输出与作用 |
| --- | --- | --- |
| `GET /` | 无 | 重定向至默认计划，空库显示初始化提示，连接失败返回 503 |
| `GET /plans/{plan_id}` | `member?`、`course?`、`q?`、`dept?`、`level?`、`limit?` | HTML 工作台。关键词、院系、层次筛选优先于课程号。列表默认 30，限制在 10–200，单课程可返回所有班次 |
| `POST /setup/init-demo` | 无 | 迁移并重建演示数据，重定向至演示计划或显示错误 |
| `POST /plans/{plan_id}/locks` | 表单 `member_id`、`expected_version`、重复字段 `section_ids`、`course?` | 保存成功后重定向，版本错误直接返回 400、409 或 428 |
| `POST /plans/{plan_id}/reset-demo` | 无 | 重建演示数据后重定向至计划页 |
| `GET /plans/{plan_id}/members/{member_id}/download` | 无 | 返回 JSON 附件 `student-profile-{plan_id}-{member_id}.json` |
