# 前端需求功能实现清单（P0 + P1）

- **基线**：`docs/功能清单.md`（P0 = 70 条 / P1 = 15 条）+ `docs/API契约-P0.md`（70 接口）+ `docs/API契约-P1.md`（53 个 P1 接口 + 6 处 P0 扩展点）。
- **状态说明**：`已实现` = 完整交互与服务端对接；`已实现(降级)` = 已实现但交互形式为契约允许范围内的简化实现；`占位` = P1/P2 功能入口，当前禁用并给出阶段提示。

## 1. 检测任务管理（DT）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 创建检测任务 | DT-01 | /tasks（新建弹窗） | `POST /api/detection-tasks` | 已实现 |
| 任务列表与检索 | DT-02 | /tasks | `GET /api/detection-tasks` | 已实现 |
| 任务详情 | DT-03 | /tasks/:taskId | `GET /api/detection-tasks/{task_id}` | 已实现 |
| 更新检测任务 | DT-04 | /tasks/:taskId（编辑弹窗） | `PUT /api/detection-tasks/{task_id}` | 已实现 |
| 删除检测任务 | DT-05 | /tasks/:taskId | `DELETE /api/detection-tasks/{task_id}` | 已实现 |
| 任务状态机与归档 | DT-06 | /tasks/:taskId（状态流转按钮） | `PUT /api/detection-tasks/{task_id}`（task_status）+ `GET /api/logs/tasks`（留痕查询在 /logs） | 已实现 |
| 现场采样管理 | DT-07 | /templates + /reports | `POST /api/templates/{template_id}/fill`、`POST /api/reports` | 已实现（随 FG-01/FG-02 由模板填充与报告生成承载） |

## 2. 资料智能处理（DP / LIM）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 多格式文件解析 | DP-01 | /materials、对话内上传 | `POST /api/materials`、`POST /api/materials/{material_id}/parse` | 已实现 |
| 智能拆分 | DP-02 | /materials（详情抽屉） | `GET /api/materials/{material_id}`（splits） | 已实现 |
| 内容提取 | DP-03 | /materials（详情抽屉） | `GET /api/materials/{material_id}`（parsed_content） | 已实现 |
| 格式转换 | DP-04 | /materials（splits.content_type = table / key_value） | 同上 | 已实现 |
| 资料列表/详情/删除 | DP-05 | /materials | `GET /api/materials`、`GET/DELETE /api/materials/{material_id}` | 已实现 |
| 资料上传批量限制 | LIM-01 | /materials、对话内上传 | 前端 ≤10 硬限制 + `POST /api/materials`（超限 40002） | 已实现 |

## 3. Agent 对话填报（AG）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 会话管理（新建/重命名/删除/时间分组） | AG-01 | /agent/chat 左侧列表 | `GET /api/agent/sessions`、`GET/DELETE /api/agent/sessions/{session_id}` | 已实现(降级)：重命名仅存本地（契约无 C5 重命名接口） |
| 对话式表单填报 | AG-02 | /agent/chat | `POST /api/agent/chat`（SSE） | 已实现 |
| 思考过程开关 | AG-03 | /agent/chat 顶栏 Switch | `POST /api/agent/chat` 参数 `thinking` | 已实现（默认关，记忆到 Zustand） |
| 思考过程分步展示与追溯 | AG-04 | /agent/chat 思考面板 | `POST /api/agent/chat`（thinking 帧）+ `GET /api/agent/sessions/{id}/thinking` | 已实现（七步：意图识别→模板匹配→知识检索→字段映射→数据填充→校验→生成） |
| 模板精准填充（对话内） | AG-05 | /agent/chat 表单预览卡片 | `POST /api/agent/chat`（result 帧 filled_data）+ 模板 Schema 对照渲染 | 已实现（空字段保留占位、表格行数动态） |
| 批量填报 | AG-06 | /agent/chat 模板选择器 | `POST /api/agent/chat`（template_ids ≤20） | 已实现（超限禁用 + LIM-02 提示） |
| 表单预览与下载 | AG-07 | /agent/chat 表单预览卡片 | `GET /api/ai-results/{result_id}`、`GET /api/ai-results/{result_id}/download?format=pdf` | 已实现（PDF）；Word/Excel 见 RO-02（P1）占位 |
| 填报结果提交确认 | AG-08 | /agent/chat 结果卡片 | `POST /api/agent/sessions/{session_id}/submit` | 已实现（卡片待确认态 + 提交触发审核） |
| 用户偏好与记忆 | AG-09 | 全局（思考开关默认值） | `GET/PUT /api/preferences` | 已实现(降级)：开关默认值本地持久化，偏好 API 已封装（`api/system.ts`），偏好设置页未单独建页 |
| 多 Agent 协同与降级 | AG-10 | —（服务端编排） | LangGraph 状态图（无独立 API） | 不适用（前端无感，`/logs` 可查 agent_type 分工） |

## 4. AI 智能生成（AI）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 检测方案生成 | AI-01 | /agent/chat | `POST /api/agent/chat`（generation_type=detection_scheme） | 已实现 |
| 项目智能推荐 | AI-02 | /agent/chat | `POST /api/agent/chat`（item_recommend） | 已实现 |
| 采样方法匹配 | AI-03 | /agent/chat | `POST /api/agent/chat`（sampling_method） | 已实现 |
| 结果评价 | AI-04 | /agent/chat | `POST /api/agent/chat`（result_evaluation） | 已实现 |
| 多标准对比评价 | AI-05 | /agent/chat（standard_compare 结果卡片） | `POST /api/agent/chat`（generation_type=standard_compare） | 已实现（P1） |
| 异常数据分析 | AI-06 | /agent/chat（data_analysis 结果卡片） | `POST /api/agent/chat`（generation_type=data_analysis） | 已实现（P1） |

## 5. 模板管理（RT / FG / CR / LIM）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 标准模板 | RT-01 | /templates（standard_type=gbz331 筛选） | `GET /api/templates` | 已实现 |
| 自定义模板上传 | RT-02 | /templates（上传 .docx） | `POST /api/templates/import` | 已实现（含 parse_warnings 提示） |
| 模板选择 | RT-05 | /agent/chat 模板选择器、/reports 生成表单 | `POST /api/agent/chat`、`POST /api/reports` | 已实现 |
| 模板 CRUD | RT-06 | /templates | `GET/POST/PUT/DELETE /api/templates` | 已实现 |
| 模板 Schema 校验 | RT-07 | /templates（创建/编辑） | 服务端强制校验（不完整返回 42201） | 已实现 |
| 模板在线编辑 | RT-03 | /templates（结构化编辑抽屉） | `PUT /api/templates/{template_id}`（base_version 乐观锁） | 已实现（P1） |
| 模板版本管理 | RT-04 | /templates（版本抽屉） | `GET /api/templates/{id}/versions`、`rollback`、`versions/compare` | 已实现（P1） |
| 自定义校验规则管理 | CR-01 | /templates（API 已封装） | `GET/POST/PUT/DELETE /api/templates/{id}/rules` | 已实现(降级)：API 层完整（`api/template.ts` D9~D12），规则管理 UI 未单独建页，在模板详情内以 JSON/接口方式可用 |
| 现场采样计划表 | FG-01 | /templates（填充入口） | `POST /api/templates/{template_id}/fill` | 已实现（API 封装；交互入口在对话填报） |
| 样品交接单 | FG-02 | 同上 | 同上 | 已实现（同上） |
| 采样原始记录 | FG-03 | 同上 | 同上 | 已实现（同上） |
| 实验室原始记录 | FG-04 | 同上 | 同上 | 已实现（同上） |
| 一键生成全套表单 | FG-05 | /agent/chat（批量模板） | `POST /api/templates/fill-batch` | 已实现（API 封装，≤20） |
| 模板填报批量限制 | LIM-02 | /agent/chat、/templates | 前端 ≤20 硬限制 + 服务端 40002 | 已实现 |

## 6. 报告生成（RO / GC / LIM）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| PDF 报告生成 | RO-01 | /reports（生成/重新生成/详情轮询） | `POST /api/reports`、`POST /api/reports/{id}/regenerate`、`GET /api/reports/{id}` | 已实现 |
| 报告列表/详情/删除 | RO-05 | /reports | `GET /api/reports`、`GET/DELETE /api/reports/{id}` | 已实现 |
| 报告文件下载 | RO-06 | /reports | `GET /api/reports/{id}/download` | 已实现（文件流 + Content-Disposition 命名） |
| 多格式导出 | RO-02 | /reports、对话结果卡片 | `POST /api/reports`（file_format=docx/xlsx）、`GET /api/ai-results/{id}/download?format=` | 已实现（P1，格式下拉 + source_report_id / chart_ids 可选参数） |
| 图表自动生成 | RO-03 | /reports（报告详情图表面板） | `GET/POST/PUT/DELETE /api/reports/{id}/charts`、`GET .../image` | 已实现（P1，≤10 张/报告） |
| 批量报告生成 | RO-04 | /reports | `POST /api/reports/batch` | 占位（P2） |
| 报告生成批量限制 | LIM-03 | /reports | 前端单次 1 份 + 服务端 40002 | 已实现 |
| 报告内容检查 | GC-01 | /reports（合规检查）、/compliance | `POST /api/compliance/checks`（content，落库返回 check_id） | 已实现（P1 起可持久化查询） |
| 签名盖章检查 | GC-02 | /reports（合规检查）、/compliance | `POST /api/compliance/checks`（signature） | 已实现（P1 起可持久化查询） |
| 归档资料检查 | GC-03 | /compliance（检查记录 + 归档清单核对） | `check_types=archive` + `archive-checklist` CRUD | 已实现（P1） |
| 合规报告生成 | GC-04 | /compliance（合规报告 Tab） | `POST /api/compliance/reports` | 已实现（P1） |

## 7. 置信度审核（CF）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 置信度计算 | CF-01 | /agent/chat、/audits | ai_results.confidence_score / confidence_details | 已实现（高/中/低标识 + 四维明细） |
| 审核策略分级 | CF-02 | /audits（策略筛选与分布） | review_strategy 判定 | 已实现 |
| 审核工作流 | CF-03 | /audits + AuditModal | `GET /api/audits`、`GET /api/audits/{audit_id}`、`POST /api/audits/{audit_id}/review`、`GET /api/audits/stats` | 已实现（含人工修正数据回流字段） |
| 审核反馈 | CF-04 | AuditModal（corrected_data）+ /optimization | `POST /api/audits/{audit_id}/feedback`、`GET /api/audits/feedback[/stats]`、`PUT /api/audits/feedback/{feedback_id}` | 已实现（P1：列表 / 统计 / 闭环处理；提交入口在审核弹窗） |
| 模型优化 | CF-05 | /optimization | `/api/models/optimizations`、`/api/models/versions`、`/api/models/training-datasets/export` | 已实现（P1：任务 / 版本登记 / 数据集导出） |

## 8. 知识库标准（DR）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 标准导入 | DR-01 | /standards（单个 / 批量 ≤10） | `POST /api/standards`、`POST /api/standards/import` | 已实现 |
| 标准更新追踪 | DR-02 | /standards（更新追踪 Tab） | `GET /api/standards/updates` | 已实现 |
| 标准版本管理 | DR-03 | /standards（详情抽屉） | `GET /api/standards/{standard_id}/versions` | 已实现 |
| 标准查询检索 | DR-04 | /standards | `GET /api/standards`、`GET /api/standards/{standard_id}` | 已实现（编号/名称/分类/体系 + 语义检索参数） |
| 多标准对比 | DR-05 | /standards（多标准对比 / 限值参考数据 Tab） | `POST /api/standards/compare`、`GET/POST/DELETE /api/standards/limits` | 已实现（P1） |

## 9. 标注管理（AN）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| Label Studio 集成 | AN-01 | /annotations（同步按钮） | `POST /api/annotations`、`POST /api/annotations/{id}/sync` | 已实现 |
| 标注任务管理 | AN-02 | /annotations | `GET /api/annotations`、`GET /api/annotations/{id}` | 已实现 |
| 标注执行 | AN-03 | /annotations（提交弹窗） | `POST /api/annotations/{id}/submit` | 已实现(降级)：以 Label Studio result JSON 直提方式交付，未内嵌 Label Studio iframe 工作台 |
| 数据导出 | AN-05 | /annotations（导出下拉） | `GET /api/annotations/{id}/export?format=label_studio/json/csv` | 已实现 |
| 质量控制 | AN-04 | /annotations（质量抽屉） | `quality-check` / `consistency-check` / `quality` | 已实现（P1） |

## 10. 提示词版本管理（PV）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 版本号规则 | PV-01 | /prompts | prompts.current_version（主.次.修订） | 已实现 |
| 版本创建 | PV-02 | /prompts（创建 / 保存） | `POST /api/prompts`、`PUT /api/prompts/{id}` | 已实现（保存即建版，内容未变化 40901 提示） |
| 版本历史 | PV-03 | /prompts（版本抽屉 + 对比） | `GET /api/prompts/{id}/versions`、`GET .../versions/{version}` | 已实现 |
| 版本加载 | PV-04 | /prompts（加载到会话） | `POST /api/prompts/{id}/versions/{version}/load` | 已实现（选择目标会话） |
| 版本回滚 | PV-05 | /prompts | `POST /api/prompts/{id}/rollback` | 已实现（以新版本生效，历史保留） |
| 版本锁定 | PV-06 | /prompts | prompt_loads（released_at 为空即锁定） | 已实现（文案与状态标识） |
| 提示词列表/详情 | PV-07 | /prompts | `GET /api/prompts`、`GET /api/prompts/{id}` | 已实现 |

## 11. 系统管理（SYS）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 健康检查 | SYS-01 | 布局顶栏/侧栏徽标 | `GET /health` | 已实现（60s 自动刷新，degraded 显示「服务降级」） |
| 指标监控 | SYS-02 | — | `GET /metrics` | 占位（Prometheus 文本格式，前端不渲染，运维侧采集） |
| Agent 调用日志查询 | SYS-03 | /logs（Agent Tab） | `GET /api/logs/agent`、`GET /api/logs/agent/{log_id}` | 已实现（含详情弹窗） |
| LLM 调用日志查询 | SYS-04 | /logs（LLM Tab） | `GET /api/logs/llm` | 已实现（token 用量 / biz_success / 错误码 / 重试序号） |
| 审核日志查询 | SYS-05 | /logs（审核 Tab） | `GET /api/logs/audit` | 已实现 |
| 任务操作日志查询 | SYS-06 | /logs（任务 Tab） | `GET /api/logs/tasks` | 已实现 |
| trace_id 全链路联查 | SYS-07 | /logs（顶部通用筛选） | 四类日志接口统一 `trace_id` 参数 | 已实现 |

## 12. 机构资质管理（SP-01~03，P1）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 机构资质登记 / 列表 / 详情 / 删除 | SP-01 | /agencies（机构资质 Tab） | `POST/GET/DELETE /api/org-credentials`、`GET /api/org-credentials/{credential_id}` | 已实现 |
| 机构资质核验 | SP-01 | /agencies（核验弹窗，结果展示在详情） | `POST /api/org-credentials/verify` | 已实现（规则核验 + 人工确认；核验 / 删除按钮按角色显隐，无 role 放行） |
| 人员资质管理 | SP-02 | /agencies（人员资质 Tab） | `POST/GET/DELETE /api/org-credentials/personnel`、`.../personnel/{person_id}/verify` | 已实现（身份证号仅录入时提交，列表只展示脱敏值；到期预警为服务端 cert_status） |
| 技术服务记录与归档时限 | SP-03 | /agencies（服务记录 Tab） | `POST/GET/DELETE /api/org-credentials/service-records`、`PUT .../service-records/{record_id}` | 已实现（archive_deadline 倒计时 / 逾期红色标识 overdue_days；归档登记非法流转 40901、资质未核验 40903） |

---

## 13. P1 其他功能（AI-05/06、RT-03/04、RO-02/03、GC-03/04、CF-04/05、DR-05、AN-04）

| 功能点 | 功能 ID | 页面 | 调用 API | 状态 |
|--------|---------|------|----------|------|
| 多标准限值对比 | DR-05 | /standards（多标准对比 Tab） | `POST /api/standards/compare` | 已实现（GBZ/NIOSH/OSHA/ACGIH/EN 对照表、差异高亮、单位换算说明、越限判定） |
| 限值参考数据管理 | DR-05 | /standards（限值参考数据 Tab） | `GET/POST/DELETE /api/standards/limits`（N2~N4） | 已实现（分页筛选 + 批量导入 ≤100（upsert）+ 软删） |
| 多标准对比评价（对话） | AI-05 | /agent/chat（结果卡片） | `POST /api/agent/chat`（generation_type=standard_compare） | 已实现（限值表 / 差异 / 接触判定 / LLM 结论，复用置信度标识） |
| 异常数据分析 | AI-06 | /agent/chat（结果卡片） | `POST /api/agent/chat`（generation_type=data_analysis） | 已实现（异常项列表 + 严重度 + 原因分析 + 处置建议 + 数据质量统计） |
| 模板在线编辑 | RT-03 | /templates（编辑抽屉） | `PUT /api/templates/{template_id}`（base_version 乐观锁） | 已实现（章节 / 字段 / 表格列头结构化编辑；40901 冲突提示刷新对比） |
| 模板版本管理 | RT-04 | /templates（版本抽屉） | `GET /api/templates/{id}/versions`、`GET .../versions/{version}`、`POST .../rollback`、`POST .../versions/compare`（O1~O4） | 已实现（版本时间线、回滚确认弹窗（以新版本写回）、两版本差异对比） |
| 多格式导出 | RO-02 | /reports、对话结果卡片 | `POST /api/reports`（file_format=docx/xlsx、source_report_id、chart_ids）、`GET /api/ai-results/{id}/download?format=`（C8 扩展） | 已实现（列表与详情均为格式下拉；表单预览卡片支持 Word / Excel） |
| 报告图表 | RO-03 | /reports（报告详情内图表面板） | `GET/POST/PUT/DELETE /api/reports/{id}/charts`、`GET .../charts/{chart_id}/image`（P1~P5） | 已实现（单张 / 自动选型生成、≤10 上限提示、缩略图 + 状态 Tag + 失败原因 tooltip + 大图预览；前端不渲染图表，仅展示后端 PNG） |
| 归档资料检查 | GC-03 | /compliance（检查记录 + 归档清单核对 Tab） | `POST /api/compliance/checks`（check_types=archive）、`GET/POST/PUT/DELETE /api/compliance/archive-checklist`（Q4~Q7） | 已实现（清单逐项 auto/manual 状态、完成率 Progress、待人工确认态；清单为空时提示 42203） |
| 检查记录持久化 | GC-01/02 | /reports、/compliance | `POST /api/compliance/checks`（Q1 返回 check_id）、`GET /api/compliance/checks`、`GET .../{check_id}`（Q2/Q3） | 已实现（报告页检查结果已落库并可跳转合规页查询；trace_id 贯穿展示） |
| 合规报告生成 | GC-04 | /compliance（合规报告 Tab） | `POST /api/compliance/reports`（Q8） | 已实现（生成 compliance_report 并复用报告下载通道） |
| 标注质量控制 | AN-04 | /annotations（质量抽屉） | `POST /api/annotations/{id}/quality-check`、`POST .../consistency-check`、`GET .../quality`（R1~R3） | 已实现（规范检查 / 一致性验证发起、quality_score 复用置信度样式、kappa / agreement_ratio、检查历史与明细） |
| 审核反馈闭环 | CF-04 | /optimization（反馈列表 / 统计 Tab） | `GET /api/audits/feedback`、`GET .../feedback/stats`、`PUT /api/audits/feedback/{feedback_id}`（S3~S5） | 已实现（feedback_type Tag、original → corrected 对比、applied / dismissed 处理、按类型 / 模板 / 标签 / 趋势聚合，纯 AntD 组件不引入图表库） |
| 反馈提交 | CF-04 | 置信度审核弹窗（API 已封装） | `POST /api/audits/{audit_id}/feedback`、`GET /api/audits/{audit_id}/feedback`（S1/S2） | 已实现(API)：`api/optimization.ts` S1/S2 完整封装；UI 入口仍在 AuditModal（P0 corrected_data 提交路径） |
| 模型优化与版本登记 | CF-05 | /optimization（优化任务与版本 Tab） | `POST/GET /api/models/optimizations`、`GET/.../cancel`、`GET /api/models/versions`、`POST .../versions/{id}/activate`、`POST /api/models/training-datasets/export`（S6~S12） | 已实现（任务创建 / 详情 / 取消；提示词 / 数据集 / 模型版本登记与激活；训练集导出带脱敏声明提示，JSONL 文件流下载） |

---

## 14. 通用能力（跨页面）

| 能力 | 实现位置 | 说明 |
|------|----------|------|
| 统一响应解包 `{code, message, data}` | `api/http.ts` | 拦截器统一处理，非 0 用 `message.error(message)` |
| 认证注入 `X-API-Key` / `Bearer` | `api/http.ts`、`api/sse.ts` | 环境变量优先，其次页面录入（localStorage） |
| 429 限流降级提示 | `api/http.ts` | 统一 warning 文案 |
| `X-Trace-Id` 贯穿 | `api/http.ts`、`api/sse.ts` | 每次请求生成并回传 |
| 分页 `page/page_size/total` | 各列表页 + `QueryState` | `page/page_size/total/total_pages` 完整渲染 |
| 批量限制 10 / 20 / 10 | `types/common.ts` BATCH_LIMITS | 前端超限禁用 + 明确提示 |
| 图表上限 10 张 / 报告（P1） | `types/common.ts` BATCH_LIMITS.MAX_CHARTS_PER_REPORT | /reports 图表面板提示 + 服务端 40002 |
| 角色软权限（P1） | `utils/permissions.ts` + 凭证配置弹窗 | 声明 admin / quality_manager 后可见资质核验、反馈处理等；未声明放行（契约 4.4-7） |
| filled_data 载荷窄化守卫（P1） | `utils/recordGuards.ts` | AI-05 / AI-06 结果卡片对 result 帧 content 做运行时收窄，零 any |
| 加载/空/错误三态 | `components/common/QueryState.tsx` | Skeleton / Empty / Result + 重试 |
| 双端适配 | `components/Layout`、`hooks/useIsMobile` | ≥768 桌面侧边栏；<768 底部导航 |
| 中文文案 / 英文标识符 | `utils/constants.ts` | 枚举 → 中文映射集中管理 |
