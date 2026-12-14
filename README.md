# Occupational Health Intelligent Management System

A full-stack intelligent management system for occupational health technical service organizations, built around **conversational Agent form filling / report generation / confidence-graded review**.

> Design baseline: `职业卫生智能填报生成需求和架构设计说明书.md` (v6.0) at the repo root — the single authoritative requirement & architecture document. In case of conflict, the document prevails over code.

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Tech Stack](#tech-stack)
- [Repository Layout](#repository-layout)
- [Quick Start](#quick-start)
- [Testing](#testing)
- [Docker Deployment](#docker-deployment)
- [Key Design Decisions](#key-design-decisions)
- [Documentation](#documentation)
- [Development Status](#development-status)

---

## Overview

The system targets occupational health technical service agencies and digitizes the full workflow:

1. **Conversational Agent form filling** — users select national-standard (GBZ 331) templates and upload survey materials in a chat interface; the Agent parses materials, maps fields, fills forms strictly according to the template schema, and streams its reasoning process step by step.
2. **Confidence-graded review** — every AI-generated result carries a confidence score (0–1) that routes it through automatic approval, sampling review, or mandatory human review.
3. **Report generation & compliance checks** — GBZ 331 Appendix H style Markdown/PDF/Word/Excel report generation, plus signature/seal and content compliance inspection.

Development is organized in priority tiers (P0 → P1 → P2), driven by function IDs (DR/AI/RT/FG/RO/GC/DP/AN/CF/SC/MC series) from the requirement document.

## Key Features

### P0 (delivered)

- **Standards knowledge (DR-01~04)**: standard import, update tracking, versioning, retrieval.
- **AI generation (AI-01~04)**: detection plan generation, project recommendation, sampling method matching, result evaluation — all with traceable limit lookups.
- **Templates (RT-01/02/05)**: standard & custom template management with Excel-placeholder-driven schema import.
- **Form generation (FG-01~05)**: five form categories plus full-suite generation; strict schema-conformant filling (field names/order/types, table headers, sections 100% identical to the template; empty fields keep placeholders; table rows generated per actual data).
- **Reports (RO-01)**: PDF report rendering (national-standard original-format Excel and PDF export).
- **Compliance (GC-01/02)**: report content and signature/seal compliance checks.
- **Document processing (DP-01~04)**: multi-format parsing (Word/PDF/Excel/CSV, OCR fallback for scanned PDFs), intelligent splitting, content extraction, format conversion, vectorized retrieval.
- **Annotation (AN-01/02/03/05)**: Label Studio integration — task creation, execution, export; auto-annotation after material parsing.
- **Confidence & review (CF-01/02/03)**: confidence computation (entity/relation/completeness/logic four dimensions), graded review policy, review workflow.
- **Agent chat full chain**: reasoning-process toggle, form preview & download, precise template filling, multi-template batch filling, checkpoint resume, historical fill reuse.

### P1 (delivered)

- Multi-standard comparison (DR-05, AI-05), anomaly data analysis (AI-06)
- Template online editing & version management (RT-03/04)
- Word/Excel export & charts (RO-02/03)
- Archive checking & compliance reports (GC-03/04)
- Annotation quality control (AN-04)
- Review feedback & model optimization (CF-04/05)
- Agency qualification management (SP-01~03)
- Multi-tenancy: shared database with `tenant_id` row-level isolation, tenant menu packages, platform admin governance plane
- Fill-quality gates: evidence citations (QL-01), structured-output contract repair (QL-02), explicit nullable protocol with pending-field lists (QL-03)

### P2 (delivered)

- Batch report generation (RO-04, ≤10 reports per request)

## Tech Stack

| Layer | Choice |
|---|---|
| Backend | FastAPI + Uvicorn (async), SQLAlchemy 2.x (async) + Alembic |
| Database | PostgreSQL 15+ (JSONB); sqlite for dev/unit tests |
| Agent | LangGraph state graph (optional bridge; built-in executor is semantically equivalent) + AgentTeams hierarchy (Manager → TeamAdmin → TeamLeader → Workers) |
| LLM | GLM-5 (temperature 0.1–0.2) → OpenAI-compatible fallback (Ollama) → MockLLM when no key is configured |
| Vector DB | Milvus / Chroma; local hash-based fallback implementation |
| Knowledge graph | Neo4j (form relations, graph-RAG neighborhood expansion; in-memory fallback) |
| Object storage | MinIO (optional; local disk fallback) |
| PDF | WeasyPrint → headless Edge/Chrome → built-in pure-Python fallback |
| Parsing | pdfplumber / python-docx / openpyxl; OCR via paddleocr/easyocr (lazy import) |
| Annotation | Label Studio (refresh-token auto-exchange) |
| Frontend | React 18 + TypeScript (strict) + Ant Design 5 + Vite + Zustand + TanStack Query + React Router 6 |
| Desktop | Electron 33 shell (thin client, reuses the web frontend) |
| Deployment | Docker Compose; Nginx reverse proxy |

## Repository Layout

| Path | Description |
|------|-------------|
| `职业卫生智能填报生成需求和架构设计说明书.md` | Authoritative requirement & architecture baseline (v6.0) with P0/P1/P2 priorities |
| `backend/` | FastAPI backend (app/ business code, sql/schema.sql DDL, seeds/ GBZ 331 built-in templates, tests/, alembic/, Dockerfile) |
| `frontend/` | React 18 + TS + AntD 5 frontend (Vite, 11+ pages, see `frontend/IMPLEMENTATION.md` for feature→page→API mapping) |
| `desktop/` | Electron desktop shell (thin client over the deployed backend; NSIS installer) |
| `docs/` | Feature list, API contracts (P0/P1/multi-tenant), test reports, code review reports, integration reports, deployment & user manuals, five design documents |
| `Yuxi-main/Yuxi-main/` | Reference source only (yuxi-knowledge platform): Agent orchestration, RAG, middleware patterns — not part of the product |
| `.claude/agents/` | 6 subagents: system-architect, backend-developer, frontend-developer, test-engineer, code-reviewer, integration-engineer |
| `.claude/skills/` | Orchestration skill `occupational-health-dev` + tech-standard / API-contract quick references |
| `.claude/commands/` | `/start` (end-to-end dev orchestration), `/review` (code review) |

## Quick Start

### Backend

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows (source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
cp .env.example .env              # edit as needed; keys only from environment variables

python -c "import app.main; print('ok')"   # import smoke check
python -m seeds.runner            # load GBZ 331 built-in templates + default prompts + AgentTeam

uvicorn app.main:app --reload --port 8000
# Swagger: http://127.0.0.1:8000/docs   Health: /health   Metrics: /metrics
```

Without `LLM_API_KEY` the backend automatically runs in **MockLLM mode** (rule-based intent recognition, deterministic outputs) — no external dependencies, no billing.

### Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173 (vite proxies /api → 127.0.0.1:8000)
npm run typecheck  # tsc --noEmit (strict)
npm run lint       # eslint, 0-warning threshold
npm run build      # typecheck + vite build → dist/
```

Desktop ≥768px renders a sidebar layout; <768px switches to an H5 mobile layout (top bar + bottom tab navigation) — no separate build required.

### Authentication

Development defaults to `AUTH_ENABLED=false` (identity from the `X-User-Id` header, default `anonymous`). For production, set `AUTH_ENABLED=true` with an explicit strong-random `JWT_SECRET` — the app refuses to start without it. Login: `POST /api/auth/login` (JWT with tenant claims). See `backend/.env.example` and `docs/部署手册.md` §6.1.

## Testing

```bash
cd backend
python -m pytest -q                                    # full suite (sqlite + MockLLM, no external deps)
python -m pytest tests/test_template_engine.py -q      # single module
```

Test conventions (`tests/conftest.py`): per-case isolated database, `LLM_MODE=mock`, `VECTOR_DB_TYPE=local`, `AUTH_ENABLED=false`. Full regression against real PostgreSQL uses `TEST_DATABASE_URL` pointing at a dedicated test database (each case TRUNCATE + reseed) — never point tests at the development database.

## Docker Deployment

```bash
cp .env.example .env      # JWT_SECRET required; production must set AUTH_ENABLED=true
docker compose up -d --build
curl http://localhost:8080/health    # expect code=0 / status=ok; /docs expected 404 (nginx blocks it)
```

Deployment details (WeasyPrint system deps, Chinese fonts, SSE reverse proxy, production checklist) are in `docs/部署手册.md`; end-to-end acceptance cases E2E-01~13 in `docs/集成报告-P0.md`.

## Key Design Decisions

- **Precise template filling**: filling follows the template schema exactly — field names/order/types, table column headers and section structure must match 100%; empty fields keep placeholders (never deleted/merged/skipped); table row count follows the actual data.
- **Confidence-graded review**: ≥0.95 auto-approve; 0.85–0.94 sampled review; <0.85 mandatory human review. LLM temperature stays at 0.1–0.2.
- **Observable reasoning**: a toggleable seven-phase reasoning chain (`intent_recognition → template_matching → knowledge_retrieval → field_mapping → data_filling → validation → generation`) persisted to `thinking_records` and streamed via SSE.
- **Multi-agent with degradation**: LangGraph state graph + DB-level checkpoints in `conversations.context.checkpoint`; failure recovery is *resume*, not rollback; multi-agent failures degrade to single-agent rule-based paths.
- **Prompt version management**: `major.minor.patch` versioning; saving creates a version; prompts can be loaded and locked per session (locked for the session's lifetime); rollback supported.
- **Batch limits**: ≤10 files per upload, ≤20 templates per fill batch, ≤10 reports per generation — exceeding limits is explicitly rejected.
- **Traceability**: a `trace_id` threads through `ai_results` / `audit_logs` / `llm_api_logs` / `thinking_records`; every LLM call is logged (masked, truncated); full log query APIs.
- **Security red lines**: LLM keys live only in environment variables — never in the database or logs; unified response envelope `{code, message, data}`; list endpoints paginate with `page/page_size/total`; multi-tenant isolation via `tenant_id` row-level filters enforced at every route/service/SQL layer.
- **LLM resilience**: token-bucket rate limiting + error-classified retries (429 back-off, 5xx exponential back-off, auth failures circuit-break) + provider fallback chain; every degradation is marked in the result's `confidence_details.llm_provider`.

## Documentation

| Document | Content |
|---|---|
| `docs/功能清单.md` | Function inventory with IDs and priorities |
| `docs/API契约-P0.md` / `docs/API契约-P1.md` / `docs/API契约-多租户.md` | Frozen API contracts |
| `docs/需求规格说明书.md` etc. | Five design documents (requirements spec, architecture, high-level & detailed design, agent architecture) |
| `docs/部署手册.md` | Deployment manual with production checklist |
| `docs/使用手册.md` | User manual |
| `docs/集成报告-P0.md` / `docs/集成报告-PG验证.md` | Integration & acceptance reports |
| `backend/README.md` / `frontend/README.md` | Per-project setup details (Chinese) |

## Development Status

- **Delivered**: P0 + P1 + P2 feature set in full, plus multi-tenancy, fill-quality gates (QL-01~05), document-pipeline stages (vectorized material retrieval, query rewrite, retrieval routing, arithmetic consistency checks), and an Electron desktop client.
- Actively iterated areas (most recent batches): conversational fill UX convergence, design-system theming (Web/desktop/H5), fill-quality root-cause fixes (fragment selection, table-row dedup, cell-budget batching), LLM reasoning transparency, and requirement/architecture conformance audit remediation.
- Detailed, up-to-date status (completed function IDs, in-flight work, key decisions, known issues) is maintained in the 「开发状态」(Development Status) section of `CLAUDE.md` — read it before resuming development.

---

## License

See [LICENSE](./LICENSE).
