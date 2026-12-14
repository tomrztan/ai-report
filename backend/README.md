# 职业卫生智能管理系统 · 后端（P0）

> 设计基线：《职业卫生智能填报生成需求和架构设计说明书.md》v6.0
> 表结构基线：`backend/sql/schema.sql`（17 张核心表 + `reports` / `standards` 补充表）
> API 契约基线：`docs/API契约-P0.md`（70 个 P0 接口）

## 1. 技术栈

| 层 | 选型 |
|---|---|
| 框架 | FastAPI + Uvicorn（async） |
| ORM | SQLAlchemy 2.x（async）、Alembic（生产迁移） |
| 数据库 | 生产 PostgreSQL 15+（JSONB）；开发/集成测试 sqlite（aiosqlite + JSON） |
| Agent | LangGraph 状态图（未安装时使用内置执行器，语义一致）+ AgentTeams 分层协同 |
| LLM | GLM-5（temperature=0.15）→ Ollama fallback（`LLM_FALLBACK_URL`）→ MockLLM（无密钥降级） |
| 向量库 | Chroma（`VECTOR_DB_TYPE=chroma`）；未配置时本地降级实现（哈希词袋 + 余弦相似度） |
| PDF | WeasyPrint（HTML→PDF）；缺失时内置纯 Python 降级渲染器 |
| 解析 | pdfplumber / python-docx / openpyxl；OCR（paddleocr/easyocr）与 whisper 为延迟导入 |

## 2. 目录结构

```
backend/
├── app/
│   ├── main.py                 # 应用入口（create_app）
│   ├── config.py               # pydantic-settings 配置（密钥只读环境变量）
│   ├── constants.py            # 枚举字典 / 错误码 / GBZ 331 合规要素清单
│   ├── db.py                   # 异步引擎、会话工厂、init_database、健康检查
│   ├── api/
│   │   ├── middleware.py       # trace_id 中间件、统一异常处理、生命周期钩子
│   │   ├── deps.py             # DbSession / CurrentUser / 分页依赖
│   │   ├── router.py           # 路由聚合（70 个 P0 接口）
│   │   └── routes/             # detection_tasks / materials / agent / templates /
│   │                           # reports(E+F) / audits / prompts / standards /
│   │                           # annotations / logs(K+M) / ops(L)
│   ├── core/
│   │   ├── errors.py response.py     # 业务异常体系与 {code, message, data} 响应包
│   │   ├── llm_client.py mock_llm.py # LLM 三级降级 + 限速/重试/熔断 + Mock 模式
│   │   ├── template_engine.py        # 模板精准填充引擎（AG-05 / RT-07 / FG-01~05）
│   │   ├── vector_store.py           # Chroma 轻封装 + 本地降级
│   │   ├── pdf_renderer.py           # WeasyPrint + 中文字体配置 + 降级渲染
│   │   ├── metrics.py security.py scheduler.py
│   ├── agents/
│   │   ├── harness.py          # Harness 约束引擎（输入/工具/输出约束 + 上下文管理）
│   │   ├── graph.py            # LangGraph 状态图 + 检查点持久化 + 降级恢复
│   │   ├── state.py            # AgentState（§9.1）
│   │   └── workers/            # team_leader / form_filler / report_generator / auditor / knowledge_retriever
│   ├── services/               # 业务服务（任务/资料/生成/置信度/审核/报告/合规/提示词/标准/标注/日志/偏好）
│   ├── schemas/                # Pydantic 请求模型
│   ├── models/                 # ORM（与 schema.sql 一一对应）
│   └── utils/                  # 日志（log_calls 装饰器）、脱敏、trace_id、分页
├── seeds/                      # GBZ 331 内置模板（5 套）+ 默认提示词 + AgentTeam
├── sql/schema.sql              # 架构师冻结 DDL（只读基线）
├── alembic/ + alembic.ini      # 生产迁移脚手架（env.py 已配置）
├── tests/                      # pytest + sqlite + MockLLM
├── requirements.txt / .env.example / pytest.ini / README.md
```

## 3. 启动

```bash
cd backend
python -m venv .venv && source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements.txt
cp .env.example .env                                    # 按需修改

# 初始化种子数据（GBZ 331 模板 + 默认提示词 + AgentTeam，亦可由启动钩子自动执行）
python -m seeds.runner

# 开发启动（建表使用 create_all，开发模式）
uvicorn app.main:app --reload --port 8000
# 文档：http://localhost:8000/docs
```

生产环境建表使用 Alembic（权威 DDL 为 `sql/schema.sql`）：

```bash
export DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/oh
alembic upgrade head        # 或 psql -f backend/sql/schema.sql 后使用 alembic 增量
```

## 4. 测试

```bash
cd backend
pytest -q                    # 全部用例（sqlite + MockLLM，无外部依赖）
pytest tests/test_template_engine.py -q
pytest tests/test_confidence.py -q
pytest tests/test_api_contract_smoke.py -q
```

测试约定（`tests/conftest.py`）：
- 每个用例独立 sqlite 文件库（`create_all` + 幂等种子）；
- `LLM_MODE=mock`：不依赖外部 LLM API，输出确定性；
- `VECTOR_DB_TYPE=local`：不依赖 Chroma；
- `AUTH_ENABLED=false`：身份取 `X-User-Id` 请求头，缺省 `anonymous`。

## 5. MockLLM / 规则式降级模式

| 场景 | 行为 |
|---|---|
| 未配置 `LLM_API_KEY`（`LLM_MODE=auto`） | 自动进入 MockLLM：意图识别走关键词规则、字段映射走规则匹配、正文生成返回确定性 Markdown |
| `LLM_MODE=mock` | 强制 Mock（测试/演示） |
| GLM 调用失败 | 自动 fallback 到 `LLM_FALLBACK_URL`（Ollama，OpenAI 兼容端点） |
| GLM 与 fallback 均失败 | 返回 `50002 LLM 不可用`；Agent 链路经 `error_handler` 降级单 Agent 后用规则式路径接续 |

降级不影响功能可用性，但结果 `confidence_details.llm_provider` 会标注实际使用的提供方（`mock` / `glm` / `ollama`），便于审核侧识别。

## 6. Windows 中文字体配置（PDF）

WeasyPrint 需要显式注册中文字体，否则中文渲染为方框：

```env
PDF_RENDERER=auto
PDF_FONT_FILES=C:/Windows/Fonts/msyh.ttc,C:/Windows/Fonts/simhei.ttf
PDF_FONT_FAMILY=Microsoft YaHei
```

- 常见字体：微软雅黑 `msyh.ttc`、黑体 `simhei.ttf`、宋体 `simsun.ttc`；
- `PDF_RENDERER=weasyprint` 时强制使用 WeasyPrint（未安装则报错）；
- `PDF_RENDERER=auto` 且 WeasyPrint 不可用时，自动降级为内置纯 Python 渲染器
  （无第三方依赖，保留章节/字段/表格结构；中文以 `?` 占位，响应头 `X-Renderer: fallback` 标记，
  生产环境务必安装 WeasyPrint）。

## 7. 认证（P0 默认关闭）

契约 §1.1 支持 `Authorization: Bearer <JWT>` 或 `X-API-Key`。P0 阶段 `AUTH_ENABLED=false`
（默认），便于本地开发与联调；置为 `true` 后：

- `X-API-Key` 必须与 `API_KEY` 一致；或
- `Authorization: Bearer <JWT>`（`JWT_SECRET` 签发，HS256，有效期 `ACCESS_TOKEN_EXPIRE_MINUTES`）。

签发示例：`python -c "from app.core.security import create_access_token; print(create_access_token('user1'))"`

## 8. 可观测性

- **trace_id**：中间件生成/透传，响应头 `X-Trace-Id` 回写；贯穿 `ai_results` / `audit_logs` /
  `llm_api_logs` / `thinking_records`；`GET /api/logs/trace/{trace_id}` 一键联查（SYS-07）。
- **日志查询**：`/api/logs/agent`（数据源 `thinking_records`）、`/api/logs/llm`、
  `/api/logs/audit`、`/api/logs/tasks`（`bill_no` = 任务编号）。
- **指标**：`GET /metrics`（Prometheus 文本），含 `agent_calls_total`、
  `llm_request_duration_seconds`（histogram）、`llm_calls_total`、`template_fill_success_ratio`、
  `ai_result_confidence_bucket`、`audit_pending_total`。
- **LLM 调用日志**：每次调用必写 `llm_api_logs`；请求脱敏（`api_key`/`authorization`/`token` 掩码、
  身份证/手机号掩码）、响应截断（`LLM_LOG_PAYLOAD_LIMIT`）。

## 9. 关键设计决策与偏差说明

1. **LangGraph 可选**：节点/边在 `GraphSpec` 中显式声明，内置顺序执行器为默认实现；
   `to_langgraph()` 可将同一 `GraphSpec` 映射为 LangGraph `StateGraph`。检查点统一持久化到
   `conversations.context.checkpoint`（DB 级、可跨进程恢复），失败恢复为**接续**而非回滚。
2. **主键类型**：ORM 使用 `BigInteger().with_variant(Integer(), "sqlite")` 自增主键；
   PostgreSQL 生成 `BIGSERIAL`（与 `GENERATED ALWAYS AS IDENTITY` 语义等价），sqlite 退化为
   `INTEGER PRIMARY KEY`。生产 DDL 以 `sql/schema.sql` 为准。
3. **JSON 字段**：`JSON().with_variant(JSONB(), "postgresql")`，默认值用 SQL 字面量 `'{}'` /
   `'[]'`（PG 隐式转 jsonb，两端兼容）。
4. **`reports.error_message`**：契约 E3 的失败原因存于 `reports.content["error_message"]`
   （`schema.sql` 未定义该列，ORM 不加列以保持与 DDL 严格一致）。
5. **Agent 调用日志数据源**：`/api/logs/agent` 基于 `thinking_records`
   （`agent_type`/`operation`/payload 存于 `metadata`），P0 未新增表以满足 19 张表冻结基线；
   `audit_logs` 的 `operation` 枚举被 CHECK 约束冻结，故任务「创建/更新」类操作日志暂不入库
   （K5 仅覆盖审核/归档类动作），如需扩展需架构师修订 DDL。
6. **限速与重试**：`llm_client` 内置令牌桶（10 QPS）与错误分类重试
   （401/403 熔断不重试、429 降速 1 次、5xx/网络指数退避 ≤3 次），
   语义等价于 `aiolimiter` + `tenacity`，但可精确表达契约的错误分类策略，故未引入这两个依赖。
7. **`Idempotency-Key`**：中间件记录并回显响应头 `X-Idempotency-Key`，P0 不强制去重（契约 §1.1）。
8. **DR-02 标准更新追踪**：`SYNC_SCHEDULE` 的 cron 语义由外部调度器触发
   `POST /api/standards/updates/run`；内置 `STANDARD_CHECK_INTERVAL_SECONDS` 周期任务为可选实现。
   P0 检查器为显式降级结论（「数据源未接入」），不伪造更新。

## 10. 生产部署红线（复验放行条件）

1. **必须** `AUTH_ENABLED=true` 且显式配置 `JWT_SECRET`（强随机）：缺失时启动即失败
   （`app/config.py` 模型校验器 + `app/core/security.py` 无回退密钥），不允许为通过校验而回退默认值。
2. **必须**管控 `/docs`、`/redoc`、`/openapi.json` 暴露面：容器化部署由 `frontend/nginx.conf`
   对三者返回 404；直连后端端口时需在网关层同样封禁。
3. `CORS_ORIGINS` 使用显式来源白名单，禁止 `*`；`LLM_TEMPERATURE` 保持 0.1~0.2。
4. 容器化部署、环境变量清单与常见问题见 `docs/部署手册.md`（含 §6 生产检查清单）。
