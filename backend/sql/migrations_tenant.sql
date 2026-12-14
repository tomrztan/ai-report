-- =============================================================================
-- 职业卫生智能管理系统 —— 多租户（MT）数据层幂等迁移（PostgreSQL 15+ 方言）
-- -----------------------------------------------------------------------------
-- 版本      : v1.2（多租户阶段 / Plan 冻结稿）
-- 编写角色  : system-architect
-- 需求基线  : docs/需求规格说明书.md §2.2（多租户模型 5 条）/ §3.16（MT-01~07）
-- 架构基线  : docs/架构设计说明书.md ADR-9（共享库共享 Schema + tenant_id 行级隔离）、
--             ADR-10（菜单功能包双层隔离）、§6.3 第 8 条（租户体系表设计）
-- 概要基线  : docs/概要设计说明书.md §2.16 / §4.2「租户体系」
-- 详细基线  : docs/详细设计说明书.md §2.15（多租户实现要点）
-- 执行方式  : psql -h <host> -U <user> -d ai_report -f backend/sql/migrations_tenant.sql
-- 幂等性    : CREATE TABLE/INDEX IF NOT EXISTS、ADD COLUMN IF NOT EXISTS、
--             DROP CONSTRAINT IF EXISTS、INSERT ... ON CONFLICT DO NOTHING，
--             可重复执行；全脚本包裹事务，任一语句失败整体回滚。
-- 适用对象  : 已按 schema.sql v1.1（37 表）建成的存量 PostgreSQL 库；
--             全新库可直接执行本脚本（或等待 schema.sql v1.2 并轨后建库）。
-- 边界说明  : 本脚本为存量库演进迁移，不改动 backend/sql/schema.sql（后续由架构师
--             将租户体系并轨为 schema.sql v1.2 作为全新库权威基线）；不改任何应用代码。
--
-- ============================ tenant_id 总口径 ================================
--   * 类型 VARCHAR(32)，与 tenants.tenant_id 同型；**列 nullable、无 DEFAULT**：
--     平台内置共享行（templates/prompts/语义种子 builtin 行）合法取 NULL，
--     租户私有行由应用层写路径强制注入（BaseRepository），不用 NOT NULL 静默兜底
--     （ADR-9：缺租户上下文的写入视为代码缺陷，禁止静默全表兜底）；
--   * 33 张租户私有表为**逻辑外键**（不建 FK 约束）：避免破坏既有 524+ 用例的
--     插入顺序与种子链路；引用一致性由应用层与专项隔离测试守护（见文末注释）；
--   * 每表建 idx_<table>_tenant 复合索引 (tenant_id, 主键/高频筛选列)，隔离查询
--     一律以前缀 tenant_id 等值过滤（ADR-9：一次租户等值过滤，无特殊分支）；
--   * 共享只读白名单（**不加** tenant_id，共 4 表）：standards（标准元数据）、
--     standard_limits（职业接触限值）、archive_checklist_items（内置归档清单）、
--     agent_teams（内置 Agent 团队编排配置）——平台 seed 维护、全租户只读共享
--     （SRS §3.16 MT-04），隔离过滤在仓储层白名单跳过；
--   * 混合归属表（templates/prompts/prompt_versions/semantic_terms 等含平台种子行的表）：
--     tenant_id IS NULL = 平台内置共享只读行；tenant_id = X = 租户私有行。
-- =============================================================================

BEGIN;


-- =============================================================================
-- 第一部分：租户体系新表（tenants / tenant_menu_packages / users）
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1/3 tenants 租户主表（MT-01 租户生命周期管理）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id   VARCHAR(32)  NOT NULL,
    tenant_name VARCHAR(128) NOT NULL,
    tenant_code VARCHAR(64)  NOT NULL,
    contact     VARCHAR(128),
    status      VARCHAR(16)  NOT NULL DEFAULT 'active',
    quota       JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_tenants PRIMARY KEY (tenant_id),
    CONSTRAINT uq_tenants_tenant_code UNIQUE (tenant_code),
    CONSTRAINT ck_tenants_status CHECK (status IN ('active', 'disabled'))
);

COMMENT ON TABLE tenants IS '租户主表（MT-01，仅超级管理员经 /api/admin/* 管理）：租户即隔离边界（SRS §2.2.1）；单租户私有化部署时仅存在 default 一个租户，隔离链路等效直通（ADR-9 / DEFAULT_TENANT_CODE）';
COMMENT ON COLUMN tenants.tenant_id   IS '租户唯一标识（UUID 短型，API 路径参数 {tenant_id}）；全部租户私有表 tenant_id 的引用目标（逻辑外键）';
COMMENT ON COLUMN tenants.tenant_name IS '租户名称（通常为职业卫生技术服务机构全称）';
COMMENT ON COLUMN tenants.tenant_code IS '租户编码（唯一，如 default）；DEFAULT_TENANT_CODE 配置项引用此编码定位兜底租户';
COMMENT ON COLUMN tenants.contact     IS '租户联系方式（联系人/电话，MT-01 登记）';
COMMENT ON COLUMN tenants.status      IS '租户状态：active 启用 / disabled 停用（MT-01 停用后其全部用户禁止登录，数据保留不删除）';
COMMENT ON COLUMN tenants.quota       IS '租户配额（JSONB，预留字段，当前版本不消费）：如 {max_users, max_tasks_per_month, max_llm_tokens_monthly}，为 SaaS 计量预留';
COMMENT ON COLUMN tenants.created_at  IS '创建时间';
COMMENT ON COLUMN tenants.updated_at  IS '更新时间（由 ORM onupdate 维护）';

-- ---------------------------------------------------------------------------
-- 2/3 tenant_menu_packages 租户菜单功能包配置表（MT-02 / ADR-10 双层隔离）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenant_menu_packages (
    package_id VARCHAR(36)  NOT NULL,
    tenant_id  VARCHAR(32)  NOT NULL,
    menu_key   VARCHAR(64)  NOT NULL,
    enabled    BOOLEAN      NOT NULL DEFAULT TRUE,
    config     JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_tenant_menu_packages PRIMARY KEY (package_id),
    CONSTRAINT uq_tenant_menu_packages_tenant_menu UNIQUE (tenant_id, menu_key),
    CONSTRAINT fk_tenant_menu_packages_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (tenant_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tenant_menu_packages_tenant ON tenant_menu_packages (tenant_id);

COMMENT ON TABLE tenant_menu_packages IS '租户菜单功能包配置表（MT-02，仅超级管理员分配）：menu_key 对应前端导航 key；未分配菜单前端不渲染 + 后端端点 require_menu(menu_key) 强校验 403（ADR-10 前后端双层隔离，直连 URL/绕过前端同样拒绝）；分配变更对租户下次请求生效；超级管理员不受包限制';
COMMENT ON COLUMN tenant_menu_packages.package_id IS '功能包配置唯一标识（UUID）';
COMMENT ON COLUMN tenant_menu_packages.tenant_id  IS '所属租户（FK → tenants.tenant_id，租户删除时级联删除配置）';
COMMENT ON COLUMN tenant_menu_packages.menu_key   IS '菜单 key（与前端 navItems.tsx 的 key 一致），取值清单：/agent/chat 智能填报、/tasks 检测任务、/materials 资料处理、/reports 报告管理、/audits 置信度审核、/prompts 提示词版本、/standards 知识库、/semantic 语义坐标系、/memory 上下文记忆、/annotations 标注管理、/compliance 合规检查、/agencies 机构资质、/templates 模板管理、/optimization 模型优化、/logs 系统日志；平台保留 key：/admin/tenants 租户管理（仅超级管理员导航，不参与租户功能包分配）';
COMMENT ON COLUMN tenant_menu_packages.enabled    IS '是否启用（FALSE 为临时下线该菜单，保留配置行便于重新启用）';
COMMENT ON COLUMN tenant_menu_packages.config     IS '菜单级配置（JSONB，预留）：如功能参数覆盖、可见性细粒度控制等';
COMMENT ON COLUMN tenant_menu_packages.created_at IS '创建时间';
COMMENT ON COLUMN tenant_menu_packages.updated_at IS '更新时间（由 ORM onupdate 维护）';

-- ---------------------------------------------------------------------------
-- 3/3 users 用户表（最小账号体系，MT-05 租户内用户与角色管理）
-- -----------------------------------------------------------------------------
-- 口令算法：复用 app/core/security.py::hash_password（PBKDF2-HMAC-SHA256，100_000 轮，
-- 存储格式 "pbkdf2$<salt>$<hexdigest>"，约 103 字符，VARCHAR(256) 足够）。
-- 身份裁定：user_id 为全局唯一账号标识（UUID），业务表既有 user_id/xxx_by 列
-- （VARCHAR(64)）一律引用本表 user_id——跨租户无歧义；username 仅在租户内唯一
-- （部分唯一索引），同一用户名可存在于不同租户。
-- 超级管理员不变式由 CHECK 约束强制：is_platform=TRUE 必须 tenant_id IS NULL。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    user_id       VARCHAR(64)  NOT NULL,
    username      VARCHAR(64)  NOT NULL,
    password_hash VARCHAR(256) NOT NULL,
    display_name  VARCHAR(128),
    role          VARCHAR(32)  NOT NULL DEFAULT 'tenant_admin',
    tenant_id     VARCHAR(32),
    is_platform   BOOLEAN      NOT NULL DEFAULT FALSE,
    status        VARCHAR(16)  NOT NULL DEFAULT 'active',
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at TIMESTAMPTZ,
    CONSTRAINT pk_users PRIMARY KEY (user_id),
    CONSTRAINT ck_users_role CHECK (
        role IN ('platform_admin', 'tenant_admin', 'project_manager', 'data_processor',
                 'annotator', 'annotation_reviewer', 'sampler', 'lab_analyst',
                 'report_editor', 'ai_reviewer', 'reviewer', 'signer')),
    CONSTRAINT ck_users_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT ck_users_platform_tenant CHECK (
        (is_platform = TRUE AND tenant_id IS NULL) OR
        (is_platform = FALSE AND tenant_id IS NOT NULL)),
    CONSTRAINT fk_users_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (tenant_id) ON DELETE RESTRICT
);

-- 部分唯一索引（PG 写法）：租户用户 (tenant_id, username) 租户内唯一；
-- 平台用户（tenant_id IS NULL）username 全局唯一。两条索引合并实现
-- 「UNIQUE(tenant_id, username) 覆盖 NULL 租户」语义（普通 UNIQUE 约束不拦截 NULL 重复）。
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_tenant_username
    ON users (tenant_id, username) WHERE tenant_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_platform_username
    ON users (username) WHERE tenant_id IS NULL;

COMMENT ON TABLE users IS '用户表（最小账号体系，MT-05）：角色对照 SRS §2.2.2 十二角色；租户管理员（tenant_admin）在本租户内管理用户与配置；超级管理员（platform_admin，is_platform=TRUE 且 tenant_id NULL）为平台级账号，仅可访问 /api/admin/*；登录链路须校验 users.status=active 且所属 tenants.status=active（MT-01 停用拒登）';
COMMENT ON COLUMN users.user_id        IS '用户唯一标识（UUID，全局唯一）；业务表 user_id/creator_id/uploaded_by/reviewer_id 等列的引用目标，跨租户无歧义';
COMMENT ON COLUMN users.username       IS '登录名；租户内唯一（部分唯一索引 uq_users_tenant_username），平台账号全局唯一（uq_users_platform_username）';
COMMENT ON COLUMN users.password_hash  IS '口令摘要（PBKDF2-HMAC-SHA256，格式 pbkdf2$<salt>$<hex>，由 app/core/security.py::hash_password 生成 / verify_password 校验）；明文口令绝不入库不入日志';
COMMENT ON COLUMN users.display_name   IS '展示名（列表/审核人署名显示）';
COMMENT ON COLUMN users.role           IS '角色（对照 SRS §2.2.2）：platform_admin 超级管理员 / tenant_admin 租户管理员 / project_manager 项目经理 / data_processor 资料处理员 / annotator 标注员 / annotation_reviewer 标注审核员 / sampler 现场工程师（采样）/ lab_analyst 实验室分析员 / report_editor 报告编制人 / ai_reviewer AI 审核员 / reviewer 审核人 / signer 签发人；角色权限不得越出租户菜单功能包（MT-05）';
COMMENT ON COLUMN users.tenant_id      IS '所属租户（FK → tenants.tenant_id，RESTRICT 防误删有用户的租户）；超级管理员恒为 NULL';
COMMENT ON COLUMN users.is_platform    IS '平台标识：TRUE 超级管理员（tenant_id 必为 NULL，仅可访问 /api/admin/* 平台端点）；FALSE 租户用户';
COMMENT ON COLUMN users.status         IS '账号状态：active 启用 / disabled 停用（租户管理员停用用户，MT-05）';
COMMENT ON COLUMN users.created_at     IS '创建时间';
COMMENT ON COLUMN users.updated_at     IS '更新时间（由 ORM onupdate 维护）';
COMMENT ON COLUMN users.last_login_at  IS '最近登录时间（登录链路写入，账号审计用）';


-- =============================================================================
-- 第二部分：存量表增 tenant_id 列（33 张租户私有表，逐表隔离口径见注释）
-- -----------------------------------------------------------------------------
-- 索引策略：每表一条 idx_<table>_tenant 复合索引；第二列默认取业务唯一键
-- （详情/写路径按 id + 租户过滤），高频筛选路径有据可查的表取筛选列
-- （如 split_results 按 material_id 加载片段、prompt_loads 按 session 解析锁定、
-- 日志表按 trace_id 联查）——每表注释注明选列理由。
-- =============================================================================

-- ------------------------- 2.1 业务主干（11 表） -------------------------

-- 隔离口径：检测任务为租户私有主干数据，直接归属创建租户；复合索引第二列取 task_id（详情/状态机写路径）
ALTER TABLE detection_tasks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN detection_tasks.tenant_id IS '所属租户（逻辑外键 → tenants.tenant_id，下同）；租户私有，读写强制租户过滤（MT-03）';
CREATE INDEX IF NOT EXISTS idx_detection_tasks_tenant ON detection_tasks (tenant_id, task_id);
CREATE INDEX IF NOT EXISTS idx_detection_tasks_tenant_status ON detection_tasks (tenant_id, task_status);

-- 隔离口径（MT-04 混合归属）：内置 GBZ 331 种子模板 tenant_id NULL = 平台共享只读（租户可消费不可修改）；
-- 自定义模板（RT-02 上传/RT-03 编辑）落创建租户；复合索引第二列取 template_id
ALTER TABLE templates ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN templates.tenant_id IS '归属租户：NULL = 平台内置共享模板（GBZ 331 种子，只读）；非空 = 租户自定义模板（MT-04 派生私有数据）';
CREATE INDEX IF NOT EXISTS idx_templates_tenant ON templates (tenant_id, template_id);

-- 隔离口径：会话为租户私有，归属发起用户所在租户；复合索引第二列取 session_id（C3 详情/续聊路径）
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN conversations.tenant_id IS '所属租户（归属发起用户所在租户）；租户私有';
CREATE INDEX IF NOT EXISTS idx_conversations_tenant ON conversations (tenant_id, session_id);

-- 隔离口径：上传资料为租户私有，随任务/会话归属；复合索引第二列取 material_id（详情/删除路径）
ALTER TABLE raw_materials ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN raw_materials.tenant_id IS '所属租户（经任务/会话归属，显式落列保证隔离查询不依赖多表 join，架构 §6.3-8）';
CREATE INDEX IF NOT EXISTS idx_raw_materials_tenant ON raw_materials (tenant_id, material_id);

-- 隔离口径：拆分片段随资料归属（与租户经 material 关联可推导仍显式落列）；热路径为按资料加载片段，第二列取 material_id
ALTER TABLE split_results ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN split_results.tenant_id IS '所属租户（随 raw_materials 归属，显式落列）；资料片段加载热路径 (tenant_id, material_id)';
CREATE INDEX IF NOT EXISTS idx_split_results_tenant ON split_results (tenant_id, material_id);

-- 隔离口径：AI 结果为租户私有核心产出；第二列取 result_id（详情/审核/下载主路径）
ALTER TABLE ai_results ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN ai_results.tenant_id IS '所属租户（经会话/任务归属，显式落列）；C7/C9 空 session_id 存量结果由回填归属 default 租户';
CREATE INDEX IF NOT EXISTS idx_ai_results_tenant ON ai_results (tenant_id, result_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_tenant_session ON ai_results (tenant_id, session_id);

-- 隔离口径：报告为租户私有；第二列取 report_id（详情/下载主路径）
ALTER TABLE reports ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN reports.tenant_id IS '所属租户（经任务归属，显式落列）；租户私有';
CREATE INDEX IF NOT EXISTS idx_reports_tenant ON reports (tenant_id, report_id);

-- 隔离口径：图表随报告归属；第二列取 report_id（图表按报告加载热路径）
ALTER TABLE report_charts ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN report_charts.tenant_id IS '所属租户（随 reports 归属，显式落列）';
CREATE INDEX IF NOT EXISTS idx_report_charts_tenant ON report_charts (tenant_id, report_id);

-- 隔离口径：自定义校验规则为创建租户私有（挂平台内置模板的规则仍属创建租户）；热路径为校验时按模板加载，第二列取 template_id
ALTER TABLE custom_rules ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN custom_rules.tenant_id IS '所属租户（创建租户私有；rule_id 单列唯一索引已有，复合索引服务按模板加载热路径）';
CREATE INDEX IF NOT EXISTS idx_custom_rules_tenant ON custom_rules (tenant_id, template_id);

-- 隔离口径（MT-04 混合归属）：版本历史随父模板归属——内置模板的版本行 tenant_id NULL（平台），
-- 自定义模板版本行落租户；第二列取 template_id（版本时间线热路径）
ALTER TABLE template_versions ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN template_versions.tenant_id IS '随父模板归属：内置模板版本 NULL = 平台；自定义模板版本 = 租户';
CREATE INDEX IF NOT EXISTS idx_template_versions_tenant ON template_versions (tenant_id, template_id);

-- 隔离口径：用户偏好/记忆为租户私有（MT-06）；user_id 引用全局唯一的 users.user_id，第二列取 user_id
ALTER TABLE user_preferences ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN user_preferences.tenant_id IS '所属租户（按用户归属；user_id 为全局唯一账号标识，租户隔离由本列保证）';
CREATE INDEX IF NOT EXISTS idx_user_preferences_tenant ON user_preferences (tenant_id, user_id);

-- ------------------------- 2.2 提示词配置（3 表） -------------------------

-- 隔离口径（裁定：租户私有 + 共享内置行）：seeds 内置提示词基线 tenant_id NULL = 平台内置共享只读；
-- 租户自建/派生提示词落租户 ID（MT-04）；提示词解析链「会话锁定 → 本租户最新 active →
-- 平台内置最新 active → 代码默认」；第二列取 prompt_id
ALTER TABLE prompts ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN prompts.tenant_id IS '归属租户：NULL = 平台内置基线（共享只读）；非空 = 租户私有提示词（MT-04 派生数据）';
CREATE INDEX IF NOT EXISTS idx_prompts_tenant ON prompts (tenant_id, prompt_id);

-- 隔离口径：版本行随父提示词归属（平台基线版本 NULL / 租户提示词版本落租户）；第二列取 prompt_id（解析链按提示词加载）
ALTER TABLE prompt_versions ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN prompt_versions.tenant_id IS '随父提示词归属：内置基线版本 NULL = 平台；租户提示词版本 = 租户';
CREATE INDEX IF NOT EXISTS idx_prompt_versions_tenant ON prompt_versions (tenant_id, prompt_id);

-- 隔离口径：加载锁定记录随会话归属（会话私有，即使锁定的提示词为平台内置）；热路径为会话提示词解析，第二列取 session_id
ALTER TABLE prompt_loads ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN prompt_loads.tenant_id IS '所属租户（随会话归属；被加载提示词可为平台内置行）';
CREATE INDEX IF NOT EXISTS idx_prompt_loads_tenant ON prompt_loads (tenant_id, session_id);

-- ------------------------- 2.3 标注（3 表） -------------------------

-- 隔离口径：标注任务为租户私有；第二列取 annotation_task_id（详情/执行主路径）
ALTER TABLE annotation_tasks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN annotation_tasks.tenant_id IS '所属租户（经资料归属，显式落列）；租户私有（MT-02 功能包可整体关闭该菜单）';
CREATE INDEX IF NOT EXISTS idx_annotation_tasks_tenant ON annotation_tasks (tenant_id, annotation_task_id);

-- 隔离口径：标注数据为租户私有语料（CF-05 模型优化按租户取数）；第二列取 annotation_id
ALTER TABLE annotations ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN annotations.tenant_id IS '所属租户（经资料/标注任务归属，显式落列）；租户私有语料';
CREATE INDEX IF NOT EXISTS idx_annotations_tenant ON annotations (tenant_id, annotation_id);

-- 隔离口径：标注质量检查随标注任务归属；第二列取 annotation_task_id（按任务查询热路径）
ALTER TABLE annotation_quality_checks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN annotation_quality_checks.tenant_id IS '所属租户（随标注任务归属，显式落列）';
CREATE INDEX IF NOT EXISTS idx_annotation_quality_checks_tenant ON annotation_quality_checks (tenant_id, annotation_task_id);

-- ------------------------- 2.4 P1 治理（4 表） -------------------------

-- 隔离口径：合规检查记录随报告/任务归属；第二列取 check_id
ALTER TABLE compliance_checks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN compliance_checks.tenant_id IS '所属租户（经报告/任务归属，显式落列）；租户私有';
CREATE INDEX IF NOT EXISTS idx_compliance_checks_tenant ON compliance_checks (tenant_id, check_id);

-- 隔离口径：审核反馈为租户私有（CF-05 优化数据源按租户圈定）；第二列取 result_id（按结果查询热路径）
ALTER TABLE audit_feedbacks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN audit_feedbacks.tenant_id IS '所属租户（经 AI 结果归属，显式落列）；反馈语料不跨租户流动';
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_tenant ON audit_feedbacks (tenant_id, result_id);

-- 隔离口径：模型优化任务为租户私有治理数据；第二列取 optimization_id
ALTER TABLE model_optimization_tasks ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN model_optimization_tasks.tenant_id IS '所属租户（租户管理员发起，租户私有）';
CREATE INDEX IF NOT EXISTS idx_model_optimization_tasks_tenant ON model_optimization_tasks (tenant_id, optimization_id);

-- 隔离口径：模型/数据集/提示词版本登记随优化任务归属；第二列取 model_version_id
ALTER TABLE model_versions ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN model_versions.tenant_id IS '所属租户（随优化任务归属，显式落列）';
CREATE INDEX IF NOT EXISTS idx_model_versions_tenant ON model_versions (tenant_id, model_version_id);

-- ------------------------- 2.5 资质（3 表） -------------------------

-- 隔离口径：机构资质为租户私有（SP-01；报告签发资质核验仅本租户范围）；第二列取 credential_id
ALTER TABLE org_credentials ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN org_credentials.tenant_id IS '所属租户（租户私有；即本租户服务机构自身的资质）';
CREATE INDEX IF NOT EXISTS idx_org_credentials_tenant ON org_credentials (tenant_id, credential_id);

-- 隔离口径：人员资质随机构资质归属；第二列取 person_id
ALTER TABLE personnel_credentials ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN personnel_credentials.tenant_id IS '所属租户（随机构资质归属，显式落列）';
CREATE INDEX IF NOT EXISTS idx_personnel_credentials_tenant ON personnel_credentials (tenant_id, person_id);

-- 隔离口径：服务记录为租户私有法规留痕（SP-03；归档逾期扫描按租户圈定）；第二列取 record_id
ALTER TABLE service_records ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN service_records.tenant_id IS '所属租户（租户私有；任务/机构资质删除置空后留痕仍归属原租户）';
CREATE INDEX IF NOT EXISTS idx_service_records_tenant ON service_records (tenant_id, record_id);

-- ------------------------- 2.6 语义坐标系（4 表） -------------------------

-- 隔离口径（MT-04/06 混合归属）：seeds 内置 confirmed 术语（呼尘/TWA/PM2.5 等 35+ 条）
-- tenant_id NULL = 平台内置共享（全租户运行时可消费）；租户自建条目落租户 ID 仅本租户生效；
-- 第二列取 term_id
ALTER TABLE semantic_terms ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN semantic_terms.tenant_id IS '归属租户：NULL = 平台内置种子术语（共享只读）；非空 = 租户自建条目（仅本租户运行时消费，MT-06）';
CREATE INDEX IF NOT EXISTS idx_semantic_terms_tenant ON semantic_terms (tenant_id, term_id);

-- 隔离口径：表单场景用途为租户私有派生配置（可作用于平台内置模板，但配置本身按租户生效）；
-- 热路径为填报时按模板加载，第二列取 template_id
ALTER TABLE semantic_form_profiles ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN semantic_form_profiles.tenant_id IS '所属租户（租户私有派生配置；对平台内置模板的语义配置仅本租户生效）';
CREATE INDEX IF NOT EXISTS idx_semantic_form_profiles_tenant ON semantic_form_profiles (tenant_id, template_id);

-- 隔离口径：字段填写规则（match_terms 直接填写白名单）为租户私有；热路径为按模板加载，第二列取 template_id
ALTER TABLE semantic_field_rules ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN semantic_field_rules.tenant_id IS '所属租户（租户私有；match_terms 白名单仅并入本租户填报链路）';
CREATE INDEX IF NOT EXISTS idx_semantic_field_rules_tenant ON semantic_field_rules (tenant_id, template_id);

-- 隔离口径：自定义表单关联为租户私有（MT-06：Neo4j 自定义关系仅本租户生效，与内置常量合并视图）；
-- 热路径为运行时按源表单查询，第二列取 source_form_no
ALTER TABLE semantic_form_relations ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN semantic_form_relations.tenant_id IS '所属租户（租户私有；confirmed 关系仅本租户 MERGE 进 Neo4j 并参与跨表复用）';
CREATE INDEX IF NOT EXISTS idx_semantic_form_relations_tenant ON semantic_form_relations (tenant_id, source_form_no);

-- ------------------------- 2.7 上下文记忆（2 表） -------------------------

-- 隔离口径：交互摘要为租户私有（MT-06：A 租户记忆对 B 租户 Agent 会话零注入）；第二列取 user_id（observe 加载热路径）
ALTER TABLE memory_interactions ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN memory_interactions.tenant_id IS '所属租户（按用户归属，显式落列）；记忆跨租户零串扰（MT-06 验收项）';
CREATE INDEX IF NOT EXISTS idx_memory_interactions_tenant ON memory_interactions (tenant_id, user_id);

-- 隔离口径：任务状态随用户归属租户私有；第二列取 user_id（observe 恢复上下文热路径）
ALTER TABLE memory_task_states ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN memory_task_states.tenant_id IS '所属租户（按用户归属，显式落列）';
CREATE INDEX IF NOT EXISTS idx_memory_task_states_tenant ON memory_task_states (tenant_id, user_id);

-- ------------------------- 2.8 日志（3 表，trace_id 贯穿口径不变） -------------------------

-- 隔离口径：审核/操作日志按目标租户落列（超级管理员跨租户操作记录目标租户；平台自身操作为 NULL）；
-- 越权拦截事件（tenant_access_denied）记录被拒租户（MT-07）；热路径为 trace 联查，第二列取 trace_id
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN audit_logs.tenant_id IS '所属租户（业务操作按操作者租户；跨租户管理操作按目标租户；平台自身操作 NULL）；越权拦截留痕 MT-07';
CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs (tenant_id, trace_id);

-- 隔离口径：LLM 调用日志随发起会话租户落列（计费/审计按租户圈定；系统级调用如 seed 为 NULL）；
-- 热路径为 trace 联查，第二列取 trace_id
ALTER TABLE llm_api_logs ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN llm_api_logs.tenant_id IS '所属租户（随发起会话/任务归属，显式落列）；日志查询 API 限本租户';
CREATE INDEX IF NOT EXISTS idx_llm_api_logs_tenant ON llm_api_logs (tenant_id, trace_id);

-- 隔离口径：思考记录随会话归属租户私有；热路径为 C6 按会话拉取，第二列取 session_id
ALTER TABLE thinking_records ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(32);
COMMENT ON COLUMN thinking_records.tenant_id IS '所属租户（随会话归属，显式落列）；C6 思考链查询限本租户';
CREATE INDEX IF NOT EXISTS idx_thinking_records_tenant ON thinking_records (tenant_id, session_id);


-- =============================================================================
-- 第三部分：语义坐标系唯一约束演进（多租户必需的约束收窄）
-- -----------------------------------------------------------------------------
-- 背景：4 张语义表的既有 UNIQUE 约束为「全局唯一」，多租户下两个租户对同一
-- 模板/表单/术语各自维护条目将互相冲突。演进为部分唯一索引：
--   * 平台内置行（tenant_id IS NULL）之间保持全局唯一；
--   * 租户行（tenant_id 非空）在 (tenant_id, 业务键) 内唯一；
-- 两组合并语义 = 原 UNIQUE 的租户内化，平台种子行仍防重。
-- 注意：ORM 模型需在后续代码任务同步（UniqueConstraint → Index(unique=True,
-- postgresql_where=...)），sqlite 集成测试由 ORM 建表口径随之对齐。
-- =============================================================================

ALTER TABLE semantic_terms DROP CONSTRAINT IF EXISTS uq_semantic_terms_domain_term;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_terms_domain_term_platform
    ON semantic_terms (domain, term) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_terms_domain_term_tenant
    ON semantic_terms (tenant_id, domain, term) WHERE tenant_id IS NOT NULL;

ALTER TABLE semantic_form_profiles DROP CONSTRAINT IF EXISTS uq_semantic_form_profiles_template;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_form_profiles_platform
    ON semantic_form_profiles (template_id) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_form_profiles_tenant
    ON semantic_form_profiles (tenant_id, template_id) WHERE tenant_id IS NOT NULL;

ALTER TABLE semantic_field_rules DROP CONSTRAINT IF EXISTS uq_semantic_field_rules_template_field;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_field_rules_platform
    ON semantic_field_rules (template_id, field_key) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_field_rules_tenant
    ON semantic_field_rules (tenant_id, template_id, field_key) WHERE tenant_id IS NOT NULL;

ALTER TABLE semantic_form_relations DROP CONSTRAINT IF EXISTS uq_semantic_form_relations_triple;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_form_relations_platform
    ON semantic_form_relations (source_form_no, target_form_no, rel_type) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_semantic_form_relations_tenant
    ON semantic_form_relations (tenant_id, source_form_no, target_form_no, rel_type)
    WHERE tenant_id IS NOT NULL;


-- =============================================================================
-- 第四部分：存量数据回填（33 表 → DEFAULT_TENANT_CODE = 'default'）
-- -----------------------------------------------------------------------------
-- 口径（SRS §2.2.1 第 5 条 / ADR-9）：存量库均为单租户私有化退化形态，全部存量
-- 数据归属唯一默认租户 default；因此**全量**回填（含种子内置行——单租户形态下
-- 内置模板/提示词亦归属该租户，语义自洽）。后续演进为多租户 SaaS 时，由
-- seeds.runner 幂等 upsert 将平台内置行（templates/prompts/semantic_terms 种子）
-- 归一化为 tenant_id NULL（平台内置共享），见文末「后续任务」注释。
-- 幂等性：WHERE tenant_id IS NULL 条件保证重复执行第二次更新 0 行。
-- =============================================================================

UPDATE detection_tasks            SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE templates                  SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE conversations              SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE raw_materials              SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE split_results              SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE ai_results                 SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE reports                    SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE report_charts              SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE custom_rules               SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE template_versions          SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE user_preferences           SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE prompts                    SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE prompt_versions            SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE prompt_loads               SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE annotation_tasks           SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE annotations                SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE annotation_quality_checks  SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE compliance_checks          SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE audit_feedbacks            SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE model_optimization_tasks   SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE model_versions             SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE org_credentials            SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE personnel_credentials      SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE service_records            SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE semantic_terms             SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE semantic_form_profiles     SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE semantic_field_rules       SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE semantic_form_relations    SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE memory_interactions        SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE memory_task_states         SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE audit_logs                 SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE llm_api_logs               SET tenant_id = 'default' WHERE tenant_id IS NULL;
UPDATE thinking_records           SET tenant_id = 'default' WHERE tenant_id IS NULL;


-- =============================================================================
-- 第五部分：默认租户种子 + 平台超管账号说明
-- =============================================================================

-- 默认租户（单租户私有化退化形态的唯一租户；多租户形态下为兜底租户）
INSERT INTO tenants (tenant_id, tenant_name, tenant_code, status)
VALUES ('default', '默认租户（单租户私有化退化形态归属）', 'default', 'active')
ON CONFLICT DO NOTHING;

-- 平台超级管理员账号占位说明（**不设默认密码，禁止 seed 明文口令**）：
--   * 首个超级管理员由部署侧创建，建议配置项（仅环境变量注入，不入库不入日志）：
--       PLATFORM_ADMIN_USERNAME   平台超管登录名（默认 platform_admin）
--       PLATFORM_ADMIN_PASSWORD   初始口令（必填；建议 Docker secrets 形态
--                                 PLATFORM_ADMIN_PASSWORD_FILE），仅创建时消费一次
--   * 创建途径（后续代码任务二选一）：
--       a. CLI：python -m scripts.create_platform_admin（读上述环境变量，调
--          security.hash_password 后 INSERT users(is_platform=TRUE, tenant_id=NULL,
--          role='platform_admin')，幂等：已存在则跳过）；
--       b. 首启 seed：检测 users 表无 platform 行且环境变量齐备时创建（开发便利，
--          生产推荐 a）。
--   * 质量红线：LLM 密钥/口令只存环境变量；audit 留痕账号创建操作（MT-07）。


COMMIT;

-- =============================================================================
-- 回滚说明（概要）
-- -----------------------------------------------------------------------------
-- 本迁移的精确回滚手段是**还原迁移前备份**（pg_dump -Fc），原因：
--   1. 第四部分回填不可自动逆转——tenant_id='default' 的行无法区分「原生存量」
--      与「回填行」，反向 UPDATE 无判定条件；
--   2. 第三部分约束收窄后，若多租户运行期间已产生跨租户同名词/同名条目，
--      还原全局 UNIQUE 将因冲突失败。
-- 确需在线手工回滚（未产生多租户新数据、可接受回填数据失去归属）时的步骤概要：
--   1. 停应用（避免运行中会话继续写 tenant_id）；
--   2. 先子后父删除新表：
--        DROP TABLE IF EXISTS users;
--        DROP TABLE IF EXISTS tenant_menu_packages;
--        DROP TABLE IF EXISTS tenants;
--   3. 逐表删除列（33 张，DROP COLUMN 自动级联删除对应索引）：
--        ALTER TABLE <table> DROP COLUMN IF EXISTS tenant_id;
--   4. 语义表唯一约束还原（先删部分唯一索引，再重建全局 UNIQUE）：
--        DROP INDEX IF EXISTS uq_semantic_terms_domain_term_platform,
--                             uq_semantic_terms_domain_term_tenant, ...（共 8 个）;
--        ALTER TABLE semantic_terms
--            ADD CONSTRAINT uq_semantic_terms_domain_term UNIQUE (domain, term);
--        （semantic_form_profiles / semantic_field_rules / semantic_form_relations 同理）
--   5. 重启应用前确认 ORM 元数据不含 tenant_id（即回滚伴随代码回退，二者必须同批）。
-- =============================================================================

-- =============================================================================
-- 后续任务备忘（不属本迁移，代码任务承接）
-- -----------------------------------------------------------------------------
--   1. schema.sql 并轨 v1.2：将本文件三新表 + 33 表 tenant_id 列 + 部分唯一索引
--      并入 schema.sql（全新库权威基线），ORM models 同步（tenant_id 列 nullable、
--      语义表改 Index(unique=True, postgresql_where=...)）；
--   2. seeds 归一化：seeds.runner 对 templates/prompts/prompt_versions/semantic_terms
--      内置行 upsert 时写 tenant_id=NULL（多租户 SaaS 形态），单租户形态维持
--      default 归属；存量库升级 SaaS 前执行一次内置行归 NULL 修复；
--   3. 租户上下文链路：app/core/tenant.py（contextvar 中间件 + BaseRepository 强制
--      过滤 + require_menu）+ security.py Principal（见设计说明改动点清单）；
--      AUTH_ENABLED=false（开发/测试态）租户链路整体直通旁路，保证既有用例零感知；
--   4. conftest：TRUNCATE 表清单纳入 tenants / tenant_menu_packages / users；
--   5. 新增 tests/test_multi_tenant.py（详细设计 §2.15 隔离矩阵）；
--   6. 可选纵深加固（不在本期）：业务表 tenant_id → tenants(tenant_id) 真实 FK、
--      PostgreSQL RLS 行级安全策略（ADR-9 备注）。
--
-- 语法人工复核记录（本环境无 psql，逐条核对 PG 15 语法）：
--   * ADD COLUMN IF NOT EXISTS：PG 9.6+ 支持 ✓
--   * CREATE [UNIQUE] INDEX IF NOT EXISTS ... WHERE（部分索引）：PG 9.5+ 支持 ✓
--   * ALTER TABLE ... DROP CONSTRAINT IF EXISTS：PG 9.0+ 支持 ✓
--   * INSERT ... ON CONFLICT DO NOTHING（不带冲突目标，覆盖 PK/UNIQUE 任意冲突）：PG 9.5+ 支持 ✓
--   * UPDATE ... WHERE tenant_id IS NULL：幂等（二次执行 0 行）✓
--   * 部分唯一索引谓词与 CHECK 约束（ck_users_platform_tenant）一致：平台行
--     tenant_id 恒 NULL 由 CHECK 强制，谓词覆盖无遗漏 ✓
-- =============================================================================
