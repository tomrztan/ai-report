-- =============================================================================
-- 职业卫生智能管理系统 —— 数据库建表脚本（PostgreSQL 15+ 方言）
-- -----------------------------------------------------------------------------
-- 版本      : v1.1 （P1/Plan 阶段增量基线：v1.0 P0 19 表 + v1.1 P1 新增 12 表）
-- 编写角色  : system-architect
-- 设计基线  : 《职业卫生智能填报生成需求和架构设计说明书.md》v6.0 第 11 章「数据架构」
--             及 .claude/agents/system-architect.md 中的 17 张核心表清单
-- 执行方式  : psql -h <host> -U <user> -d <database> -f backend/sql/schema.sql
-- 幂等性    : 全部使用 CREATE TABLE / INDEX IF NOT EXISTS，可重复执行
--
-- 表清单（17 张核心表 + 2 张 P0 契约补充表 + 12 张 P1 增量表）
--   核心  : detection_tasks / templates / conversations / raw_materials /
--           split_results / annotation_tasks / annotations / ai_results /
--           custom_rules / user_preferences / prompts / prompt_versions /
--           prompt_loads / thinking_records / agent_teams / audit_logs / llm_api_logs
--   补充  : reports（P0 报告生成 RO-01 持久化）、standards（P0 标准导入/检索 DR-01~04 持久化）
--           —— 详见文件末尾「第三部分」说明
--   P1    : standard_limits（DR-05/AI-05 多标准限值参考）、template_versions（RT-03/04 模板版本）、
--           report_charts（RO-03 图表）、archive_checklist_items（GC-03 归档清单配置）、
--           compliance_checks（GC-01/02/03 检查记录）、annotation_quality_checks（AN-04 质量控制）、
--           audit_feedbacks（CF-04 审核反馈）、model_optimization_tasks / model_versions（CF-05 模型优化）、
--           org_credentials / personnel_credentials / service_records（SP-01~03 机构资质）
--           —— 详见「第四部分」，存量库的枚举约束变更见 backend/sql/migrations_p1.sql
--
-- 命名与类型约定
--   * 主键        : id BIGINT GENERATED ALWAYS AS IDENTITY（代理主键，仅用于库内关联）
--   * 业务唯一键  : *_id VARCHAR(36)（UUID，API 路径参数与对外标识），均加 UNIQUE
--   * 外键        : 统一引用父表的「业务唯一键」而非代理主键，
--                   保证 API 层标识（如 task_id）与库内关联使用同一套值
--   * 时间戳      : TIMESTAMPTZ，created_at/updated_at 默认 CURRENT_TIMESTAMP，
--                   updated_at 的刷新由 ORM（onupdate）负责，不建触发器以保持 sqlite 兼容
--   * JSON        : PostgreSQL 使用 JSONB；sqlite 兼容由 ORM 的 JSON 类型统一处理
--   * 枚举        : 不使用 PostgreSQL 原生 ENUM（不利于 Alembic 迁移与 sqlite 集成测试），
--                   统一使用 VARCHAR + CHECK 约束，枚举字典见下方
--
-- 枚举字典（与 v6.0 强制约束一致）
--   detection_type            : commission(委托检测)/periodic(定期检测)/evaluation(现状评价)/other(其他)
--   task_status 单据状态机    : pending → filled → reviewed → approved/rejected → archived
--   processing_status 状态机  : uploaded → parsing → parsed / failed
--   content_type              : text/table/image/audio/video/key_value/section
--   task_type(标注)           : ner(实体识别)/relation(关系抽取)/classification(分类)/
--                               bbox(边界框)/transcription(转录)/other
--   generation_type           : form(表单)/report(报告)/detection_scheme(检测方案)/
--                               item_recommend(检测项目推荐)/sampling_method(采样方法匹配)/
--                               result_evaluation(结果评价)/data_analysis(异常分析)/
--                               standard_compare(多标准对比评价，P1 AI-05)/other
--   review_strategy           : auto_approve(≥0.95)/sampling_review(0.85~0.94)/manual_review(<0.85)
--   review_status             : pending → auto_approved/approved/rejected
--   thinking step_phase       : intent_recognition → template_matching → knowledge_retrieval →
--                               field_mapping → data_filling → validation → generation（+other）
--   conversation status       : active/closed/archived
--   severity                  : error/warning/info
--   operation(审核日志)       : submit_review/approve/reject/return/recheck/retry/archive/auto_approve
--   trigger_type              : auto/manual/sampling/scheduled/api
--   result(日志结果)          : success/failed/pending
--   ---- P1 新增 ----
--   chart_type(RO-03)         : bar(柱状图)/line(趋势图)/pie(饼图)/box(箱线图)/scatter(散点图)/other
--   check_type(合规检查)      : content(GC-01)/signature(GC-02)/archive(GC-03)
--   quality check_type(AN-04) : spec_check(规范检查)/consistency_check(一致性验证)/quality_score(质量评分)
--   feedback_type(CF-04)      : field_error/missing_content/format_error/logic_error/data_error/
--                               knowledge_error/suggestion/other；feedback.status: open→applied/dismissed
--   optimization_type(CF-05)  : feedback_analysis/dataset_export/prompt_tuning/retrain/evaluation/other
--   version_type(CF-05)       : prompt/dataset/model
--   limit_type(DR-05)         : TWA(8h 时间加权)/STEL(15min 短时接触)/C(最高浓度)/MAC(最高容许浓度)/OTHER
--                               （与 standard_system 组合解读，如 ACGIH+TWA = TLV-TWA、OSHA+TWA = PEL-TWA）
--   hazard_category(DR-05)    : dust(粉尘)/chemical(化学毒物)/physical(物理因素)/biological(生物因素)/other
--   verify_status(SP-01/02)   : pending → verified/failed/expired
--   cert_status(SP-02)        : valid → expiring/expired/invalid
--   archive_status(SP-03)     : pending_archiving(待归档) → archived(已归档)/overdue(已超期)
-- =============================================================================

BEGIN;


-- =============================================================================
-- 第一部分：核心业务表（1/17 ~ 8/17）
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1/17 detection_tasks 检测任务主表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS detection_tasks (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id        VARCHAR(36)  NOT NULL,
    task_no        VARCHAR(32)  NOT NULL,
    client_name    VARCHAR(256) NOT NULL,
    detection_type VARCHAR(32)  NOT NULL DEFAULT 'commission',
    industry_type  VARCHAR(64),
    process_desc   TEXT,
    task_status    VARCHAR(16)  NOT NULL DEFAULT 'pending',
    creator_id     VARCHAR(64),
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_detection_tasks_task_id UNIQUE (task_id),
    CONSTRAINT uq_detection_tasks_task_no UNIQUE (task_no),
    CONSTRAINT ck_detection_tasks_detection_type CHECK (
        detection_type IN ('commission', 'periodic', 'evaluation', 'other')),
    CONSTRAINT ck_detection_tasks_task_status CHECK (
        task_status IN ('pending', 'filled', 'reviewed', 'approved', 'rejected', 'archived'))
);

CREATE INDEX IF NOT EXISTS idx_detection_tasks_client_name ON detection_tasks (client_name);
CREATE INDEX IF NOT EXISTS idx_detection_tasks_task_status ON detection_tasks (task_status);
CREATE INDEX IF NOT EXISTS idx_detection_tasks_created_at  ON detection_tasks (created_at DESC);

COMMENT ON TABLE detection_tasks IS '职业卫生检测任务主表，对应 GBZ 331—2024 检测流程；task_status 遵循 pending → filled → reviewed → approved/rejected → archived 状态机';
COMMENT ON COLUMN detection_tasks.id             IS '代理主键（自增），仅用于库内关联';
COMMENT ON COLUMN detection_tasks.task_id        IS '检测任务对外唯一标识（UUID），API 路径参数 {task_id}，子表外键引用目标';
COMMENT ON COLUMN detection_tasks.task_no        IS '检测任务业务编号（如 RW202608300001），用于单据展示与打印';
COMMENT ON COLUMN detection_tasks.client_name    IS '用人单位（委托方）名称';
COMMENT ON COLUMN detection_tasks.detection_type IS '检测类型：commission 委托检测 / periodic 定期检测 / evaluation 现状评价 / other 其他';
COMMENT ON COLUMN detection_tasks.industry_type  IS '行业类型（国民经济行业分类，用于 AI-02 检测项目推荐）';
COMMENT ON COLUMN detection_tasks.process_desc   IS '生产工艺描述（Agent 填报输入，用于危害因素识别）';
COMMENT ON COLUMN detection_tasks.task_status    IS '任务状态：pending 待填报 → filled 已填报 → reviewed 已审核 → approved 通过 / rejected 驳回 → archived 已归档';
COMMENT ON COLUMN detection_tasks.creator_id     IS '创建人用户标识';
COMMENT ON COLUMN detection_tasks.created_at     IS '创建时间';
COMMENT ON COLUMN detection_tasks.updated_at     IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 2/17 templates 表单/报告模板表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS templates (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    template_id   VARCHAR(36)  NOT NULL,
    name          VARCHAR(256) NOT NULL,
    standard_type VARCHAR(32)  NOT NULL,
    category      VARCHAR(64),
    schema_json   JSONB        NOT NULL,
    description   TEXT,
    version       INTEGER      NOT NULL DEFAULT 1,
    file_path     VARCHAR(512),
    is_public     BOOLEAN      NOT NULL DEFAULT TRUE,
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
    created_by    VARCHAR(64),
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_templates_template_id UNIQUE (template_id),
    CONSTRAINT ck_templates_standard_type CHECK (
        standard_type IN ('gbz331', 'national_special', 'custom'))
);

CREATE INDEX IF NOT EXISTS idx_templates_standard_type ON templates (standard_type);
CREATE INDEX IF NOT EXISTS idx_templates_is_public     ON templates (is_public);
CREATE INDEX IF NOT EXISTS idx_templates_name          ON templates (name);

COMMENT ON TABLE templates IS 'GBZ 331 / 国家专项 / 自定义模板定义；schema_json 为模板精准填报的唯一契约，AI 填充结果必须与之一致（字段名称/顺序/类型、表格列头、章节结构 100% 匹配）';
COMMENT ON COLUMN templates.id            IS '代理主键（自增）';
COMMENT ON COLUMN templates.template_id   IS '模板对外唯一标识（UUID），API 路径参数 {template_id}，子表外键引用目标';
COMMENT ON COLUMN templates.name          IS '模板名称（如 现场采样计划表-GBZ331附录B）';
COMMENT ON COLUMN templates.standard_type IS '标准体系：gbz331（GBZ 331—2024）/ national_special（国家专项）/ custom（自定义）';
COMMENT ON COLUMN templates.category      IS '模板类别：sampling_plan 现场采样计划表 / sample_handover 样品交接单 / sampling_record 采样原始记录 / lab_record 实验室原始记录 / report 检测报告 / other';
COMMENT ON COLUMN templates.schema_json   IS '模板 Schema（JSONB）：含字段定义（名称、类型、顺序、必填、约束、占位符）、表格列头与行规则、章节结构与编号；空字段必须保留占位，不可删除/合并/跳过；表格行数按实际数据动态生成';
COMMENT ON COLUMN templates.description   IS '模板说明';
COMMENT ON COLUMN templates.version       IS '模板内容版本号（递增整数）；RT-04 模板版本历史与回滚在 P1 扩展 template_versions 表实现';
COMMENT ON COLUMN templates.file_path     IS '自定义模板原始文件路径（.docx，RT-02 自定义模板上传，P0）';
COMMENT ON COLUMN templates.is_public     IS '是否公共模板（TRUE 机构内共享 / FALSE 仅创建人可见）';
COMMENT ON COLUMN templates.is_active     IS '软删除标记；已被报告或 AI 结果引用的模板不允许物理删除';
COMMENT ON COLUMN templates.created_by    IS '创建人用户标识';
COMMENT ON COLUMN templates.created_at    IS '创建时间';
COMMENT ON COLUMN templates.updated_at    IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 3/17 conversations Agent 对话会话表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conversations (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id       VARCHAR(36)  NOT NULL,
    user_id          VARCHAR(64)  NOT NULL,
    title            VARCHAR(128),
    template_id      VARCHAR(36),
    task_id          VARCHAR(36),
    messages         JSONB        NOT NULL DEFAULT '[]'::jsonb,
    context          JSONB        NOT NULL DEFAULT '{}'::jsonb,
    thinking_enabled BOOLEAN      NOT NULL DEFAULT FALSE,
    status           VARCHAR(16)  NOT NULL DEFAULT 'active',
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_conversations_session_id UNIQUE (session_id),
    CONSTRAINT ck_conversations_status CHECK (status IN ('active', 'closed', 'archived'))
);

CREATE INDEX IF NOT EXISTS idx_conversations_user_id     ON conversations (user_id);
CREATE INDEX IF NOT EXISTS idx_conversations_template_id ON conversations (template_id);
CREATE INDEX IF NOT EXISTS idx_conversations_task_id     ON conversations (task_id);
CREATE INDEX IF NOT EXISTS idx_conversations_status      ON conversations (status);
CREATE INDEX IF NOT EXISTS idx_conversations_created_at  ON conversations (created_at DESC);

COMMENT ON TABLE conversations IS 'Agent 对话会话，存储完整对话历史与上下文；支撑对话式表单填报与报告生成（含批量填报，单次 ≤20 模板）';
COMMENT ON COLUMN conversations.id               IS '代理主键（自增）';
COMMENT ON COLUMN conversations.session_id       IS '会话唯一标识（UUID），API 路径参数 {session_id}，thinking_records / prompt_loads / ai_results 关联目标';
COMMENT ON COLUMN conversations.user_id          IS '会话所属用户标识';
COMMENT ON COLUMN conversations.title            IS '会话标题（会话列表展示，默认取首条用户消息截断）';
COMMENT ON COLUMN conversations.template_id      IS '当前会话绑定的模板（批量填报时为首个模板；完整清单存于 context.template_ids）';
COMMENT ON COLUMN conversations.task_id          IS '当前会话关联的检测任务';
COMMENT ON COLUMN conversations.messages         IS '对话消息数组（JSONB）：[{role, content, files[], result_id?, thinking?}]，遵循 Open WebUI 气泡结构';
COMMENT ON COLUMN conversations.context          IS '会话上下文（JSONB）：已加载提示词版本、多模板填报清单、已提取字段、LangGraph 检查点引用等';
COMMENT ON COLUMN conversations.thinking_enabled IS '思考过程开关（THINKING_MODE_DEFAULT 为默认值）：TRUE 返回并持久化推理链，FALSE 仅返回结果';
COMMENT ON COLUMN conversations.status           IS '会话状态：active 进行中 / closed 已结束 / archived 已归档';
COMMENT ON COLUMN conversations.created_at       IS '创建时间';
COMMENT ON COLUMN conversations.updated_at       IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 4/17 raw_materials 原始资料表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw_materials (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    material_id       VARCHAR(36)  NOT NULL,
    task_id           VARCHAR(36),
    session_id        VARCHAR(36),
    filename          VARCHAR(512) NOT NULL,
    file_type         VARCHAR(32)  NOT NULL,
    file_size         BIGINT       NOT NULL,
    file_path         VARCHAR(1024) NOT NULL,
    processing_status VARCHAR(16)  NOT NULL DEFAULT 'uploaded',
    parsed_content    TEXT,
    error_message     VARCHAR(1024),
    uploaded_by       VARCHAR(64),
    uploaded_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_raw_materials_material_id UNIQUE (material_id),
    CONSTRAINT ck_raw_materials_file_type CHECK (
        file_type IN ('pdf', 'word', 'excel', 'image', 'audio', 'video', 'other')),
    CONSTRAINT ck_raw_materials_processing_status CHECK (
        processing_status IN ('uploaded', 'parsing', 'parsed', 'failed')),
    CONSTRAINT ck_raw_materials_file_size CHECK (file_size >= 0)
);

CREATE INDEX IF NOT EXISTS idx_raw_materials_task_id          ON raw_materials (task_id);
CREATE INDEX IF NOT EXISTS idx_raw_materials_session_id       ON raw_materials (session_id);
CREATE INDEX IF NOT EXISTS idx_raw_materials_processing_status ON raw_materials (processing_status);
CREATE INDEX IF NOT EXISTS idx_raw_materials_uploaded_at      ON raw_materials (uploaded_at DESC);

COMMENT ON TABLE raw_materials IS '用户上传的原始资料，支持 PDF/Word/Excel/图片/音频/视频；单次上传 ≤10 个文件（MAX_UPLOAD_FILES_PER_BATCH）；processing_status 遵循 uploaded → parsing → parsed/failed 状态机';
COMMENT ON COLUMN raw_materials.id                IS '代理主键（自增）';
COMMENT ON COLUMN raw_materials.material_id       IS '资料对外唯一标识（UUID），API 路径参数 {material_id}，split_results / annotations 外键引用目标';
COMMENT ON COLUMN raw_materials.task_id           IS '所属检测任务（任务级上传）；任务删除时级联删除资料与拆分结果';
COMMENT ON COLUMN raw_materials.session_id        IS '上传会话（会话级上传，Agent 对话中直接上传的文件）；会话删除时置空，资料保留';
COMMENT ON COLUMN raw_materials.filename          IS '原始文件名（含扩展名）';
COMMENT ON COLUMN raw_materials.file_type         IS '文件类型：pdf / word / excel / image / audio / video / other';
COMMENT ON COLUMN raw_materials.file_size         IS '文件大小（字节）';
COMMENT ON COLUMN raw_materials.file_path         IS '文件存储路径（本地卷或对象存储 key，不含敏感密钥）';
COMMENT ON COLUMN raw_materials.processing_status IS '解析状态机：uploaded 已上传 → parsing 解析中 → parsed 解析完成 / failed 解析失败';
COMMENT ON COLUMN raw_materials.parsed_content    IS '解析后的全文内容（DP-01 多格式解析 + DP-03 内容提取结果，纯文本）';
COMMENT ON COLUMN raw_materials.error_message     IS '解析失败原因（processing_status = failed 时记录，便于人工处理入口）';
COMMENT ON COLUMN raw_materials.uploaded_by       IS '上传人用户标识';
COMMENT ON COLUMN raw_materials.uploaded_at       IS '上传时间';
COMMENT ON COLUMN raw_materials.created_at        IS '创建时间';


-- ---------------------------------------------------------------------------
-- 5/17 split_results 资料智能拆分结果表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS split_results (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    split_id     VARCHAR(36) NOT NULL,
    material_id  VARCHAR(36) NOT NULL,
    content_type VARCHAR(16) NOT NULL,
    content_text TEXT,
    metadata     JSONB       NOT NULL DEFAULT '{}'::jsonb,
    page_no      INTEGER,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_split_results_split_id UNIQUE (split_id),
    CONSTRAINT ck_split_results_content_type CHECK (
        content_type IN ('text', 'table', 'image', 'audio', 'video', 'key_value', 'section'))
);

CREATE INDEX IF NOT EXISTS idx_split_results_material_id  ON split_results (material_id);
CREATE INDEX IF NOT EXISTS idx_split_results_content_type ON split_results (content_type);

COMMENT ON TABLE split_results IS '资料智能拆分后的结构化内容片段（DP-02 智能拆分 / DP-04 格式转换产出），是 Agent 字段映射（field_mapping）的数据来源';
COMMENT ON COLUMN split_results.id           IS '代理主键（自增）';
COMMENT ON COLUMN split_results.split_id     IS '拆分片段唯一标识（UUID）';
COMMENT ON COLUMN split_results.material_id  IS '所属资料；资料删除时级联删除拆分片段';
COMMENT ON COLUMN split_results.content_type IS '片段内容类型：text 文本 / table 表格 / image 图片 / audio 音频 / video 视频 / key_value 键值对 / section 章节';
COMMENT ON COLUMN split_results.content_text IS '片段文本内容（表格类为行列结构化文本）';
COMMENT ON COLUMN split_results.metadata     IS '片段元数据（JSONB）：页码、坐标、章节路径、表格行列数、置信度、原始格式等';
COMMENT ON COLUMN split_results.page_no      IS '片段所在页码（图片/文本类）；整段内容可为空';
COMMENT ON COLUMN split_results.created_at   IS '创建时间';


-- ---------------------------------------------------------------------------
-- 6/17 annotation_tasks 标注任务表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS annotation_tasks (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    annotation_task_id     VARCHAR(36) NOT NULL,
    material_id            VARCHAR(36) NOT NULL,
    task_id                VARCHAR(36),
    task_type              VARCHAR(32) NOT NULL,
    assigned_to            VARCHAR(64),
    status                 VARCHAR(16) NOT NULL DEFAULT 'pending',
    label_studio_project_id VARCHAR(64),
    label_studio_task_id   VARCHAR(64),
    due_date               DATE,
    completed_at           TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_annotation_tasks_annotation_task_id UNIQUE (annotation_task_id),
    CONSTRAINT ck_annotation_tasks_task_type CHECK (
        task_type IN ('ner', 'relation', 'classification', 'bbox', 'transcription', 'other')),
    CONSTRAINT ck_annotation_tasks_status CHECK (
        status IN ('pending', 'assigned', 'in_progress', 'completed', 'reviewed', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_annotation_tasks_material_id ON annotation_tasks (material_id);
CREATE INDEX IF NOT EXISTS idx_annotation_tasks_assigned_to ON annotation_tasks (assigned_to);
CREATE INDEX IF NOT EXISTS idx_annotation_tasks_status      ON annotation_tasks (status);
CREATE INDEX IF NOT EXISTS idx_annotation_tasks_task_id     ON annotation_tasks (task_id);

COMMENT ON TABLE annotation_tasks IS '标注任务分配与跟踪（AN-02），对接 Label Studio 项目/任务（AN-01）；API 路径参数 {annotation_id} 即本表 annotation_task_id';
COMMENT ON COLUMN annotation_tasks.id                      IS '代理主键（自增）';
COMMENT ON COLUMN annotation_tasks.annotation_task_id      IS '标注任务唯一标识（UUID）；API /api/annotations/{annotation_id} 即指此字段';
COMMENT ON COLUMN annotation_tasks.material_id             IS '被标注的资料；资料删除时级联删除标注任务';
COMMENT ON COLUMN annotation_tasks.task_id                 IS '关联的检测任务（可选）；任务删除时置空，保留标注语料用于模型优化（CF-05）';
COMMENT ON COLUMN annotation_tasks.task_type               IS '标注类型：ner 实体识别 / relation 关系抽取 / classification 分类 / bbox 边界框 / transcription 转录 / other；对应 API 请求字段 annotation_type';
COMMENT ON COLUMN annotation_tasks.assigned_to             IS '分配给的标注员用户标识';
COMMENT ON COLUMN annotation_tasks.status                  IS '任务状态：pending 待分配 → assigned 已分配 → in_progress 标注中 → completed 已提交 → reviewed 已审核 / cancelled 已取消';
COMMENT ON COLUMN annotation_tasks.label_studio_project_id IS 'Label Studio 项目 ID（AN-01 集成同步）';
COMMENT ON COLUMN annotation_tasks.label_studio_task_id    IS 'Label Studio 任务 ID（AN-01 集成同步）';
COMMENT ON COLUMN annotation_tasks.due_date                IS '标注截止日期';
COMMENT ON COLUMN annotation_tasks.completed_at            IS '标注完成时间';
COMMENT ON COLUMN annotation_tasks.created_at              IS '创建时间';


-- ---------------------------------------------------------------------------
-- 7/17 annotations 标注数据表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS annotations (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    annotation_id          VARCHAR(36) NOT NULL,
    task_id                VARCHAR(36),
    material_id            VARCHAR(36),
    annotation_task_id     VARCHAR(36),
    annotation_type        VARCHAR(32) NOT NULL,
    annotation_data        JSONB       NOT NULL,
    confidence             DOUBLE PRECISION,
    label_studio_result_id VARCHAR(64),
    review_status          VARCHAR(16) NOT NULL DEFAULT 'pending',
    reviewed_by            VARCHAR(64),
    reviewed_at            TIMESTAMPTZ,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_annotations_annotation_id UNIQUE (annotation_id),
    CONSTRAINT ck_annotations_annotation_type CHECK (
        annotation_type IN ('ner', 'relation', 'classification', 'bbox', 'transcription', 'other')),
    CONSTRAINT ck_annotations_confidence CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    CONSTRAINT ck_annotations_review_status CHECK (
        review_status IN ('pending', 'approved', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_annotations_task_id             ON annotations (task_id);
CREATE INDEX IF NOT EXISTS idx_annotations_material_id         ON annotations (material_id);
CREATE INDEX IF NOT EXISTS idx_annotations_annotation_task_id  ON annotations (annotation_task_id);
CREATE INDEX IF NOT EXISTS idx_annotations_review_status       ON annotations (review_status);
CREATE INDEX IF NOT EXISTS idx_annotations_created_at          ON annotations (created_at DESC);

COMMENT ON TABLE annotations IS 'Label Studio 集成标注数据（AN-03 标注执行产出，AN-05 数据导出）；confidence 为标注质量评分（AN-04 质量控制）';
COMMENT ON COLUMN annotations.id                     IS '代理主键（自增）';
COMMENT ON COLUMN annotations.annotation_id          IS '标注数据唯一标识（UUID）';
COMMENT ON COLUMN annotations.task_id                IS '关联检测任务；任务删除时置空以保留语料';
COMMENT ON COLUMN annotations.material_id            IS '来源资料；资料删除时置空以保留语料';
COMMENT ON COLUMN annotations.annotation_task_id     IS '所属标注任务；标注任务删除时置空';
COMMENT ON COLUMN annotations.annotation_type        IS '标注类型：ner / relation / classification / bbox / transcription / other';
COMMENT ON COLUMN annotations.annotation_data        IS '标注结果（JSONB）：Label Studio result 结构，含实体起止、标签、关系三元组、边界框坐标等';
COMMENT ON COLUMN annotations.confidence             IS '标注置信度/质量评分（0~1，AN-04 质量评分与一致性验证）';
COMMENT ON COLUMN annotations.label_studio_result_id IS 'Label Studio 标注结果 ID（导出/同步对账用）';
COMMENT ON COLUMN annotations.review_status          IS '标注审核状态：pending 待审 / approved 通过 / rejected 驳回';
COMMENT ON COLUMN annotations.reviewed_by            IS '标注审核人';
COMMENT ON COLUMN annotations.reviewed_at            IS '标注审核时间';
COMMENT ON COLUMN annotations.created_at             IS '创建时间';


-- ---------------------------------------------------------------------------
-- 8/17 ai_results AI 生成结果表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ai_results (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    result_id          VARCHAR(36) NOT NULL,
    task_id            VARCHAR(36),
    session_id         VARCHAR(36),
    template_id        VARCHAR(36),
    generation_type    VARCHAR(32) NOT NULL,
    content            JSONB       NOT NULL,
    confidence_score   DOUBLE PRECISION NOT NULL DEFAULT 0,
    confidence_details JSONB       NOT NULL DEFAULT '{}'::jsonb,
    review_strategy    VARCHAR(16) NOT NULL,
    review_status      VARCHAR(16) NOT NULL DEFAULT 'pending',
    reviewer_id        VARCHAR(64),
    review_comment     TEXT,
    reviewed_at        TIMESTAMPTZ,
    trace_id           VARCHAR(64) NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ai_results_result_id UNIQUE (result_id),
    CONSTRAINT ck_ai_results_generation_type CHECK (
        generation_type IN ('form', 'report', 'detection_scheme', 'item_recommend',
                            'sampling_method', 'result_evaluation', 'data_analysis',
                            'standard_compare', 'other')),
    CONSTRAINT ck_ai_results_confidence_score CHECK (
        confidence_score >= 0 AND confidence_score <= 1),
    CONSTRAINT ck_ai_results_review_strategy CHECK (
        review_strategy IN ('auto_approve', 'sampling_review', 'manual_review')),
    CONSTRAINT ck_ai_results_review_status CHECK (
        review_status IN ('pending', 'auto_approved', 'approved', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_ai_results_task_id          ON ai_results (task_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_generation_type  ON ai_results (generation_type);
CREATE INDEX IF NOT EXISTS idx_ai_results_confidence_score ON ai_results (confidence_score);
CREATE INDEX IF NOT EXISTS idx_ai_results_review_status    ON ai_results (review_status);
CREATE INDEX IF NOT EXISTS idx_ai_results_trace_id         ON ai_results (trace_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_session_id       ON ai_results (session_id);
CREATE INDEX IF NOT EXISTS idx_ai_results_created_at       ON ai_results (created_at DESC);

COMMENT ON TABLE ai_results IS 'Agent 生成的表单/报告/方案结果及置信度评估；review_strategy 按阈值自动判定：≥0.95 auto_approve、0.85~0.94 sampling_review、<0.85 manual_review（LLM temperature=0.1~0.2）';
COMMENT ON COLUMN ai_results.id                 IS '代理主键（自增）';
COMMENT ON COLUMN ai_results.result_id          IS 'AI 结果唯一标识（UUID）；API /api/audits/{audit_id} 审核对象即本字段；表单预览/下载、报告生成均以 result_id 取数';
COMMENT ON COLUMN ai_results.task_id            IS '关联检测任务；任务删除时置空以保留审核与追溯链';
COMMENT ON COLUMN ai_results.session_id         IS '生成该结果的会话（可经 session_id 联查 conversations / thinking_records）';
COMMENT ON COLUMN ai_results.template_id        IS '填充所用模板（表单/报告类结果必填，用于校验结果与 schema_json 100% 一致）';
COMMENT ON COLUMN ai_results.generation_type    IS '生成类型：form 表单 / report 报告 / detection_scheme 检测方案 / item_recommend 项目推荐 / sampling_method 采样方法匹配 / result_evaluation 结果评价 / data_analysis 异常分析（AI-06）/ standard_compare 多标准对比评价（AI-05，P1 新增）/ other；存量库需执行 backend/sql/migrations_p1.sql 刷新 CHECK 约束';
COMMENT ON COLUMN ai_results.content            IS '生成内容（JSONB）：表单类为与模板 schema 同构的字段-值树（空字段保留占位符，不可删除/合并/跳过；表格行数按实际数据动态生成）';
COMMENT ON COLUMN ai_results.confidence_score   IS '综合置信度（0~1 浮点）：实体识别、关系抽取、逻辑一致性、数据完整性加权';
COMMENT ON COLUMN ai_results.confidence_details IS '置信度明细（JSONB）：各维度得分、低分字段清单、缺失字段清单、依据来源（资料片段 split_id 等）';
COMMENT ON COLUMN ai_results.review_strategy    IS '审核策略：auto_approve（≥0.95 自动通过）/ sampling_review（0.85~0.94 抽样审核）/ manual_review（<0.85 强制人工审核）';
COMMENT ON COLUMN ai_results.review_status      IS '审核状态：pending 待审（含抽样/人工待审）→ auto_approved 自动通过 / approved 人工通过 / rejected 驳回';
COMMENT ON COLUMN ai_results.reviewer_id        IS '人工审核人用户标识';
COMMENT ON COLUMN ai_results.review_comment     IS '审核意见（驳回原因、修改建议，回流 CF-04 审核反馈）';
COMMENT ON COLUMN ai_results.reviewed_at        IS '人工审核时间';
COMMENT ON COLUMN ai_results.trace_id           IS '全链路追踪 ID，可联查 audit_logs / llm_api_logs / thinking_records 排障';
COMMENT ON COLUMN ai_results.created_at         IS '创建时间';
COMMENT ON COLUMN ai_results.updated_at         IS '更新时间（由 ORM onupdate 维护）';


-- =============================================================================
-- 第二部分：核心配置与可观测表（9/17 ~ 17/17）
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 9/17 custom_rules 模板自定义校验规则表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS custom_rules (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule_id     VARCHAR(36)  NOT NULL,
    template_id VARCHAR(36)  NOT NULL,
    name        VARCHAR(256) NOT NULL,
    expression  TEXT         NOT NULL,
    severity    VARCHAR(16)  NOT NULL DEFAULT 'error',
    message     TEXT,
    is_active   BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_custom_rules_rule_id UNIQUE (rule_id),
    CONSTRAINT ck_custom_rules_severity CHECK (severity IN ('error', 'warning', 'info'))
);

CREATE INDEX IF NOT EXISTS idx_custom_rules_template_id ON custom_rules (template_id);
CREATE INDEX IF NOT EXISTS idx_custom_rules_is_active   ON custom_rules (is_active);

COMMENT ON TABLE custom_rules IS '模板自定义校验规则：在 validation 阶段与模板 Schema 校验共同把关填充结果';
COMMENT ON COLUMN custom_rules.id          IS '代理主键（自增）';
COMMENT ON COLUMN custom_rules.rule_id     IS '规则唯一标识（UUID）';
COMMENT ON COLUMN custom_rules.template_id IS '所属模板；模板删除时级联删除规则';
COMMENT ON COLUMN custom_rules.name        IS '规则名称';
COMMENT ON COLUMN custom_rules.expression  IS '规则表达式（JSONPath/条件表达式，对填充结果字段求值）';
COMMENT ON COLUMN custom_rules.severity    IS '严重级别：error 阻断提交 / warning 警告 / info 提示';
COMMENT ON COLUMN custom_rules.message     IS '校验失败提示文案';
COMMENT ON COLUMN custom_rules.is_active   IS '是否启用';
COMMENT ON COLUMN custom_rules.created_at  IS '创建时间';


-- ---------------------------------------------------------------------------
-- 10/17 user_preferences 用户偏好表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_preferences (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id             VARCHAR(64) NOT NULL,
    preferences_json    JSONB       NOT NULL DEFAULT '{}'::jsonb,
    default_template_id VARCHAR(36),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_user_preferences_user_id UNIQUE (user_id)
);

-- 说明：user_id 的 UNIQUE 约束已隐含创建 (user_id) 索引，满足角色定义的索引要求
CREATE INDEX IF NOT EXISTS idx_user_preferences_default_template ON user_preferences (default_template_id);

COMMENT ON TABLE user_preferences IS '用户个性化设置与记忆（默认模板、常用行业/工序、思考过程开关默认值、历史填报偏好）';
COMMENT ON COLUMN user_preferences.id                  IS '代理主键（自增）';
COMMENT ON COLUMN user_preferences.user_id             IS '用户标识（唯一，一人一行）';
COMMENT ON COLUMN user_preferences.preferences_json    IS '偏好与记忆（JSONB）：默认思考开关、常用字段值记忆、语言/时区、通知设置等';
COMMENT ON COLUMN user_preferences.default_template_id IS '默认模板；模板删除时置空';
COMMENT ON COLUMN user_preferences.created_at          IS '创建时间';
COMMENT ON COLUMN user_preferences.updated_at          IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 11/17 prompts 提示词主表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prompts (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    prompt_id       VARCHAR(36)  NOT NULL,
    name            VARCHAR(256) NOT NULL,
    category        VARCHAR(64)  NOT NULL,
    content         TEXT         NOT NULL,
    current_version VARCHAR(20)  NOT NULL DEFAULT 'v1.0.0',
    description     TEXT,
    created_by      VARCHAR(64),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_prompts_prompt_id UNIQUE (prompt_id)
);

CREATE INDEX IF NOT EXISTS idx_prompts_category ON prompts (category);
CREATE INDEX IF NOT EXISTS idx_prompts_name     ON prompts (name);

COMMENT ON TABLE prompts IS '提示词工程主表（Prompt 作为控制面）：content 始终等于 current_version 指向的版本内容';
COMMENT ON COLUMN prompts.id              IS '代理主键（自增）';
COMMENT ON COLUMN prompts.prompt_id       IS '提示词唯一标识（UUID），API 路径参数 {prompt_id}';
COMMENT ON COLUMN prompts.name            IS '提示词名称（如表单填报-字段映射）';
COMMENT ON COLUMN prompts.category        IS '提示词分类：intent 意图识别 / form_fill 表单填报 / report_generate 报告生成 / audit 审核 / knowledge_retrieval 知识检索 / other';
COMMENT ON COLUMN prompts.content         IS '当前生效版本的提示词正文（与 current_version 对应的 prompt_versions.content 一致）';
COMMENT ON COLUMN prompts.current_version IS '当前版本号，格式 主.次.修订（如 v1.0.0）；每次保存自动生成新版本';
COMMENT ON COLUMN prompts.description     IS '提示词用途说明';
COMMENT ON COLUMN prompts.created_by      IS '创建人用户标识';
COMMENT ON COLUMN prompts.created_at      IS '创建时间';
COMMENT ON COLUMN prompts.updated_at      IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 12/17 prompt_versions 提示词版本表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prompt_versions (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id VARCHAR(36)  NOT NULL,
    prompt_id  VARCHAR(36)  NOT NULL,
    version    VARCHAR(20)  NOT NULL,
    content    TEXT         NOT NULL,
    changelog  VARCHAR(512),
    is_active  BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_prompt_versions_version_id UNIQUE (version_id),
    CONSTRAINT uq_prompt_versions_prompt_version UNIQUE (prompt_id, version)
);

CREATE INDEX IF NOT EXISTS idx_prompt_versions_prompt_id ON prompt_versions (prompt_id);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_version   ON prompt_versions (version);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_is_active ON prompt_versions (is_active);

COMMENT ON TABLE prompt_versions IS '提示词版本历史：版本号 主.次.修订；每次保存自动创建新版本；已加载到会话的版本锁定（prompt_loads），会话期间不变；UNIQUE(prompt_id, version)';
COMMENT ON COLUMN prompt_versions.id         IS '代理主键（自增）';
COMMENT ON COLUMN prompt_versions.version_id IS '版本记录唯一标识（UUID），prompt_loads.version_id 引用目标';
COMMENT ON COLUMN prompt_versions.prompt_id  IS '所属提示词；提示词删除时级联删除版本';
COMMENT ON COLUMN prompt_versions.version    IS '版本号（主.次.修订，如 v1.2.0）';
COMMENT ON COLUMN prompt_versions.content    IS '该版本提示词正文快照（不可修改，保证历史可回溯与对比）';
COMMENT ON COLUMN prompt_versions.changelog  IS '变更说明';
COMMENT ON COLUMN prompt_versions.is_active  IS '是否当前生效版本（同一 prompt 仅一条为 TRUE）';
COMMENT ON COLUMN prompt_versions.created_at IS '版本创建时间';


-- ---------------------------------------------------------------------------
-- 13/17 prompt_loads 提示词加载记录表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS prompt_loads (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    load_id     VARCHAR(36) NOT NULL,
    prompt_id   VARCHAR(36) NOT NULL,
    version_id  VARCHAR(36) NOT NULL,
    session_id  VARCHAR(36) NOT NULL,
    loaded_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    released_at TIMESTAMPTZ,
    CONSTRAINT uq_prompt_loads_load_id UNIQUE (load_id)
);

CREATE INDEX IF NOT EXISTS idx_prompt_loads_prompt_id  ON prompt_loads (prompt_id);
CREATE INDEX IF NOT EXISTS idx_prompt_loads_session_id ON prompt_loads (session_id);
CREATE INDEX IF NOT EXISTS idx_prompt_loads_loaded_at  ON prompt_loads (loaded_at DESC);

COMMENT ON TABLE prompt_loads IS '提示词加载到会话的记录：加载即锁定该版本（会话期间不可变更），released_at 非空表示已随会话结束解锁';
COMMENT ON COLUMN prompt_loads.id          IS '代理主键（自增）';
COMMENT ON COLUMN prompt_loads.load_id     IS '加载记录唯一标识（UUID）';
COMMENT ON COLUMN prompt_loads.prompt_id   IS '被加载的提示词；提示词删除时级联删除记录';
COMMENT ON COLUMN prompt_loads.version_id  IS '被加载的版本；版本删除时级联删除记录';
COMMENT ON COLUMN prompt_loads.session_id  IS '目标会话；会话删除时级联删除记录';
COMMENT ON COLUMN prompt_loads.loaded_at   IS '加载时间';
COMMENT ON COLUMN prompt_loads.released_at IS '解锁时间（会话结束或显式卸载时写入；为空表示当前处于锁定状态）';


-- ---------------------------------------------------------------------------
-- 14/17 thinking_records 思考过程记录表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS thinking_records (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id    VARCHAR(36) NOT NULL,
    session_id   VARCHAR(36) NOT NULL,
    result_id    VARCHAR(36),
    trace_id     VARCHAR(64) NOT NULL,
    step_seq     INTEGER     NOT NULL DEFAULT 0,
    step_phase   VARCHAR(32) NOT NULL,
    step_content VARCHAR(512),
    detail       TEXT,
    metadata     JSONB       NOT NULL DEFAULT '{}'::jsonb,
    status       VARCHAR(16) NOT NULL DEFAULT 'completed',
    duration_ms  INTEGER,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_thinking_records_record_id UNIQUE (record_id),
    CONSTRAINT ck_thinking_records_step_phase CHECK (
        step_phase IN ('intent_recognition', 'template_matching', 'knowledge_retrieval',
                       'field_mapping', 'data_filling', 'validation', 'generation', 'other')),
    CONSTRAINT ck_thinking_records_status CHECK (
        status IN ('running', 'completed', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_thinking_records_session_id       ON thinking_records (session_id);
CREATE INDEX IF NOT EXISTS idx_thinking_records_step_phase       ON thinking_records (step_phase);
CREATE INDEX IF NOT EXISTS idx_thinking_records_trace_id         ON thinking_records (trace_id);
CREATE INDEX IF NOT EXISTS idx_thinking_records_created_at       ON thinking_records (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_thinking_records_session_step_seq ON thinking_records (session_id, step_seq);

COMMENT ON TABLE thinking_records IS 'Agent 思考过程分步记录，支持透明化推理（思考过程开关开启时写入）；推理链顺序：intent_recognition → template_matching → knowledge_retrieval → field_mapping → data_filling → validation → generation';
COMMENT ON COLUMN thinking_records.id           IS '代理主键（自增）';
COMMENT ON COLUMN thinking_records.record_id    IS '思考记录唯一标识（UUID）';
COMMENT ON COLUMN thinking_records.session_id   IS '所属会话；会话删除时级联删除思考记录';
COMMENT ON COLUMN thinking_records.result_id    IS '关联的 AI 结果（可空，生成类步骤才有）；用于与 ai_results / audit_logs 联查';
COMMENT ON COLUMN thinking_records.trace_id     IS '全链路追踪 ID，与 ai_results / audit_logs / llm_api_logs 联查排障';
COMMENT ON COLUMN thinking_records.step_seq     IS '步骤序号（同会话内从 0 递增，前端按此排序分步展示）';
COMMENT ON COLUMN thinking_records.step_phase   IS '步骤阶段：intent_recognition 意图识别 / template_matching 模板解析匹配 / knowledge_retrieval 资料与知识解析 / field_mapping 字段映射 / data_filling 数据填充 / validation 校验 / generation 表单或报告生成 / other';
COMMENT ON COLUMN thinking_records.step_content IS '步骤摘要（一句话，用于折叠态展示，如「映射 8/12 字段，置信度 94%」）';
COMMENT ON COLUMN thinking_records.detail       IS '步骤详情（展开态内容，如命中的模板字段清单、检索到的标准条文）';
COMMENT ON COLUMN thinking_records.metadata     IS '步骤元数据（JSONB）：耗时分布、命中 split_id、字段置信度明细、工具调用参数摘要';
COMMENT ON COLUMN thinking_records.status       IS '步骤状态：running 执行中 → completed 完成 / failed 失败';
COMMENT ON COLUMN thinking_records.duration_ms  IS '步骤耗时（毫秒）';
COMMENT ON COLUMN thinking_records.created_at   IS '创建时间';


-- ---------------------------------------------------------------------------
-- 15/17 agent_teams Agent 团队表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_teams (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    team_id         VARCHAR(36) NOT NULL,
    team_name       VARCHAR(128) NOT NULL,
    leader_agent_id VARCHAR(64),
    workers         JSONB       NOT NULL DEFAULT '[]'::jsonb,
    config          JSONB       NOT NULL DEFAULT '{}'::jsonb,
    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_teams_team_id UNIQUE (team_id)
);

CREATE INDEX IF NOT EXISTS idx_agent_teams_team_name ON agent_teams (team_name);
CREATE INDEX IF NOT EXISTS idx_agent_teams_is_active ON agent_teams (is_active);

COMMENT ON TABLE agent_teams IS '多 Agent 协同团队配置（AgentTeams：Manager → TeamAdmin → TeamLeader → Workers）；协调失败时降级单 Agent 模式';
COMMENT ON COLUMN agent_teams.id              IS '代理主键（自增）';
COMMENT ON COLUMN agent_teams.team_id         IS '团队唯一标识（UUID）';
COMMENT ON COLUMN agent_teams.team_name       IS '团队名称（如 occupational-health-form-team）';
COMMENT ON COLUMN agent_teams.leader_agent_id IS 'TeamLeader Agent 标识（负责任务拆解、分发、协调）';
COMMENT ON COLUMN agent_teams.workers         IS 'Worker 清单（JSONB）：[{role: form_filler|report_generator|auditor|knowledge_retriever, agent_id, model, enabled}]';
COMMENT ON COLUMN agent_teams.config          IS '团队运行配置（JSONB）：超时、重试/退避、降级开关、LangGraph 检查点配置等';
COMMENT ON COLUMN agent_teams.is_active       IS '是否启用';
COMMENT ON COLUMN agent_teams.created_at      IS '创建时间';
COMMENT ON COLUMN agent_teams.updated_at      IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 16/17 audit_logs 审核日志表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_logs (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    audit_id      VARCHAR(36) NOT NULL,
    result_id     VARCHAR(36),
    form_id       VARCHAR(64),
    bill_no       VARCHAR(64),
    operation     VARCHAR(32) NOT NULL,
    trigger_type  VARCHAR(32) NOT NULL DEFAULT 'manual',
    operator_id   VARCHAR(64),
    retry_count   INTEGER     NOT NULL DEFAULT 0,
    result        VARCHAR(16) NOT NULL DEFAULT 'pending',
    error_message VARCHAR(1024),
    duration_ms   INTEGER,
    trace_id      VARCHAR(64) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_audit_logs_audit_id UNIQUE (audit_id),
    CONSTRAINT ck_audit_logs_operation CHECK (
        operation IN ('submit_review', 'auto_approve', 'approve', 'reject',
                      'return', 'recheck', 'retry', 'archive',
                      'task_create', 'task_update', 'task_delete', 'report_generate')),
    CONSTRAINT ck_audit_logs_trigger_type CHECK (
        trigger_type IN ('auto', 'manual', 'sampling', 'scheduled', 'api')),
    CONSTRAINT ck_audit_logs_result CHECK (result IN ('success', 'failed', 'pending'))
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_result_id  ON audit_logs (result_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_trace_id   ON audit_logs (trace_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_operator   ON audit_logs (operator_id);

COMMENT ON TABLE audit_logs IS 'AI 结果人工审核与置信度复核日志（CF-03 审核工作流留痕）；含检测任务操作留痕（DT-06）与报告批量生成受理留痕（P2 RO-04，operation=report_generate）；置信度分值与明细权威数据在 ai_results，可经 result_id 联查';
COMMENT ON COLUMN audit_logs.id            IS '代理主键（自增）';
COMMENT ON COLUMN audit_logs.audit_id      IS '审核日志唯一标识（UUID）；API /api/logs/audit/{log_id} 即指此字段';
COMMENT ON COLUMN audit_logs.result_id     IS '被审核的 AI 结果（ai_results.result_id）；结果删除时置空以保留日志';
COMMENT ON COLUMN audit_logs.form_id       IS '关联表单标识（表单类结果对应的表单业务 ID）';
COMMENT ON COLUMN audit_logs.bill_no       IS '关联单据编号（如检测任务编号 task_no）';
COMMENT ON COLUMN audit_logs.operation     IS '审核操作：submit_review 提交审核 / auto_approve 自动通过 / approve 通过 / reject 驳回 / return 退回修改 / recheck 复核 / retry 重试 / archive 归档';
COMMENT ON COLUMN audit_logs.trigger_type  IS '触发方式：auto 系统自动（阈值判定）/ manual 人工 / sampling 抽样 / scheduled 定时 / api 接口调用';
COMMENT ON COLUMN audit_logs.operator_id   IS '操作人用户标识（系统自动时为 system）；对应 /api/logs/audit 的 operator 过滤';
COMMENT ON COLUMN audit_logs.retry_count   IS '同一结果的审核重试次数';
COMMENT ON COLUMN audit_logs.result        IS '操作结果：success 成功 / failed 失败 / pending 处理中';
COMMENT ON COLUMN audit_logs.error_message IS '失败原因';
COMMENT ON COLUMN audit_logs.duration_ms   IS '操作耗时（毫秒）';
COMMENT ON COLUMN audit_logs.trace_id      IS '全链路追踪 ID，与 ai_results / llm_api_logs / thinking_records 联查';
COMMENT ON COLUMN audit_logs.created_at    IS '创建时间';


-- ---------------------------------------------------------------------------
-- 17/17 llm_api_logs LLM 调用日志表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS llm_api_logs (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    log_id           VARCHAR(36) NOT NULL,
    trace_id         VARCHAR(64) NOT NULL,
    model            VARCHAR(64),
    endpoint         VARCHAR(256),
    request_payload  JSONB,
    response_payload JSONB,
    duration_ms      INTEGER,
    token_usage      JSONB       NOT NULL DEFAULT '{}'::jsonb,
    biz_success      BOOLEAN     NOT NULL DEFAULT FALSE,
    error_code       VARCHAR(64),
    retry_seq        INTEGER     NOT NULL DEFAULT 0,
    client_ip        VARCHAR(64),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_llm_api_logs_log_id UNIQUE (log_id)
);

CREATE INDEX IF NOT EXISTS idx_llm_api_logs_trace_id   ON llm_api_logs (trace_id);
CREATE INDEX IF NOT EXISTS idx_llm_api_logs_model      ON llm_api_logs (model);
CREATE INDEX IF NOT EXISTS idx_llm_api_logs_biz_success ON llm_api_logs (biz_success);
CREATE INDEX IF NOT EXISTS idx_llm_api_logs_created_at ON llm_api_logs (created_at DESC);

COMMENT ON TABLE llm_api_logs IS 'LLM API 调用全链路日志（每次调用必写，保留 API_LOG_RETENTION_DAYS=90 天）；密钥只存环境变量，绝不入库、绝不出现在日志字段中';
COMMENT ON COLUMN llm_api_logs.id               IS '代理主键（自增）';
COMMENT ON COLUMN llm_api_logs.log_id           IS '日志唯一标识（UUID）；API /api/logs/llm/{log_id} 取详情即指此字段';
COMMENT ON COLUMN llm_api_logs.trace_id         IS '全链路追踪 ID，与 ai_results / audit_logs / thinking_records 联查排障';
COMMENT ON COLUMN llm_api_logs.model            IS '模型名（glm-5 或 Ollama fallback 模型）';
COMMENT ON COLUMN llm_api_logs.endpoint         IS '调用端点（LLM_BASE_URL + 路径，不含密钥）';
COMMENT ON COLUMN llm_api_logs.request_payload  IS '请求载荷（JSONB，已脱敏）：剔除/掩码 API Key、Authorization、身份证号、手机号等敏感信息，超长内容截断';
COMMENT ON COLUMN llm_api_logs.response_payload IS '响应载荷（JSONB，已截断）：保留结构关键字段与文本前 N 字符，防止日志膨胀';
COMMENT ON COLUMN llm_api_logs.duration_ms      IS '调用耗时（毫秒，用于 Prometheus 延迟分位数统计）';
COMMENT ON COLUMN llm_api_logs.token_usage      IS 'Token 用量（JSONB）：{prompt_tokens, completion_tokens, total_tokens}';
COMMENT ON COLUMN llm_api_logs.biz_success      IS '业务是否成功（解析成功且通过校验为 TRUE；HTTP 成功但解析失败为 FALSE）';
COMMENT ON COLUMN llm_api_logs.error_code       IS '错误码（超时、限流、鉴权失败、解析失败等）';
COMMENT ON COLUMN llm_api_logs.retry_seq        IS '重试序号（0 为首次调用，配合 tenacity 退避策略）';
COMMENT ON COLUMN llm_api_logs.client_ip        IS '发起调用的客户端 IP（服务端记录，用于安全审计）';
COMMENT ON COLUMN llm_api_logs.created_at       IS '创建时间';


-- =============================================================================
-- 第三部分：P0 契约必需的补充表（超出角色定义 17 表清单，理由见下）
-- -----------------------------------------------------------------------------
-- 说明：P0 API 契约（docs/API契约-P0.md）包含 /api/reports/**（RO-01 PDF 报告生成）
-- 与 /api/standards/**（DR-01~04 标准导入/更新追踪/版本管理/检索），二者均需关系型持久化；
-- 向量检索数据存于 Milvus/Chroma（standards.vector_collection 指向集合名），本表仅存元数据。
-- 如评审决定收缩范围，可整体删除本部分，不影响前 17 张核心表。
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 18（补充） reports 生成的报告表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reports (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id         VARCHAR(36)  NOT NULL,
    task_id           VARCHAR(36),
    template_id       VARCHAR(36),
    result_id         VARCHAR(36),
    report_type       VARCHAR(32)  NOT NULL,
    title             VARCHAR(256),
    generation_status VARCHAR(16)  NOT NULL DEFAULT 'pending',
    file_format       VARCHAR(16)  NOT NULL DEFAULT 'pdf',
    file_path         VARCHAR(1024),
    file_size         BIGINT,
    content           JSONB        NOT NULL DEFAULT '{}'::jsonb,
    version           INTEGER      NOT NULL DEFAULT 1,
    is_latest         BOOLEAN      NOT NULL DEFAULT TRUE,
    generated_by      VARCHAR(64),
    generated_at      TIMESTAMPTZ,
    trace_id          VARCHAR(64)  NOT NULL,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_reports_report_id UNIQUE (report_id),
    CONSTRAINT ck_reports_report_type CHECK (
        report_type IN ('detection_report', 'sampling_plan', 'sample_handover',
                        'sampling_record', 'lab_record', 'compliance_report', 'other')),
    CONSTRAINT ck_reports_generation_status CHECK (
        generation_status IN ('pending', 'generating', 'generated', 'failed')),
    CONSTRAINT ck_reports_file_format CHECK (
        file_format IN ('pdf', 'docx', 'xlsx'))
);

CREATE INDEX IF NOT EXISTS idx_reports_task_id     ON reports (task_id);
CREATE INDEX IF NOT EXISTS idx_reports_template_id ON reports (template_id);
CREATE INDEX IF NOT EXISTS idx_reports_status      ON reports (generation_status);
CREATE INDEX IF NOT EXISTS idx_reports_created_at  ON reports (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reports_trace_id    ON reports (trace_id);

COMMENT ON TABLE reports IS '生成的报告/表单文件记录（RO-01 PDF 为 P0；docx/xlsx 属 RO-02 P1）；单次批量生成 ≤10 份（MAX_REPORTS_PER_BATCH）';
COMMENT ON COLUMN reports.id                IS '代理主键（自增）';
COMMENT ON COLUMN reports.report_id         IS '报告唯一标识（UUID），API 路径参数 {report_id}';
COMMENT ON COLUMN reports.task_id           IS '所属检测任务；任务删除时级联删除报告记录与文件';
COMMENT ON COLUMN reports.template_id       IS '生成所用模板（RT-05 模板选择）；模板删除时置空';
COMMENT ON COLUMN reports.result_id         IS '来源 AI 结果（ai_results.result_id，可空），用于置信度审核联动';
COMMENT ON COLUMN reports.report_type       IS '报告/表单类型：detection_report 检测报告 / sampling_plan 现场采样计划表 / sample_handover 样品交接单 / sampling_record 采样原始记录 / lab_record 实验室原始记录 / compliance_report 合规检查报告 / other';
COMMENT ON COLUMN reports.title             IS '报告标题（默认「{client_name}{report_type}报告」）';
COMMENT ON COLUMN reports.generation_status IS '生成状态：pending 待生成 → generating 生成中 → generated 已生成 / failed 生成失败';
COMMENT ON COLUMN reports.file_format       IS '文件格式：pdf（P0）/ docx、xlsx（P1，RO-02）';
COMMENT ON COLUMN reports.file_path         IS '生成文件存储路径';
COMMENT ON COLUMN reports.file_size         IS '文件大小（字节）';
COMMENT ON COLUMN reports.content           IS '报告结构化数据快照（JSONB）：章节、字段值、图表配置，用于重新生成与在线预览';
COMMENT ON COLUMN reports.version           IS '版本号（重新生成递增）；历史版本保留，is_latest 标记当前版本';
COMMENT ON COLUMN reports.is_latest         IS '是否当前版本（同一任务同一类型仅一条为 TRUE）';
COMMENT ON COLUMN reports.generated_by      IS '生成发起人用户标识';
COMMENT ON COLUMN reports.generated_at      IS '生成完成时间';
COMMENT ON COLUMN reports.trace_id          IS '全链路追踪 ID（生成过程涉及的 LLM 调用可经此联查 llm_api_logs）';
COMMENT ON COLUMN reports.created_at        IS '创建时间';
COMMENT ON COLUMN reports.updated_at        IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 19（补充） standards 标准知识库元数据表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS standards (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    standard_id       VARCHAR(36)  NOT NULL,
    standard_no       VARCHAR(64)  NOT NULL,
    name              VARCHAR(512) NOT NULL,
    standard_system   VARCHAR(32)  NOT NULL DEFAULT 'GBZ',
    category          VARCHAR(64),
    content           TEXT,
    version           VARCHAR(32)  NOT NULL DEFAULT 'v1.0',
    effective_date    DATE,
    status            VARCHAR(16)  NOT NULL DEFAULT 'active',
    source_type       VARCHAR(16)  NOT NULL DEFAULT 'import',
    file_path         VARCHAR(1024),
    vector_collection VARCHAR(128),
    last_checked_at   TIMESTAMPTZ,
    last_checked_result VARCHAR(256),
    created_by        VARCHAR(64),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_standards_standard_id UNIQUE (standard_id),
    CONSTRAINT uq_standards_no_version UNIQUE (standard_no, version),
    CONSTRAINT ck_standards_standard_system CHECK (
        standard_system IN ('GBZ', 'GB', 'NIOSH', 'OSHA', 'ACGIH', 'EN', 'OTHER')),
    CONSTRAINT ck_standards_status CHECK (
        status IN ('draft', 'active', 'superseded', 'abolished')),
    CONSTRAINT ck_standards_source_type CHECK (
        source_type IN ('import', 'sync', 'manual'))
);

CREATE INDEX IF NOT EXISTS idx_standards_standard_no     ON standards (standard_no);
CREATE INDEX IF NOT EXISTS idx_standards_name            ON standards (name);
CREATE INDEX IF NOT EXISTS idx_standards_standard_system ON standards (standard_system);
CREATE INDEX IF NOT EXISTS idx_standards_status          ON standards (status);
CREATE INDEX IF NOT EXISTS idx_standards_effective_date  ON standards (effective_date);

COMMENT ON TABLE standards IS '职业卫生标准知识库元数据（DR-01 导入 / DR-02 更新追踪 / DR-03 版本管理 / DR-04 检索）；正文向量存于 Milvus/Chroma，本表存元数据与集合映射';
COMMENT ON COLUMN standards.id                   IS '代理主键（自增）';
COMMENT ON COLUMN standards.standard_id          IS '标准唯一标识（UUID），API 路径参数 {standard_id}';
COMMENT ON COLUMN standards.standard_no          IS '标准编号（如 GBZ 331—2024、GBZ 2.1—2019）；与 version 联合唯一，支撑同一标准多版本共存';
COMMENT ON COLUMN standards.name                 IS '标准名称（如 职业卫生技术服务工作规范）';
COMMENT ON COLUMN standards.standard_system      IS '标准体系：GBZ / GB / NIOSH / OSHA / ACGIH / EN / OTHER（DR-05 多标准对比按体系分组）';
COMMENT ON COLUMN standards.category             IS '标准分类（限值 / 采样方法 / 检测方法 / 技术规范 / 评价等）';
COMMENT ON COLUMN standards.content              IS '标准正文全文（导入时抽取的纯文本，向量入库的原文来源）';
COMMENT ON COLUMN standards.version              IS '标准版本号（同编号不同版本并存，保留历史版本可追溯）';
COMMENT ON COLUMN standards.effective_date       IS '实施日期（如 2025-05-01）';
COMMENT ON COLUMN standards.status               IS '标准状态：draft 草稿 / active 现行 / superseded 被替代 / abolished 废止';
COMMENT ON COLUMN standards.source_type          IS '来源：import 批量导入 / sync 定时同步（SYNC_SCHEDULE）/ manual 手工录入';
COMMENT ON COLUMN standards.file_path            IS '标准原文文件路径（PDF/Word）';
COMMENT ON COLUMN standards.vector_collection    IS '向量库集合名（Milvus/Chroma），DR-04 检索经此路由';
COMMENT ON COLUMN standards.last_checked_at      IS '最近一次更新检查时间（DR-02 定时任务写入）';
COMMENT ON COLUMN standards.last_checked_result  IS '最近一次更新检查结论（如「无更新」/「发现新版 2026 版」）';
COMMENT ON COLUMN standards.created_by           IS '导入/录入人用户标识';
COMMENT ON COLUMN standards.created_at           IS '创建时间';
COMMENT ON COLUMN standards.updated_at           IS '更新时间（由 ORM onupdate 维护）';


-- =============================================================================
-- 第四部分：P1 阶段增量表（12 张，v1.1 新增；API 契约见 docs/API契约-P1.md）
-- -----------------------------------------------------------------------------
-- 功能 ID → 表映射
--   DR-05/AI-05 多标准对比     : standard_limits（限值参考数据，seed 内置）
--   RT-03/RT-04 模板编辑与版本 : template_versions（对齐 prompt_versions 成熟模式）
--   RO-02 多格式导出           : 无新表（复用 reports.file_format = docx/xlsx）
--   RO-03 图表自动生成         : report_charts（图表配置与静态图片产物）
--   GC-03 归档检查             : archive_checklist_items（清单配置）+ compliance_checks（检查记录）
--   GC-04 合规报告             : 无新表（复用 reports.report_type = compliance_report）
--   AN-04 标注质量控制         : annotation_quality_checks
--   CF-04 审核反馈             : audit_feedbacks
--   CF-05 模型优化             : model_optimization_tasks + model_versions
--   SP-01~03 机构资质管理      : org_credentials + personnel_credentials + service_records
--   AI-06 异常数据分析         : 无新表（复用 ai_results.generation_type = data_analysis）
-- 设计原则：P1 全部采用「新增表」，不对既有 19 表做任何 ALTER（sqlite 不支持
-- ADD COLUMN IF NOT EXISTS）；唯一的存量变更是 ai_results.generation_type 的 CHECK
-- 约束扩列（新增 standard_compare），单独收敛于 backend/sql/migrations_p1.sql。
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 20（P1） standard_limits 职业接触限值参考表（DR-05 / AI-05）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS standard_limits (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    limit_id          VARCHAR(36)   NOT NULL,
    standard_id       VARCHAR(36),
    standard_system   VARCHAR(16)   NOT NULL,
    standard_no       VARCHAR(64)   NOT NULL,
    substance_name    VARCHAR(256)  NOT NULL,
    substance_name_en VARCHAR(256),
    cas_no            VARCHAR(32),
    hazard_category   VARCHAR(16)   NOT NULL DEFAULT 'chemical',
    limit_type        VARCHAR(16)   NOT NULL,
    limit_value       DOUBLE PRECISION,
    limit_unit        VARCHAR(32),
    limit_text        VARCHAR(128),
    limit_note        VARCHAR(256),
    version           VARCHAR(32)   NOT NULL DEFAULT 'v1.0',
    effective_date    DATE,
    source_type       VARCHAR(16)   NOT NULL DEFAULT 'builtin',
    is_active         BOOLEAN       NOT NULL DEFAULT TRUE,
    created_by        VARCHAR(64),
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_standard_limits_limit_id UNIQUE (limit_id),
    CONSTRAINT uq_standard_limits_row UNIQUE (standard_system, standard_no, substance_name, limit_type, version),
    CONSTRAINT ck_standard_limits_standard_system CHECK (
        standard_system IN ('GBZ', 'GB', 'NIOSH', 'OSHA', 'ACGIH', 'EN', 'OTHER')),
    CONSTRAINT ck_standard_limits_hazard_category CHECK (
        hazard_category IN ('dust', 'chemical', 'physical', 'biological', 'other')),
    CONSTRAINT ck_standard_limits_limit_type CHECK (
        limit_type IN ('TWA', 'STEL', 'C', 'MAC', 'OTHER')),
    CONSTRAINT ck_standard_limits_source_type CHECK (
        source_type IN ('builtin', 'manual', 'import'))
);

CREATE INDEX IF NOT EXISTS idx_standard_limits_substance   ON standard_limits (substance_name);
CREATE INDEX IF NOT EXISTS idx_standard_limits_cas_no      ON standard_limits (cas_no);
CREATE INDEX IF NOT EXISTS idx_standard_limits_system      ON standard_limits (standard_system);
CREATE INDEX IF NOT EXISTS idx_standard_limits_hazard_cat  ON standard_limits (hazard_category);
CREATE INDEX IF NOT EXISTS idx_standard_limits_is_active   ON standard_limits (is_active);
CREATE INDEX IF NOT EXISTS idx_standard_limits_standard_no ON standard_limits (standard_no);

COMMENT ON TABLE standard_limits IS '职业接触限值（OEL）参考数据表，DR-05 多标准对比与 AI-05 多标准对比评价的确定性数据源；GBZ 2.1 / NIOSH / OSHA / ACGIH / EN 限值由 seeds 内置写入（source_type=builtin）。同一危害因素按 standard_system 各取一行形成对照；AI-05 的对比结论（含差异说明）为 LLM 生成，落 ai_results（generation_type=standard_compare）并附置信度';
COMMENT ON COLUMN standard_limits.id                IS '代理主键（自增）';
COMMENT ON COLUMN standard_limits.limit_id          IS '限值记录唯一标识（UUID），API 路径参数 {limit_id}';
COMMENT ON COLUMN standard_limits.standard_id       IS '来源标准（standards.standard_id，可空）；标准删除时置空，限值数据保留';
COMMENT ON COLUMN standard_limits.standard_system   IS '标准体系：GBZ / GB / NIOSH / OSHA / ACGIH / EN / OTHER（与 standards.standard_system 同枚举，保证跨表一致）';
COMMENT ON COLUMN standard_limits.standard_no       IS '来源标准编号（如 GBZ 2.1—2019、NIOSH Pocket Guide）；参与幂等去重键，必须填写';
COMMENT ON COLUMN standard_limits.substance_name    IS '危害因素（物质）中文名称，如 电焊烟尘、苯、噪声';
COMMENT ON COLUMN standard_limits.substance_name_en IS '危害因素英文名称（跨标准对照对齐辅助，如 Benzene）';
COMMENT ON COLUMN standard_limits.cas_no            IS 'CAS 号（跨标准物质对齐的可靠依据，物理因素类可为空）';
COMMENT ON COLUMN standard_limits.hazard_category   IS '危害因素类别：dust 粉尘 / chemical 化学毒物 / physical 物理因素 / biological 生物因素 / other';
COMMENT ON COLUMN standard_limits.limit_type        IS '限值类型：TWA 8h 时间加权平均 / STEL 15min 短时接触 / C 最高浓度 / MAC 最高容许浓度（GBZ 体系）/ OTHER；与 standard_system 组合解读（GBZ+TWA=PC-TWA、ACGIH+TWA=TLV-TWA、OSHA+TWA=PEL-TWA、NIOSH+TWA=REL-TWA）';
COMMENT ON COLUMN standard_limits.limit_value       IS '限值数值（数值型，供对比计算与越限判定，如 6、40）；无明确数值时为空并用 limit_text 表述';
COMMENT ON COLUMN standard_limits.limit_unit        IS '限值单位（mg/m3、ppm、f/mL、dB(A) 等）；跨标准对比需注意单位换算（ppm↔mg/m3 由服务端换算并标注依据）';
COMMENT ON COLUMN standard_limits.limit_text        IS '限值原文表述（如「总尘 8 mg/m3」「≤0.5 f/mL」），用于报告展示与溯源';
COMMENT ON COLUMN standard_limits.limit_note        IS '备注（如 皮：可经皮肤吸收 / 致敏标记 / BEI 参考值 / 同时尚需测定呼尘）';
COMMENT ON COLUMN standard_limits.version           IS '限值数据版本号（随来源标准版本联动，如 v2019）；参与幂等去重键';
COMMENT ON COLUMN standard_limits.effective_date    IS '限值生效日期';
COMMENT ON COLUMN standard_limits.source_type       IS '数据来源：builtin 内置 seed / manual 手工维护（P1 API）/ import 批量导入';
COMMENT ON COLUMN standard_limits.is_active         IS '是否参与对比（FALSE 为历史/停用数据，保留可追溯）';
COMMENT ON COLUMN standard_limits.created_by        IS '创建人（builtin 时为 seed）';
COMMENT ON COLUMN standard_limits.created_at        IS '创建时间';
COMMENT ON COLUMN standard_limits.updated_at        IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 21（P1） template_versions 模板版本历史表（RT-03 在线编辑 / RT-04 版本管理与回滚）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS template_versions (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id   VARCHAR(36)   NOT NULL,
    template_id  VARCHAR(36)   NOT NULL,
    version      INTEGER       NOT NULL,
    name         VARCHAR(256)  NOT NULL,
    schema_json  JSONB         NOT NULL,
    change_type  VARCHAR(16)   NOT NULL DEFAULT 'edit',
    changelog    VARCHAR(512),
    base_version INTEGER,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    edited_by    VARCHAR(64),
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_template_versions_version_id UNIQUE (version_id),
    CONSTRAINT uq_template_versions_template_version UNIQUE (template_id, version),
    CONSTRAINT ck_template_versions_change_type CHECK (
        change_type IN ('create', 'edit', 'import', 'rollback')),
    CONSTRAINT ck_template_versions_version CHECK (version >= 1)
);

CREATE INDEX IF NOT EXISTS idx_template_versions_template_id ON template_versions (template_id);
CREATE INDEX IF NOT EXISTS idx_template_versions_is_active   ON template_versions (is_active);
CREATE INDEX IF NOT EXISTS idx_template_versions_created_at  ON template_versions (created_at DESC);

COMMENT ON TABLE template_versions IS '模板版本历史（RT-03/RT-04）：设计对齐 prompts/prompt_versions 成熟模式 —— 保存即建版本（schema_json 快照不可变）、历史全保留、回滚以新版本写回（不删历史）、is_active 指向当前生效版本；版本号为递增整数（与 templates.version 同口径，区别于提示词的主.次.修订）；同一时刻同一模板仅一条 is_active=TRUE，其 version 必须等于 templates.version';
COMMENT ON COLUMN template_versions.version_id   IS '版本记录唯一标识（UUID）';
COMMENT ON COLUMN template_versions.template_id  IS '所属模板；模板删除时级联删除版本历史';
COMMENT ON COLUMN template_versions.version      IS '版本序号（从 1 递增）；UNIQUE(template_id, version)；templates.version 即当前生效版本号';
COMMENT ON COLUMN template_versions.name         IS '该版本的模板名称快照（模板改名后历史版本仍可回溯）';
COMMENT ON COLUMN template_versions.schema_json  IS '该版本模板 Schema 快照（不可修改，保证历史可回溯与版本对比；结构与 templates.schema_json 完全一致，模板精准填报约束同样适用）';
COMMENT ON COLUMN template_versions.change_type  IS '版本产生方式：create 创建（首版 v1）/ edit 在线编辑（RT-03：PUT 与结构化编辑器保存）/ import 导入解析（RT-02 docx）/ rollback 回滚写回（RT-04）';
COMMENT ON COLUMN template_versions.changelog    IS '变更说明（回滚时自动记录「rollback from vN」）';
COMMENT ON COLUMN template_versions.base_version IS '编辑基准版本号（RT-03 乐观锁：请求携带的 base_version 与 templates.version 不一致返回 40901，防止并发编辑互相覆盖）';
COMMENT ON COLUMN template_versions.is_active    IS '是否当前生效版本（同一模板仅一条为 TRUE；回滚时迁移到新写回的版本）';
COMMENT ON COLUMN template_versions.edited_by    IS '编辑人用户标识';
COMMENT ON COLUMN template_versions.created_at   IS '版本创建时间';


-- ---------------------------------------------------------------------------
-- 22（P1） report_charts 报告图表表（RO-03 图表自动生成）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS report_charts (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chart_id          VARCHAR(36)   NOT NULL,
    report_id         VARCHAR(36)   NOT NULL,
    task_id           VARCHAR(36),
    chart_type        VARCHAR(16)   NOT NULL,
    title             VARCHAR(256),
    chart_seq         INTEGER       NOT NULL DEFAULT 0,
    chart_config      JSONB         NOT NULL DEFAULT '{}'::jsonb,
    data_snapshot     JSONB         NOT NULL DEFAULT '{}'::jsonb,
    image_path        VARCHAR(1024),
    image_format      VARCHAR(8)    NOT NULL DEFAULT 'png',
    image_width       INTEGER,
    image_height      INTEGER,
    generation_status VARCHAR(16)   NOT NULL DEFAULT 'pending',
    error_message     VARCHAR(1024),
    generated_by      VARCHAR(64),
    generated_at      TIMESTAMPTZ,
    trace_id          VARCHAR(64)   NOT NULL,
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_report_charts_chart_id UNIQUE (chart_id),
    CONSTRAINT ck_report_charts_chart_type CHECK (
        chart_type IN ('bar', 'line', 'pie', 'box', 'scatter', 'other')),
    CONSTRAINT ck_report_charts_generation_status CHECK (
        generation_status IN ('pending', 'generating', 'generated', 'failed')),
    CONSTRAINT ck_report_charts_image_format CHECK (
        image_format IN ('png', 'svg', 'jpg'))
);

CREATE INDEX IF NOT EXISTS idx_report_charts_report_id ON report_charts (report_id);
CREATE INDEX IF NOT EXISTS idx_report_charts_task_id   ON report_charts (task_id);
CREATE INDEX IF NOT EXISTS idx_report_charts_type      ON report_charts (chart_type);
CREATE INDEX IF NOT EXISTS idx_report_charts_trace_id  ON report_charts (trace_id);

COMMENT ON TABLE report_charts IS '报告图表配置与产物（RO-03）：后端以 matplotlib（Agg 后端，无 GUI 依赖，延迟导入 + 不可用时降级跳过图表不阻断报告生成）等服务端渲染生成静态图片并嵌入报告；前端仅负责配置展示与触发，不做客户端渲染；检测结果柱状图（bar）与趋势图（line）为默认产出';
COMMENT ON COLUMN report_charts.chart_id          IS '图表唯一标识（UUID），API 路径参数 {chart_id}';
COMMENT ON COLUMN report_charts.report_id         IS '所属报告；报告删除时级联删除图表记录与图片文件；报告重新生成时图表随之重建（chart_id 变化，前端需重新拉取）';
COMMENT ON COLUMN report_charts.task_id           IS '冗余任务标识（便于任务级图表统计）；任务删除时级联删除';
COMMENT ON COLUMN report_charts.chart_type        IS '图表类型：bar 柱状图（检测结果/接触比对比）/ line 趋势图（历史批次趋势）/ pie 占比构成 / box 箱线图（离散度与异常点）/ scatter 散点图 / other';
COMMENT ON COLUMN report_charts.title             IS '图表标题（如「各采样点苯接触浓度与限值对比」）';
COMMENT ON COLUMN report_charts.chart_seq         IS '图表在报告中的排序号（同报告内从 0 递增，嵌入位置依据）';
COMMENT ON COLUMN report_charts.chart_config      IS '图表配置（JSONB）：数据源（ai_results/split_results 字段路径或检测数据集）、x/y 轴、系列与分组、阈值线/限值参考线、配色、图例、是否显示数值标签等';
COMMENT ON COLUMN report_charts.data_snapshot     IS '绘图数据快照（JSONB）：实际参与绘图的行列数据，保证重渲染结果一致并支持追溯';
COMMENT ON COLUMN report_charts.image_path        IS '渲染产物存储路径（本地卷/对象存储 key）；generation_status=failed 时为空';
COMMENT ON COLUMN report_charts.image_format      IS '图片格式：png（默认，嵌入 PDF/Word）/ svg（矢量，嵌入 Word 更清晰）/ jpg';
COMMENT ON COLUMN report_charts.image_width       IS '图片宽度（像素，DPI 换算后）';
COMMENT ON COLUMN report_charts.image_height      IS '图片高度（像素）';
COMMENT ON COLUMN report_charts.generation_status IS '生成状态：pending 待生成 → generating 生成中 → generated 已生成 / failed 失败（error_message 非空）';
COMMENT ON COLUMN report_charts.error_message     IS '生成失败原因（如 数据源为空、matplotlib 不可用）';
COMMENT ON COLUMN report_charts.generated_by      IS '生成发起人用户标识（自动生成时为 system）';
COMMENT ON COLUMN report_charts.generated_at      IS '生成完成时间';
COMMENT ON COLUMN report_charts.trace_id          IS '全链路追踪 ID（图表生成不调 LLM 也需可追溯，与 reports.trace_id 同源或独立）';
COMMENT ON COLUMN report_charts.created_at        IS '创建时间';


-- ---------------------------------------------------------------------------
-- 23（P1） archive_checklist_items 归档资料检查清单配置表（GC-03）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS archive_checklist_items (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id      VARCHAR(36)   NOT NULL,
    item_code    VARCHAR(32)   NOT NULL,
    item_name    VARCHAR(256)  NOT NULL,
    clause_no    VARCHAR(32)   NOT NULL DEFAULT '5.2.10',
    is_required  BOOLEAN       NOT NULL DEFAULT TRUE,
    sort_no      INTEGER       NOT NULL DEFAULT 0,
    match_type   VARCHAR(16)   NOT NULL DEFAULT 'manual',
    match_rule   JSONB         NOT NULL DEFAULT '{}'::jsonb,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_archive_checklist_items_item_id UNIQUE (item_id),
    CONSTRAINT uq_archive_checklist_items_item_code UNIQUE (item_code),
    CONSTRAINT ck_archive_checklist_items_match_type CHECK (
        match_type IN ('auto_template', 'auto_report', 'auto_material', 'manual'))
);

CREATE INDEX IF NOT EXISTS idx_archive_checklist_items_is_active ON archive_checklist_items (is_active);
CREATE INDEX IF NOT EXISTS idx_archive_checklist_items_sort_no   ON archive_checklist_items (sort_no);

COMMENT ON TABLE archive_checklist_items IS '归档资料检查清单配置（GC-03，依据 GBZ 331—2024 5.2.10 条）：由 seeds 内置标准清单，机构可按需增删或调整必填性（配置驱动，避免硬编码）；compliance_checks（check_type=archive）按本清单逐项判定齐全性';
COMMENT ON COLUMN archive_checklist_items.item_id     IS '清单项唯一标识（UUID）';
COMMENT ON COLUMN archive_checklist_items.item_code   IS '清单项编码（唯一，如 ARC-01），compliance_checks.result 逐项结论以此关联';
COMMENT ON COLUMN archive_checklist_items.item_name   IS '清单项名称（如 检测委托协议书、现场调查资料、采样原始记录、检测报告正本）';
COMMENT ON COLUMN archive_checklist_items.clause_no   IS '依据条款号（默认 5.2.10）';
COMMENT ON COLUMN archive_checklist_items.is_required IS '是否必备项（FALSE 为选备项，缺失不判不齐全）';
COMMENT ON COLUMN archive_checklist_items.sort_no     IS '展示/检查顺序号';
COMMENT ON COLUMN archive_checklist_items.match_type  IS '齐全性判定方式：auto_template 按模板 category 自动比对 / auto_report 按报告类型自动比对 / auto_material 按已解析资料关键字自动比对 / manual 人工确认';
COMMENT ON COLUMN archive_checklist_items.match_rule  IS '自动判定规则（JSONB）：{template_category, report_type, material_keyword, min_count} 等，服务端据此自动判 present';
COMMENT ON COLUMN archive_checklist_items.is_active   IS '是否启用（停用项不参与检查，保留配置可追溯）';
COMMENT ON COLUMN archive_checklist_items.created_at  IS '创建时间';
COMMENT ON COLUMN archive_checklist_items.updated_at  IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 24（P1） compliance_checks 合规检查执行记录表（GC-01/02 持久化 + GC-03 归档检查）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compliance_checks (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    check_id          VARCHAR(36)   NOT NULL,
    report_id         VARCHAR(36),
    task_id           VARCHAR(36),
    check_type        VARCHAR(16)   NOT NULL,
    rule_no           VARCHAR(32),
    checklist_version VARCHAR(32),
    passed            BOOLEAN       NOT NULL DEFAULT FALSE,
    total_items       INTEGER       NOT NULL DEFAULT 0,
    passed_items      INTEGER       NOT NULL DEFAULT 0,
    complete_ratio    DOUBLE PRECISION,
    result            JSONB         NOT NULL DEFAULT '{}'::jsonb,
    issues            JSONB         NOT NULL DEFAULT '[]'::jsonb,
    checked_by        VARCHAR(64),
    checked_at        TIMESTAMPTZ,
    trace_id          VARCHAR(64)   NOT NULL,
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_compliance_checks_check_id UNIQUE (check_id),
    CONSTRAINT ck_compliance_checks_check_type CHECK (
        check_type IN ('content', 'signature', 'archive')),
    CONSTRAINT ck_compliance_checks_complete_ratio CHECK (
        complete_ratio IS NULL OR (complete_ratio >= 0 AND complete_ratio <= 1))
);

CREATE INDEX IF NOT EXISTS idx_compliance_checks_report_id ON compliance_checks (report_id);
CREATE INDEX IF NOT EXISTS idx_compliance_checks_task_id   ON compliance_checks (task_id);
CREATE INDEX IF NOT EXISTS idx_compliance_checks_type      ON compliance_checks (check_type);
CREATE INDEX IF NOT EXISTS idx_compliance_checks_passed    ON compliance_checks (passed);
CREATE INDEX IF NOT EXISTS idx_compliance_checks_trace_id  ON compliance_checks (trace_id);
CREATE INDEX IF NOT EXISTS idx_compliance_checks_created_at ON compliance_checks (created_at DESC);

COMMENT ON TABLE compliance_checks IS '合规检查执行记录（GC-01 内容 5.2.8.4 / GC-02 签名盖章 5.2.9 / GC-03 归档资料 5.2.10）：P0 的即时检查结果自本表起持久化，作为 GC-04 合规报告的数据源；一次检查一条记录，重复检查追加新记录（历史保留可追溯）';
COMMENT ON COLUMN compliance_checks.check_id          IS '检查记录唯一标识（UUID），API 路径参数 {check_id}';
COMMENT ON COLUMN compliance_checks.report_id         IS '被检查的报告（content/signature 必填；archive 可仅针对任务）；报告删除时级联删除检查记录';
COMMENT ON COLUMN compliance_checks.task_id           IS '被检查的检测任务（archive 归档检查主体）；任务删除时级联删除检查记录';
COMMENT ON COLUMN compliance_checks.check_type        IS '检查类型：content 报告内容必填字段（GC-01，5.2.8.4）/ signature 签名与公章（GC-02，5.2.9）/ archive 归档资料齐全性（GC-03，5.2.10）';
COMMENT ON COLUMN compliance_checks.rule_no           IS '检查依据条款号（5.2.8.4 / 5.2.9 / 5.2.10）';
COMMENT ON COLUMN compliance_checks.checklist_version IS '检查清单版本（archive 类使用，取 archive_checklist_items 配置快照版本或 checked_at 时间戳）';
COMMENT ON COLUMN compliance_checks.passed            IS '检查结论：TRUE 通过 / FALSE 存在问题';
COMMENT ON COLUMN compliance_checks.total_items       IS '检查项总数（archive = 清单项数；content = 必填字段数）';
COMMENT ON COLUMN compliance_checks.passed_items      IS '通过的检查项数';
COMMENT ON COLUMN compliance_checks.complete_ratio    IS '齐全率/通过率（0~1，passed_items/total_items）';
COMMENT ON COLUMN compliance_checks.result            IS '检查明细（JSONB，逐项结论）：[{item_code, item_name, required, present, evidence:{material_id, template_id, report_id}, remark}]';
COMMENT ON COLUMN compliance_checks.issues            IS '问题清单（JSONB）：[{field, item_code?, message, severity}]，severity 沿用 error/warning/info';
COMMENT ON COLUMN compliance_checks.checked_by        IS '执行人用户标识（系统自动为 system）';
COMMENT ON COLUMN compliance_checks.checked_at        IS '检查完成时间';
COMMENT ON COLUMN compliance_checks.trace_id          IS '全链路追踪 ID（GC-04 合规报告可据此汇总关联检查）';
COMMENT ON COLUMN compliance_checks.created_at        IS '创建时间';


-- ---------------------------------------------------------------------------
-- 25（P1） annotation_quality_checks 标注质量检查表（AN-04 质量控制）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS annotation_quality_checks (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    check_id           VARCHAR(36)   NOT NULL,
    annotation_task_id VARCHAR(36)   NOT NULL,
    check_type         VARCHAR(32)   NOT NULL,
    method             VARCHAR(32),
    sample_size        INTEGER,
    issue_count        INTEGER,
    kappa              DOUBLE PRECISION,
    agreement_ratio    DOUBLE PRECISION,
    quality_score      DOUBLE PRECISION,
    passed             BOOLEAN,
    result             JSONB         NOT NULL DEFAULT '{}'::jsonb,
    checked_by         VARCHAR(64),
    checked_at         TIMESTAMPTZ,
    trace_id           VARCHAR(64)   NOT NULL,
    created_at         TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_annotation_quality_checks_check_id UNIQUE (check_id),
    CONSTRAINT ck_annotation_quality_checks_check_type CHECK (
        check_type IN ('spec_check', 'consistency_check', 'quality_score')),
    CONSTRAINT ck_annotation_quality_checks_score CHECK (
        quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)),
    CONSTRAINT ck_annotation_quality_checks_kappa CHECK (
        kappa IS NULL OR (kappa >= -1 AND kappa <= 1))
);

CREATE INDEX IF NOT EXISTS idx_annotation_quality_checks_task_id    ON annotation_quality_checks (annotation_task_id);
CREATE INDEX IF NOT EXISTS idx_annotation_quality_checks_type       ON annotation_quality_checks (check_type);
CREATE INDEX IF NOT EXISTS idx_annotation_quality_checks_score      ON annotation_quality_checks (quality_score);
CREATE INDEX IF NOT EXISTS idx_annotation_quality_checks_created_at ON annotation_quality_checks (created_at DESC);

COMMENT ON TABLE annotation_quality_checks IS '标注质量检查记录（AN-04）：规范检查（spec_check）、一致性验证（consistency_check，多标注员/人机交叉 Kappa）、综合质量评分（quality_score）；评分权威数据在本表，annotations.confidence 为单条标注粒度评分，二者互补';
COMMENT ON COLUMN annotation_quality_checks.check_id           IS '检查记录唯一标识（UUID）';
COMMENT ON COLUMN annotation_quality_checks.annotation_task_id IS '被检查的标注任务；标注任务删除时级联删除检查记录';
COMMENT ON COLUMN annotation_quality_checks.check_type         IS '检查类型：spec_check 标注规范检查（标签枚举/必填属性/几何合法性）/ consistency_check 一致性验证（标注员间或人机一致性）/ quality_score 综合质量评分（汇总前两项 + 置信度分布）';
COMMENT ON COLUMN annotation_quality_checks.method             IS '检查方法：rule_engine 规则引擎 / cohen_kappa / fleiss_kappa / cross_annotation 交叉标注 / llm_review LLM 抽检 / weighted_summary 加权汇总';
COMMENT ON COLUMN annotation_quality_checks.sample_size        IS '抽样/参与计算的标注条数';
COMMENT ON COLUMN annotation_quality_checks.issue_count        IS '发现的问题条数（规范违规项 + 不一致项）';
COMMENT ON COLUMN annotation_quality_checks.kappa              IS '一致性系数（Cohen/Fleiss Kappa，-1~1，通常 ≥0.8 判定一致性好）';
COMMENT ON COLUMN annotation_quality_checks.agreement_ratio    IS '一致率（0~1，一致条数/抽样条数）';
COMMENT ON COLUMN annotation_quality_checks.quality_score      IS '标注任务综合质量评分（0~1）；低于阈值（默认 0.85）建议返工，与置信度分级审核阈值保持同一口径';
COMMENT ON COLUMN annotation_quality_checks.passed             IS '是否通过质量控制（依据阈值判定）';
COMMENT ON COLUMN annotation_quality_checks.result             IS '检查明细（JSONB）：违规项清单、不一致标注对（annotation_id 对）、各标注员得分、建议处理（返工/复训/抽检比例）';
COMMENT ON COLUMN annotation_quality_checks.checked_by         IS '执行人用户标识（自动为 system）';
COMMENT ON COLUMN annotation_quality_checks.checked_at         IS '检查完成时间';
COMMENT ON COLUMN annotation_quality_checks.trace_id           IS '全链路追踪 ID';
COMMENT ON COLUMN annotation_quality_checks.created_at         IS '创建时间';


-- ---------------------------------------------------------------------------
-- 26（P1） audit_feedbacks 审核反馈表（CF-04 反馈收集 / 错误标注 / 优化建议）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_feedbacks (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    feedback_id       VARCHAR(36)   NOT NULL,
    result_id         VARCHAR(36),
    task_id           VARCHAR(36),
    audit_log_id      VARCHAR(36),
    feedback_type     VARCHAR(16)   NOT NULL,
    error_field       VARCHAR(128),
    error_severity    VARCHAR(16)   NOT NULL DEFAULT 'error',
    original_value    JSONB,
    corrected_value   JSONB,
    error_tags        JSONB         NOT NULL DEFAULT '[]'::jsonb,
    feedback_comment  TEXT,
    optimization_suggestion TEXT,
    status            VARCHAR(16)   NOT NULL DEFAULT 'open',
    reviewer_id       VARCHAR(64),
    handled_by        VARCHAR(64),
    handled_at        TIMESTAMPTZ,
    trace_id          VARCHAR(64)   NOT NULL,
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_audit_feedbacks_feedback_id UNIQUE (feedback_id),
    CONSTRAINT ck_audit_feedbacks_type CHECK (
        feedback_type IN ('field_error', 'missing_content', 'format_error', 'logic_error',
                          'data_error', 'knowledge_error', 'suggestion', 'other')),
    CONSTRAINT ck_audit_feedbacks_severity CHECK (
        error_severity IN ('error', 'warning', 'info')),
    CONSTRAINT ck_audit_feedbacks_status CHECK (
        status IN ('open', 'applied', 'dismissed'))
);

CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_result_id  ON audit_feedbacks (result_id);
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_task_id    ON audit_feedbacks (task_id);
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_type       ON audit_feedbacks (feedback_type);
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_status     ON audit_feedbacks (status);
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_created_at ON audit_feedbacks (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_feedbacks_trace_id   ON audit_feedbacks (trace_id);

COMMENT ON TABLE audit_feedbacks IS '审核反馈表（CF-04）：人工审核（G3）与复核过程中收集的错误标注、修正值与优化建议，是 CF-05 模型优化（反馈数据分析、提示词调优、训练集导出）的原始数据源；ai_results.review_comment 仅存一句话意见，结构化错误明细在本表';
COMMENT ON COLUMN audit_feedbacks.feedback_id            IS '反馈唯一标识（UUID），API 路径参数 {feedback_id}';
COMMENT ON COLUMN audit_feedbacks.result_id              IS '被反馈的 AI 结果（ai_results.result_id）；结果删除时置空以保留反馈语料（供模型优化）';
COMMENT ON COLUMN audit_feedbacks.task_id                IS '关联检测任务；任务删除时置空';
COMMENT ON COLUMN audit_feedbacks.audit_log_id           IS '来源审核日志（audit_logs.audit_id，可空：反馈可独立于审核动作提交）';
COMMENT ON COLUMN audit_feedbacks.feedback_type          IS '反馈类型：field_error 字段值错误 / missing_content 内容缺失 / format_error 格式或结构不符（含模板一致性偏差）/ logic_error 逻辑或推理错误 / data_error 数据引用错误（取自错误资料片段）/ knowledge_error 标准条文引用错误 / suggestion 优化建议（无错误）/ other';
COMMENT ON COLUMN audit_feedbacks.error_field            IS '出错的模板字段路径（与 schema_json 字段名一致，如 results.0.concentration）';
COMMENT ON COLUMN audit_feedbacks.error_severity         IS '错误严重级别：error 必须修复 / warning 建议修复 / info 提示（与 custom_rules.severity 同枚举）';
COMMENT ON COLUMN audit_feedbacks.original_value         IS 'AI 原始输出值（JSONB，训练对比样本的正例来源）';
COMMENT ON COLUMN audit_feedbacks.corrected_value        IS '人工修正后正确值（JSONB，与 G3 corrected_data 同源，负例/标注对来源）';
COMMENT ON COLUMN audit_feedbacks.error_tags             IS '错误标签数组（JSONB，多维归因，如 ["unit_wrong","standard_outdated","ocr_noise"]），供 CF-05 统计分析';
COMMENT ON COLUMN audit_feedbacks.feedback_comment       IS '反馈说明（与 ai_results.review_comment 区分：后者为一句话审核意见，本字段为结构化反馈的文字补充）';
COMMENT ON COLUMN audit_feedbacks.optimization_suggestion IS '模型优化建议（如「采样方法匹配提示词需补充 GBZ/T 300 表格映射」），可被 CF-05 任务引用';
COMMENT ON COLUMN audit_feedbacks.status                 IS '处理状态：open 待处理 → applied 已采纳（已转化为优化项/提示词迭代）/ dismissed 已驳回（不采纳）';
COMMENT ON COLUMN audit_feedbacks.reviewer_id            IS '反馈提交人（审核人）用户标识';
COMMENT ON COLUMN audit_feedbacks.handled_by             IS '反馈处理人用户标识（架构师/算法侧）';
COMMENT ON COLUMN audit_feedbacks.handled_at             IS '反馈处理时间';
COMMENT ON COLUMN audit_feedbacks.trace_id               IS '全链路追踪 ID（与 ai_results / audit_logs 同源联查）';
COMMENT ON COLUMN audit_feedbacks.created_at             IS '创建时间';
COMMENT ON COLUMN audit_feedbacks.updated_at             IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 27（P1） model_optimization_tasks 模型优化任务表（CF-05）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_optimization_tasks (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    optimization_id   VARCHAR(36)   NOT NULL,
    title             VARCHAR(256)  NOT NULL,
    optimization_type VARCHAR(32)   NOT NULL,
    status            VARCHAR(16)   NOT NULL DEFAULT 'pending',
    trigger_type      VARCHAR(32)   NOT NULL DEFAULT 'manual',
    feedback_from     TIMESTAMPTZ,
    feedback_to       TIMESTAMPTZ,
    feedback_count    INTEGER       NOT NULL DEFAULT 0,
    source_stats      JSONB         NOT NULL DEFAULT '{}'::jsonb,
    dataset_path      VARCHAR(1024),
    dataset_size      INTEGER,
    baseline_metrics  JSONB         NOT NULL DEFAULT '{}'::jsonb,
    result_metrics    JSONB         NOT NULL DEFAULT '{}'::jsonb,
    conclusion        TEXT,
    started_at        TIMESTAMPTZ,
    completed_at      TIMESTAMPTZ,
    created_by        VARCHAR(64),
    trace_id          VARCHAR(64)   NOT NULL,
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_model_optimization_tasks_optimization_id UNIQUE (optimization_id),
    CONSTRAINT ck_model_optimization_tasks_type CHECK (
        optimization_type IN ('feedback_analysis', 'dataset_export', 'prompt_tuning',
                              'retrain', 'evaluation', 'other')),
    CONSTRAINT ck_model_optimization_tasks_status CHECK (
        status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    CONSTRAINT ck_model_optimization_tasks_trigger CHECK (
        trigger_type IN ('manual', 'scheduled', 'feedback_threshold', 'api'))
);

CREATE INDEX IF NOT EXISTS idx_model_optimization_tasks_status ON model_optimization_tasks (status);
CREATE INDEX IF NOT EXISTS idx_model_optimization_tasks_type   ON model_optimization_tasks (optimization_type);
CREATE INDEX IF NOT EXISTS idx_model_optimization_tasks_created_at ON model_optimization_tasks (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_model_optimization_tasks_trace_id   ON model_optimization_tasks (trace_id);

COMMENT ON TABLE model_optimization_tasks IS '模型优化任务表（CF-05）：「模型再训练」在本系统落地为管理流程 —— 反馈数据分析 + 训练数据集导出 + 提示词/数据集/模型版本登记，不做真实在线训练；任务执行结果以新版本记录写入 model_versions';
COMMENT ON COLUMN model_optimization_tasks.optimization_id   IS '优化任务唯一标识（UUID），API 路径参数 {optimization_id}';
COMMENT ON COLUMN model_optimization_tasks.title             IS '任务标题（如「2026-08 采样方法匹配错误专项分析」）';
COMMENT ON COLUMN model_optimization_tasks.optimization_type IS '优化类型：feedback_analysis 反馈数据分析（统计报告）/ dataset_export 训练数据集导出（JSONL）/ prompt_tuning 提示词调优（产出 prompt_versions 新版本）/ retrain 再训练登记（离线训练任务记录与产物登记，不在本系统在线执行）/ evaluation 优化效果评估 / other';
COMMENT ON COLUMN model_optimization_tasks.status            IS '任务状态机：pending 待执行 → running 执行中 → completed 已完成 / failed 失败 / cancelled 已取消';
COMMENT ON COLUMN model_optimization_tasks.trigger_type      IS '触发方式：manual 人工 / scheduled 定时 / feedback_threshold 反馈量达到阈值自动触发 / api 接口调用';
COMMENT ON COLUMN model_optimization_tasks.feedback_from     IS '纳入分析的反馈起始时间（audit_feedbacks.created_at 过滤下界）';
COMMENT ON COLUMN model_optimization_tasks.feedback_to       IS '纳入分析的反馈截止时间';
COMMENT ON COLUMN model_optimization_tasks.feedback_count    IS '纳入分析的反馈条数';
COMMENT ON COLUMN model_optimization_tasks.source_stats      IS '反馈数据分析结论（JSONB）：按 feedback_type/error_tags/error_field/模板维度聚合的错误分布、Top 问题清单、建议优化项与优先级';
COMMENT ON COLUMN model_optimization_tasks.dataset_path      IS '导出的训练数据集文件路径（JSONL；包含样本数与字段说明见 model_versions.dataset_manifest）';
COMMENT ON COLUMN model_optimization_tasks.dataset_size      IS '数据集样本条数';
COMMENT ON COLUMN model_optimization_tasks.baseline_metrics  IS '优化前基线指标（JSONB）：如 平均置信度、错误率、模板一致率、人工审核占比';
COMMENT ON COLUMN model_optimization_tasks.result_metrics    IS '优化后指标（JSONB，同 baseline_metrics 口径，用于前后对比）';
COMMENT ON COLUMN model_optimization_tasks.conclusion        IS '优化结论与下一步建议';
COMMENT ON COLUMN model_optimization_tasks.started_at        IS '开始执行时间';
COMMENT ON COLUMN model_optimization_tasks.completed_at      IS '完成时间';
COMMENT ON COLUMN model_optimization_tasks.created_by        IS '创建人用户标识';
COMMENT ON COLUMN model_optimization_tasks.trace_id          IS '全链路追踪 ID';
COMMENT ON COLUMN model_optimization_tasks.created_at        IS '创建时间';
COMMENT ON COLUMN model_optimization_tasks.updated_at        IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 28（P1） model_versions 模型/优化版本记录表（CF-05 版本管理）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_versions (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_version_id VARCHAR(36)   NOT NULL,
    optimization_id  VARCHAR(36),
    version_type     VARCHAR(16)   NOT NULL,
    target           VARCHAR(128)  NOT NULL,
    version          VARCHAR(20)   NOT NULL,
    changelog        VARCHAR(512),
    metrics          JSONB         NOT NULL DEFAULT '{}'::jsonb,
    artifact_path    VARCHAR(1024),
    dataset_manifest JSONB         NOT NULL DEFAULT '{}'::jsonb,
    is_active        BOOLEAN       NOT NULL DEFAULT FALSE,
    created_by       VARCHAR(64),
    created_at       TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_model_versions_model_version_id UNIQUE (model_version_id),
    CONSTRAINT uq_model_versions_target_version UNIQUE (version_type, target, version),
    CONSTRAINT ck_model_versions_type CHECK (
        version_type IN ('prompt', 'dataset', 'model'))
);

CREATE INDEX IF NOT EXISTS idx_model_versions_optimization_id ON model_versions (optimization_id);
CREATE INDEX IF NOT EXISTS idx_model_versions_target          ON model_versions (target);
CREATE INDEX IF NOT EXISTS idx_model_versions_is_active       ON model_versions (is_active);
CREATE INDEX IF NOT EXISTS idx_model_versions_created_at      ON model_versions (created_at DESC);

COMMENT ON TABLE model_versions IS '模型优化版本记录表（CF-05 版本管理）：按对象（提示词 / 数据集 / 模型）登记版本号 主.次.修订；提示词类版本与 prompt_versions 联动（target = prompt_id 时以 prompt_versions 为权威，本表记录其优化上下文与效果指标），同一对象仅一条 is_active=TRUE 表示当前生效';
COMMENT ON COLUMN model_versions.model_version_id IS '版本记录唯一标识（UUID），API 路径参数 {model_version_id}';
COMMENT ON COLUMN model_versions.optimization_id  IS '来源优化任务（model_optimization_tasks.optimization_id）；任务删除时级联删除版本记录';
COMMENT ON COLUMN model_versions.version_type     IS '版本对象类型：prompt 提示词 / dataset 训练数据集 / model 模型';
COMMENT ON COLUMN model_versions.target           IS '版本对象标识（prompt_id / 数据集名称 / 模型名），参与唯一键';
COMMENT ON COLUMN model_versions.version          IS '版本号 主.次.修订（如 v1.2.0）；UNIQUE(version_type, target, version)';
COMMENT ON COLUMN model_versions.changelog        IS '版本变更说明（优化动因、纳入的反馈范围）';
COMMENT ON COLUMN model_versions.metrics          IS '该版本效果指标（JSONB）：平均置信度、错误率、抽样准确率、人工审核占比等';
COMMENT ON COLUMN model_versions.artifact_path    IS '产物路径（数据集文件 / 模型文件 / 提示词导出包）';
COMMENT ON COLUMN model_versions.dataset_manifest IS '数据集清单（JSONB）：样本数、来源（annotations / audit_feedbacks.corrected_value）、字段说明、抽样比例、脱敏声明';
COMMENT ON COLUMN model_versions.is_active        IS '是否当前生效版本（同一 version_type + target 仅一条为 TRUE，激活/回滚时迁移）';
COMMENT ON COLUMN model_versions.created_by       IS '创建人用户标识';
COMMENT ON COLUMN model_versions.created_at       IS '创建时间';


-- ---------------------------------------------------------------------------
-- 29（P1） org_credentials 机构资质表（SP-01 资质核验）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS org_credentials (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    credential_id       VARCHAR(36)   NOT NULL,
    org_name            VARCHAR(256)  NOT NULL,
    org_code            VARCHAR(32),
    qualification_no    VARCHAR(64),
    qualification_level VARCHAR(16),
    business_scope      JSONB         NOT NULL DEFAULT '[]'::jsonb,
    issued_by           VARCHAR(256),
    issue_date          DATE,
    expiry_date         DATE,
    legal_rep           VARCHAR(64),
    verify_status       VARCHAR(16)   NOT NULL DEFAULT 'pending',
    verified_at         TIMESTAMPTZ,
    verify_result       JSONB         NOT NULL DEFAULT '{}'::jsonb,
    cert_file_path      VARCHAR(1024),
    remark              VARCHAR(512),
    created_by          VARCHAR(64),
    created_at          TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_org_credentials_credential_id UNIQUE (credential_id),
    CONSTRAINT ck_org_credentials_level CHECK (
        qualification_level IS NULL OR
        qualification_level IN ('grade_a', 'grade_b', 'grade_c', 'other')),
    CONSTRAINT ck_org_credentials_verify_status CHECK (
        verify_status IN ('pending', 'verified', 'failed', 'expired'))
);

CREATE INDEX IF NOT EXISTS idx_org_credentials_org_name    ON org_credentials (org_name);
CREATE INDEX IF NOT EXISTS idx_org_credentials_org_code    ON org_credentials (org_code);
CREATE INDEX IF NOT EXISTS idx_org_credentials_verify      ON org_credentials (verify_status);
CREATE INDEX IF NOT EXISTS idx_org_credentials_expiry      ON org_credentials (expiry_date);

COMMENT ON TABLE org_credentials IS '职业卫生技术服务机构资质表（SP-01 资质核验）：登记资质认可证书并核验合法性与有效期，为报告签发、服务记录归档（SP-03）提供资质合规前提；核验结果（含依据与结论）落 verify_result';
COMMENT ON COLUMN org_credentials.credential_id       IS '机构资质唯一标识（UUID），API 路径参数 {credential_id}';
COMMENT ON COLUMN org_credentials.org_name            IS '机构名称（与资质证书一致）';
COMMENT ON COLUMN org_credentials.org_code            IS '统一社会信用代码';
COMMENT ON COLUMN org_credentials.qualification_no    IS '资质认可证书编号';
COMMENT ON COLUMN org_credentials.qualification_level IS '资质级别：grade_a 甲级 / grade_b 乙级 / grade_c 丙级 / other（现行资质认可不分级别时填 other）';
COMMENT ON COLUMN org_credentials.business_scope      IS '业务范围（JSONB 数组，如 ["定期检测","现状评价","建设项目职业病危害评价"]），用于 SP-01 核验服务是否超范围';
COMMENT ON COLUMN org_credentials.issued_by           IS '发证/认可机关';
COMMENT ON COLUMN org_credentials.issue_date          IS '发证日期';
COMMENT ON COLUMN org_credentials.expiry_date         IS '证书有效期至（到期预警：默认提前 60 天提示）';
COMMENT ON COLUMN org_credentials.legal_rep           IS '法定代表人';
COMMENT ON COLUMN org_credentials.verify_status       IS '核验状态机：pending 待核验 → verified 核验通过 / failed 核验不通过 / expired 已过期';
COMMENT ON COLUMN org_credentials.verified_at         IS '最近核验时间';
COMMENT ON COLUMN org_credentials.verify_result       IS '核验结论（JSONB）：{passed, checked_items:[{item, passed, evidence}], fail_reason, source}；无外部核验数据源时记录人工核验依据（不引入外部依赖）';
COMMENT ON COLUMN org_credentials.cert_file_path      IS '资质证书扫描件存储路径';
COMMENT ON COLUMN org_credentials.remark              IS '备注';
COMMENT ON COLUMN org_credentials.created_by          IS '创建人用户标识';
COMMENT ON COLUMN org_credentials.created_at          IS '创建时间';
COMMENT ON COLUMN org_credentials.updated_at          IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 30（P1） personnel_credentials 人员资质表（SP-02 人员资质管理）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS personnel_credentials (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    person_id         VARCHAR(36)   NOT NULL,
    org_credential_id VARCHAR(36),
    person_name       VARCHAR(64)   NOT NULL,
    id_card_masked    VARCHAR(32),
    person_type       VARCHAR(32)   NOT NULL,
    cert_name         VARCHAR(128),
    cert_no           VARCHAR(64),
    cert_level        VARCHAR(64),
    specialty         VARCHAR(128),
    issue_date        DATE,
    expiry_date       DATE,
    cert_status       VARCHAR(16)   NOT NULL DEFAULT 'valid',
    verify_status     VARCHAR(16)   NOT NULL DEFAULT 'pending',
    verified_at       TIMESTAMPTZ,
    verify_result     JSONB         NOT NULL DEFAULT '{}'::jsonb,
    cert_file_path    VARCHAR(1024),
    remark            VARCHAR(512),
    created_by        VARCHAR(64),
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_personnel_credentials_person_id UNIQUE (person_id),
    CONSTRAINT uq_personnel_credentials_cert UNIQUE (cert_no),
    CONSTRAINT ck_personnel_credentials_person_type CHECK (
        person_type IN ('sampler', 'analyst', 'authorized_signer', 'tech_leader',
                        'quality_manager', 'reviewer', 'other')),
    CONSTRAINT ck_personnel_credentials_cert_status CHECK (
        cert_status IN ('valid', 'expiring', 'expired', 'invalid')),
    CONSTRAINT ck_personnel_credentials_verify_status CHECK (
        verify_status IN ('pending', 'verified', 'failed', 'expired'))
);

CREATE INDEX IF NOT EXISTS idx_personnel_credentials_org_id      ON personnel_credentials (org_credential_id);
CREATE INDEX IF NOT EXISTS idx_personnel_credentials_person_type ON personnel_credentials (person_type);
CREATE INDEX IF NOT EXISTS idx_personnel_credentials_cert_status ON personnel_credentials (cert_status);
CREATE INDEX IF NOT EXISTS idx_personnel_credentials_expiry      ON personnel_credentials (expiry_date);
CREATE INDEX IF NOT EXISTS idx_personnel_credentials_name        ON personnel_credentials (person_name);

COMMENT ON TABLE personnel_credentials IS '人员资质表（SP-02）：管理采样人员、检测分析人员、授权签字人、技术负责人、质量负责人、报告审核人的资格证书与有效期；满足 GBZ 331—2024 对技术人员能力与授权的要求；身份证号仅存脱敏值（质量红线：敏感信息不得明文入库/入日志）';
COMMENT ON COLUMN personnel_credentials.person_id         IS '人员资质唯一标识（UUID），API 路径参数 {person_id}';
COMMENT ON COLUMN personnel_credentials.org_credential_id IS '所属机构资质；机构资质删除时级联删除其人员资质';
COMMENT ON COLUMN personnel_credentials.person_name       IS '人员姓名';
COMMENT ON COLUMN personnel_credentials.id_card_masked    IS '身份证号（脱敏存储，如 110***********1234；仅用于身份核对展示，不存明文）';
COMMENT ON COLUMN personnel_credentials.person_type       IS '人员类别：sampler 采样人员 / analyst 检测分析人员 / authorized_signer 授权签字人 / tech_leader 技术负责人 / quality_manager 质量负责人 / reviewer 报告审核人 / other';
COMMENT ON COLUMN personnel_credentials.cert_name         IS '资格证书名称（如 职业卫生技术服务人员培训合格证、检验检测能力证书）';
COMMENT ON COLUMN personnel_credentials.cert_no           IS '证书编号（唯一，防一证多挂）';
COMMENT ON COLUMN personnel_credentials.cert_level        IS '职称/等级（如 高级工程师、中级）';
COMMENT ON COLUMN personnel_credentials.specialty         IS '专业方向（如 卫生工程、分析化学、职业卫生评价）';
COMMENT ON COLUMN personnel_credentials.issue_date        IS '证书发证日期';
COMMENT ON COLUMN personnel_credentials.expiry_date       IS '证书有效期至（到期预警：默认提前 60 天提示）';
COMMENT ON COLUMN personnel_credentials.cert_status       IS '证书状态：valid 有效 → expiring 即将到期 / expired 已过期 / invalid 已吊销或注销';
COMMENT ON COLUMN personnel_credentials.verify_status     IS '核验状态机：pending 待核验 → verified 核验通过 / failed 核验不通过 / expired 已过期（同 org_credentials）';
COMMENT ON COLUMN personnel_credentials.verified_at       IS '最近核验时间';
COMMENT ON COLUMN personnel_credentials.verify_result     IS '核验结论（JSONB）：{passed, checked_items, fail_reason, source}';
COMMENT ON COLUMN personnel_credentials.cert_file_path    IS '证书扫描件存储路径';
COMMENT ON COLUMN personnel_credentials.remark            IS '备注（如 可独立开展的项目范围）';
COMMENT ON COLUMN personnel_credentials.created_by        IS '创建人用户标识';
COMMENT ON COLUMN personnel_credentials.created_at        IS '创建时间';
COMMENT ON COLUMN personnel_credentials.updated_at        IS '更新时间（由 ORM onupdate 维护）';


-- ---------------------------------------------------------------------------
-- 31（P1） service_records 技术服务记录归档表（SP-03 服务记录归档）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS service_records (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id         VARCHAR(36)   NOT NULL,
    service_no        VARCHAR(64)   NOT NULL,
    task_id           VARCHAR(36),
    org_credential_id VARCHAR(36),
    service_type      VARCHAR(16)   NOT NULL DEFAULT 'commission',
    client_name       VARCHAR(256)  NOT NULL,
    service_date      DATE,
    report_issued_at  TIMESTAMPTZ,
    archive_deadline  DATE,
    archive_status    VARCHAR(32)   NOT NULL DEFAULT 'pending_archiving',
    archived_at       TIMESTAMPTZ,
    archive_location  VARCHAR(256),
    materials_count   INTEGER,
    overdue_days      INTEGER,
    remark            VARCHAR(512),
    trace_id          VARCHAR(64),
    created_by        VARCHAR(64),
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_service_records_record_id UNIQUE (record_id),
    CONSTRAINT uq_service_records_service_no UNIQUE (service_no),
    CONSTRAINT ck_service_records_service_type CHECK (
        service_type IN ('commission', 'periodic', 'evaluation', 'other')),
    CONSTRAINT ck_service_records_archive_status CHECK (
        archive_status IN ('pending_archiving', 'archived', 'overdue'))
);

CREATE INDEX IF NOT EXISTS idx_service_records_task_id      ON service_records (task_id);
CREATE INDEX IF NOT EXISTS idx_service_records_org_id       ON service_records (org_credential_id);
CREATE INDEX IF NOT EXISTS idx_service_records_deadline     ON service_records (archive_deadline);
CREATE INDEX IF NOT EXISTS idx_service_records_arch_status  ON service_records (archive_status);
CREATE INDEX IF NOT EXISTS idx_service_records_client       ON service_records (client_name);
CREATE INDEX IF NOT EXISTS idx_service_records_trace_id     ON service_records (trace_id);

COMMENT ON TABLE service_records IS '技术服务记录归档表（SP-03）：登记技术服务活动与归档完成情况，归档时限要求为报告签发后 20 个工作日（archive_deadline 由服务端按工作日计算写入）；超期自动标记 overdue（定时任务 + 查询时即时计算双保险）';
COMMENT ON COLUMN service_records.record_id         IS '服务记录唯一标识（UUID），API 路径参数 {record_id}';
COMMENT ON COLUMN service_records.service_no        IS '服务记录业务编号（唯一，如 FW202608300001）';
COMMENT ON COLUMN service_records.task_id           IS '关联检测任务；任务删除时置空（法规留痕要求：服务记录不随任务删除）';
COMMENT ON COLUMN service_records.org_credential_id IS '服务提供机构资质；机构资质删除时置空（保留法规留痕）';
COMMENT ON COLUMN service_records.service_type      IS '服务类型：commission 委托检测 / periodic 定期检测 / evaluation 现状评价 / other（与 detection_tasks.detection_type 同枚举）';
COMMENT ON COLUMN service_records.client_name       IS '用人单位（委托方）名称';
COMMENT ON COLUMN service_records.service_date      IS '技术服务日期（现场工作/采样日期）';
COMMENT ON COLUMN service_records.report_issued_at  IS '报告签发日期（归档时限 20 个工作日的起算点）';
COMMENT ON COLUMN service_records.archive_deadline  IS '归档截止日期（服务端按工作日计算：report_issued_at + 20 个工作日，跳过周末与节假日配置）';
COMMENT ON COLUMN service_records.archive_status    IS '归档状态机：pending_archiving 待归档 → archived 已归档 / overdue 已超期（未归档且已过 archive_deadline）';
COMMENT ON COLUMN service_records.archived_at       IS '实际归档完成时间';
COMMENT ON COLUMN service_records.archive_location  IS '档案存放位置（档案盒号/库房位/电子档案路径）';
COMMENT ON COLUMN service_records.materials_count   IS '归档资料份数（与 GC-03 归档检查结果联动）';
COMMENT ON COLUMN service_records.overdue_days      IS '超期天数（快照值，archived_at 晚于 archive_deadline 时计算写入）';
COMMENT ON COLUMN service_records.trace_id          IS '全链路追踪 ID（可空：T13 登记时写入，贯穿归档登记/逾期扫描链路）';
COMMENT ON COLUMN service_records.remark            IS '备注';
COMMENT ON COLUMN service_records.created_by        IS '创建人用户标识';
COMMENT ON COLUMN service_records.created_at        IS '创建时间';
COMMENT ON COLUMN service_records.updated_at        IS '更新时间（由 ORM onupdate 维护）';


-- =============================================================================
-- 第四部分（续）：语义坐标系与上下文记忆管理（智能体架构对齐阶段 2，32~37 表）
-- -----------------------------------------------------------------------------
--   语义坐标系（业务语义仓库）：领域术语 / 表单场景用途 / 字段填写规则 / 表单关联；
--   上下文记忆（用户上下文记忆）：跨会话交互摘要 / 当前任务状态。
--   运行时只消费 status='confirmed' 条目；draft 仅供维护界面预览；disabled 不可见。
-- =============================================================================

-- 32/37 semantic_terms 领域语义条目表
CREATE TABLE IF NOT EXISTS semantic_terms (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term_id     VARCHAR(36)   NOT NULL,
    domain      VARCHAR(32)   NOT NULL,
    term        VARCHAR(128)  NOT NULL,
    aliases     JSONB         NOT NULL DEFAULT '[]',
    definition  TEXT          NOT NULL,
    usage_note  TEXT,
    status      VARCHAR(16)   NOT NULL DEFAULT 'draft',
    match_count INTEGER       NOT NULL DEFAULT 0,
    embedded_at TIMESTAMPTZ,
    created_by  VARCHAR(64),
    created_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_semantic_terms_domain_term UNIQUE (domain, term),
    CONSTRAINT ck_semantic_terms_domain CHECK (
        domain IN ('occupational_hygiene', 'atmospheric_env', 'general')),
    CONSTRAINT ck_semantic_terms_status CHECK (
        status IN ('draft', 'confirmed', 'disabled'))
);

CREATE INDEX IF NOT EXISTS idx_semantic_terms_domain ON semantic_terms (domain);
CREATE INDEX IF NOT EXISTS idx_semantic_terms_status ON semantic_terms (status);

COMMENT ON TABLE semantic_terms IS '领域语义条目表（语义坐标系）：职业卫生/大气环境检测专业术语的语义解析（术语、别名、定义、用途说明）；确认后嵌入向量知识库 sem_coord_terms 集合，运行时注入抽取提示词';
COMMENT ON COLUMN semantic_terms.term_id     IS '语义条目唯一标识（UUID），API 路径参数 {term_id}';
COMMENT ON COLUMN semantic_terms.domain      IS '业务域：occupational_hygiene 职业卫生 / atmospheric_env 大气环境 / general 通用';
COMMENT ON COLUMN semantic_terms.term        IS '术语原文（domain 内唯一）';
COMMENT ON COLUMN semantic_terms.aliases     IS '术语别名清单（JSON 数组，如 呼尘→[呼吸性粉尘]），参与提示词语义解析';
COMMENT ON COLUMN semantic_terms.definition  IS '术语定义/语义说明（维护确认后注入 LLM 抽取上下文）';
COMMENT ON COLUMN semantic_terms.usage_note  IS '用途说明（填写场景、注意事项）';
COMMENT ON COLUMN semantic_terms.status      IS '状态：draft 草稿 / confirmed 已确认（运行时唯一可见态）/ disabled 已停用';
COMMENT ON COLUMN semantic_terms.match_count IS '语义命中统计（运行时命中次数累计，可观测热度）';
COMMENT ON COLUMN semantic_terms.embedded_at IS '最近嵌入向量知识库时间；内容更新后置空待重嵌';
COMMENT ON COLUMN semantic_terms.created_by  IS '创建人用户标识';
COMMENT ON COLUMN semantic_terms.created_at  IS '创建时间';
COMMENT ON COLUMN semantic_terms.updated_at  IS '更新时间（由 ORM onupdate 维护）';

-- 33/37 semantic_form_profiles 模板表单语义表
CREATE TABLE IF NOT EXISTS semantic_form_profiles (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    profile_id  VARCHAR(36)   NOT NULL,
    template_id VARCHAR(36)   NOT NULL,
    scenario    TEXT          NOT NULL,
    purpose     TEXT          NOT NULL,
    keywords    JSONB         NOT NULL DEFAULT '[]',
    status      VARCHAR(16)   NOT NULL DEFAULT 'draft',
    embedded_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_semantic_form_profiles_template UNIQUE (template_id),
    CONSTRAINT ck_semantic_form_profiles_status CHECK (
        status IN ('draft', 'confirmed', 'disabled'))
);

CREATE INDEX IF NOT EXISTS idx_semantic_form_profiles_status ON semantic_form_profiles (status);

COMMENT ON TABLE semantic_form_profiles IS '模板表单语义表（语义坐标系）：维护每张模板表单的业务场景（scenario）与用途（purpose），填报时注入 LLM 抽取提示词使模型理解整表语境';
COMMENT ON COLUMN semantic_form_profiles.profile_id  IS '表单语义唯一标识（UUID）';
COMMENT ON COLUMN semantic_form_profiles.template_id IS '关联模板；模板删除时级联删除';
COMMENT ON COLUMN semantic_form_profiles.scenario    IS '业务场景描述（该表在 GBZ 331 流程中的位置与数据来源）';
COMMENT ON COLUMN semantic_form_profiles.purpose     IS '表单用途描述（填这张表为了什么、值用于后续哪些环节）';
COMMENT ON COLUMN semantic_form_profiles.keywords    IS '检索关键词清单（JSON 数组，嵌入与语义检索用）';
COMMENT ON COLUMN semantic_form_profiles.status      IS '状态：draft / confirmed / disabled（运行时只消费 confirmed）';
COMMENT ON COLUMN semantic_form_profiles.embedded_at IS '最近嵌入向量知识库时间';
COMMENT ON COLUMN semantic_form_profiles.created_at  IS '创建时间';
COMMENT ON COLUMN semantic_form_profiles.updated_at  IS '更新时间（由 ORM onupdate 维护）';

-- 34/37 semantic_field_rules 模板字段填写规则表
CREATE TABLE IF NOT EXISTS semantic_field_rules (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule_id     VARCHAR(36)   NOT NULL,
    template_id VARCHAR(36)   NOT NULL,
    field_key   VARCHAR(128)  NOT NULL,
    field_label VARCHAR(256)  NOT NULL,
    rule_text   TEXT          NOT NULL,
    examples    TEXT,
    unit        VARCHAR(64),
    match_terms JSONB         NOT NULL DEFAULT '[]',
    status      VARCHAR(16)   NOT NULL DEFAULT 'draft',
    match_count INTEGER       NOT NULL DEFAULT 0,
    embedded_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_semantic_field_rules_template_field UNIQUE (template_id, field_key),
    CONSTRAINT ck_semantic_field_rules_status CHECK (
        status IN ('draft', 'confirmed', 'disabled'))
);

CREATE INDEX IF NOT EXISTS idx_semantic_field_rules_template_id ON semantic_field_rules (template_id);
CREATE INDEX IF NOT EXISTS idx_semantic_field_rules_status      ON semantic_field_rules (status);

COMMENT ON TABLE semantic_field_rules IS '模板字段填写规则表（语义坐标系）：match_terms 额外精确匹配别名命中即直接填写（确定性，置信 1.0）；rule_text/examples/unit 对规则未命中字段扩充 LLM 提示词（语义置信度低于 0.95 阈值转 LLM 填报）';
COMMENT ON COLUMN semantic_field_rules.rule_id     IS '字段规则唯一标识（UUID），API 路径参数 {rule_id}';
COMMENT ON COLUMN semantic_field_rules.template_id IS '关联模板；模板删除时级联删除';
COMMENT ON COLUMN semantic_field_rules.field_key   IS '模板 Schema 字段 key（template_id 内唯一）';
COMMENT ON COLUMN semantic_field_rules.field_label IS '字段展示名（与 Schema label 同步维护）';
COMMENT ON COLUMN semantic_field_rules.rule_text   IS '填写规则说明（格式/来源/口径/禁忌，注入 LLM 抽取上下文）';
COMMENT ON COLUMN semantic_field_rules.examples    IS '填写示例';
COMMENT ON COLUMN semantic_field_rules.unit        IS '单位说明（mg/m3、dB(A) 等）';
COMMENT ON COLUMN semantic_field_rules.match_terms IS '额外精确匹配别名（JSON 数组）：并入字段映射白名单，资料键值精确命中即直接填写';
COMMENT ON COLUMN semantic_field_rules.status      IS '状态：draft / confirmed / disabled（运行时只消费 confirmed）';
COMMENT ON COLUMN semantic_field_rules.match_count IS '直接填写命中统计（运行时累计）';
COMMENT ON COLUMN semantic_field_rules.embedded_at IS '最近嵌入向量知识库时间';
COMMENT ON COLUMN semantic_field_rules.created_at  IS '创建时间';
COMMENT ON COLUMN semantic_field_rules.updated_at  IS '更新时间（由 ORM onupdate 维护）';

-- 35/37 semantic_form_relations 表单关联关系表
CREATE TABLE IF NOT EXISTS semantic_form_relations (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    relation_id    VARCHAR(36)  NOT NULL,
    source_form_no VARCHAR(32)  NOT NULL,
    target_form_no VARCHAR(32)  NOT NULL,
    rel_type       VARCHAR(32)  NOT NULL DEFAULT 'DEPENDS_ON',
    rationale      TEXT,
    status         VARCHAR(16)  NOT NULL DEFAULT 'draft',
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_semantic_form_relations_triple UNIQUE (source_form_no, target_form_no, rel_type),
    CONSTRAINT ck_semantic_form_relations_rel_type CHECK (
        rel_type IN ('DEPENDS_ON', 'SUMMARIZES', 'REFERENCES')),
    CONSTRAINT ck_semantic_form_relations_status CHECK (
        status IN ('draft', 'confirmed', 'disabled'))
);

CREATE INDEX IF NOT EXISTS idx_semantic_form_relations_source ON semantic_form_relations (source_form_no);
CREATE INDEX IF NOT EXISTS idx_semantic_form_relations_target ON semantic_form_relations (target_form_no);
CREATE INDEX IF NOT EXISTS idx_semantic_form_relations_status ON semantic_form_relations (status);

COMMENT ON TABLE semantic_form_relations IS '表单关联关系表（语义坐标系）：用户维护的表单依赖/汇总/引用关系，与 GBZ 331 内置图谱常量合并生效；confirmed 关系 MERGE 进 Neo4j（Form 节点 + RELATES 边）并参与跨表字段复用';
COMMENT ON COLUMN semantic_form_relations.relation_id    IS '关联关系唯一标识（UUID），API 路径参数 {relation_id}';
COMMENT ON COLUMN semantic_form_relations.source_form_no IS '起点表单编号（如 D.1，语义：source 依赖/汇总/引用 target）';
COMMENT ON COLUMN semantic_form_relations.target_form_no IS '终点表单编号（如 C.1）';
COMMENT ON COLUMN semantic_form_relations.rel_type       IS '关系类型：DEPENDS_ON 依赖 / SUMMARIZES 汇总 / REFERENCES 引用';
COMMENT ON COLUMN semantic_form_relations.rationale      IS '业务依据说明（为什么存在该关联）';
COMMENT ON COLUMN semantic_form_relations.status         IS '状态：draft / confirmed / disabled（运行时只消费 confirmed）';
COMMENT ON COLUMN semantic_form_relations.created_at     IS '创建时间';
COMMENT ON COLUMN semantic_form_relations.updated_at     IS '更新时间（由 ORM onupdate 维护）';

-- 36/37 memory_interactions 历史交互记录摘要表
CREATE TABLE IF NOT EXISTS memory_interactions (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    interaction_id  VARCHAR(36)  NOT NULL,
    user_id         VARCHAR(64)  NOT NULL,
    session_id      VARCHAR(36),
    summary         VARCHAR(512) NOT NULL,
    generation_type VARCHAR(32),
    template_ids    JSONB        NOT NULL DEFAULT '[]',
    outcome         VARCHAR(16)  NOT NULL DEFAULT 'success',
    trace_id        VARCHAR(64),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_memory_interactions_outcome CHECK (
        outcome IN ('success', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_memory_interactions_user_id    ON memory_interactions (user_id);
CREATE INDEX IF NOT EXISTS idx_memory_interactions_session_id ON memory_interactions (session_id);
CREATE INDEX IF NOT EXISTS idx_memory_interactions_created_at ON memory_interactions (created_at);

COMMENT ON TABLE memory_interactions IS '历史交互记录摘要表（上下文记忆）：finalize 节点自动写入跨会话交互摘要；observe 阶段回读最近 N 条注入意图识别上下文，保持跨会话连续性';
COMMENT ON COLUMN memory_interactions.interaction_id  IS '交互记录唯一标识（UUID）';
COMMENT ON COLUMN memory_interactions.user_id         IS '用户标识';
COMMENT ON COLUMN memory_interactions.session_id      IS '来源会话（可空：会话删除后摘要保留）';
COMMENT ON COLUMN memory_interactions.summary         IS '交互摘要（确定性生成：意图 + 模板 + 命中/待补字段数 + 置信度）';
COMMENT ON COLUMN memory_interactions.generation_type IS '生成类型（form/report/detection_scheme 等，同 ai_results 枚举）';
COMMENT ON COLUMN memory_interactions.template_ids    IS '涉及模板 ID 清单（JSON 数组）';
COMMENT ON COLUMN memory_interactions.outcome         IS '交互结果：success 成功产出 / failed 失败';
COMMENT ON COLUMN memory_interactions.trace_id        IS '全链路追踪 ID（可回查 llm_api_logs/thinking_records）';
COMMENT ON COLUMN memory_interactions.created_at      IS '创建时间';

-- 37/37 memory_task_states 当前任务状态表
CREATE TABLE IF NOT EXISTS memory_task_states (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_id    VARCHAR(36)  NOT NULL,
    user_id     VARCHAR(64)  NOT NULL,
    scope       VARCHAR(64)  NOT NULL DEFAULT 'chat',
    state_json  JSONB        NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_memory_task_states_user_scope UNIQUE (user_id, scope)
);

CREATE INDEX IF NOT EXISTS idx_memory_task_states_user_id ON memory_task_states (user_id);

COMMENT ON TABLE memory_task_states IS '当前任务状态表（上下文记忆）：按 user_id + scope 维护进行中任务状态（最近模板/待补字段/阶段）；observe 阶段配合「继续填/接着上次」类输入恢复执行上下文';
COMMENT ON COLUMN memory_task_states.state_id   IS '任务状态唯一标识（UUID）';
COMMENT ON COLUMN memory_task_states.user_id    IS '用户标识（与 scope 联合唯一）';
COMMENT ON COLUMN memory_task_states.scope      IS '任务域：检测任务 task_id 或 chat（会话填报默认域）';
COMMENT ON COLUMN memory_task_states.state_json IS '状态载荷（JSON：last_templates/last_session_id/last_generation_type/pending_fields 等）';
COMMENT ON COLUMN memory_task_states.created_at IS '创建时间';
COMMENT ON COLUMN memory_task_states.updated_at IS '更新时间（由 ORM onupdate 维护）';


-- =============================================================================
-- 第五部分：外键约束（统一引用父表「业务唯一键」，与 API 层标识同源）
-- -----------------------------------------------------------------------------
-- 删除策略约定：
--   * 业务主数据（资料/拆分片段）随检测任务级联删除（CASCADE）；
--   * 标注语料、AI 结果、报告、各类日志采用 SET NULL，保留追溯链与训练语料
--    （对应 CF-05 模型优化、日志审计要求）；
--   * 配置类从属数据（校验规则/提示词版本/加载记录/思考记录）随父记录 CASCADE。
-- 注意：ORM 模型（SQLAlchemy ForeignKey）必须与下列约束一一对应；
--       sqlite 集成测试需 PRAGMA foreign_keys=ON 才启用外键（ORM 层处理）。
-- =============================================================================

-- 先删后建，保证脚本可重复执行（幂等）
ALTER TABLE conversations      DROP CONSTRAINT IF EXISTS fk_conversations_template_id;
ALTER TABLE conversations      DROP CONSTRAINT IF EXISTS fk_conversations_task_id;
ALTER TABLE raw_materials      DROP CONSTRAINT IF EXISTS fk_raw_materials_task_id;
ALTER TABLE raw_materials      DROP CONSTRAINT IF EXISTS fk_raw_materials_session_id;
ALTER TABLE split_results      DROP CONSTRAINT IF EXISTS fk_split_results_material_id;
ALTER TABLE annotation_tasks   DROP CONSTRAINT IF EXISTS fk_annotation_tasks_material_id;
ALTER TABLE annotation_tasks   DROP CONSTRAINT IF EXISTS fk_annotation_tasks_task_id;
ALTER TABLE annotations        DROP CONSTRAINT IF EXISTS fk_annotations_task_id;
ALTER TABLE annotations        DROP CONSTRAINT IF EXISTS fk_annotations_material_id;
ALTER TABLE annotations        DROP CONSTRAINT IF EXISTS fk_annotations_annotation_task_id;
ALTER TABLE ai_results         DROP CONSTRAINT IF EXISTS fk_ai_results_task_id;
ALTER TABLE ai_results         DROP CONSTRAINT IF EXISTS fk_ai_results_session_id;
ALTER TABLE ai_results         DROP CONSTRAINT IF EXISTS fk_ai_results_template_id;
ALTER TABLE custom_rules       DROP CONSTRAINT IF EXISTS fk_custom_rules_template_id;
ALTER TABLE semantic_form_profiles DROP CONSTRAINT IF EXISTS fk_semantic_form_profiles_template_id;
ALTER TABLE semantic_field_rules    DROP CONSTRAINT IF EXISTS fk_semantic_field_rules_template_id;
ALTER TABLE user_preferences   DROP CONSTRAINT IF EXISTS fk_user_preferences_default_template_id;
ALTER TABLE prompt_versions    DROP CONSTRAINT IF EXISTS fk_prompt_versions_prompt_id;
ALTER TABLE prompt_loads       DROP CONSTRAINT IF EXISTS fk_prompt_loads_prompt_id;
ALTER TABLE prompt_loads       DROP CONSTRAINT IF EXISTS fk_prompt_loads_version_id;
ALTER TABLE prompt_loads       DROP CONSTRAINT IF EXISTS fk_prompt_loads_session_id;
ALTER TABLE thinking_records   DROP CONSTRAINT IF EXISTS fk_thinking_records_session_id;
ALTER TABLE thinking_records   DROP CONSTRAINT IF EXISTS fk_thinking_records_result_id;
ALTER TABLE audit_logs         DROP CONSTRAINT IF EXISTS fk_audit_logs_result_id;
ALTER TABLE reports            DROP CONSTRAINT IF EXISTS fk_reports_task_id;
ALTER TABLE reports            DROP CONSTRAINT IF EXISTS fk_reports_template_id;
ALTER TABLE reports            DROP CONSTRAINT IF EXISTS fk_reports_result_id;
-- P1 新增表（v1.1）
ALTER TABLE standard_limits          DROP CONSTRAINT IF EXISTS fk_standard_limits_standard_id;
ALTER TABLE template_versions        DROP CONSTRAINT IF EXISTS fk_template_versions_template_id;
ALTER TABLE report_charts            DROP CONSTRAINT IF EXISTS fk_report_charts_report_id;
ALTER TABLE report_charts            DROP CONSTRAINT IF EXISTS fk_report_charts_task_id;
ALTER TABLE compliance_checks        DROP CONSTRAINT IF EXISTS fk_compliance_checks_report_id;
ALTER TABLE compliance_checks        DROP CONSTRAINT IF EXISTS fk_compliance_checks_task_id;
ALTER TABLE annotation_quality_checks DROP CONSTRAINT IF EXISTS fk_annotation_quality_checks_annotation_task_id;
ALTER TABLE audit_feedbacks          DROP CONSTRAINT IF EXISTS fk_audit_feedbacks_result_id;
ALTER TABLE audit_feedbacks          DROP CONSTRAINT IF EXISTS fk_audit_feedbacks_task_id;
ALTER TABLE model_versions           DROP CONSTRAINT IF EXISTS fk_model_versions_optimization_id;
ALTER TABLE personnel_credentials    DROP CONSTRAINT IF EXISTS fk_personnel_credentials_org_credential_id;
ALTER TABLE service_records          DROP CONSTRAINT IF EXISTS fk_service_records_task_id;
ALTER TABLE service_records          DROP CONSTRAINT IF EXISTS fk_service_records_org_credential_id;

ALTER TABLE conversations
    ADD CONSTRAINT fk_conversations_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_conversations_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL;

ALTER TABLE raw_materials
    ADD CONSTRAINT fk_raw_materials_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_raw_materials_session_id FOREIGN KEY (session_id)
        REFERENCES conversations (session_id) ON DELETE SET NULL;

ALTER TABLE split_results
    ADD CONSTRAINT fk_split_results_material_id FOREIGN KEY (material_id)
        REFERENCES raw_materials (material_id) ON DELETE CASCADE;

ALTER TABLE annotation_tasks
    ADD CONSTRAINT fk_annotation_tasks_material_id FOREIGN KEY (material_id)
        REFERENCES raw_materials (material_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_annotation_tasks_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL;

ALTER TABLE annotations
    ADD CONSTRAINT fk_annotations_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_annotations_material_id FOREIGN KEY (material_id)
        REFERENCES raw_materials (material_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_annotations_annotation_task_id FOREIGN KEY (annotation_task_id)
        REFERENCES annotation_tasks (annotation_task_id) ON DELETE SET NULL;

ALTER TABLE ai_results
    ADD CONSTRAINT fk_ai_results_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_ai_results_session_id FOREIGN KEY (session_id)
        REFERENCES conversations (session_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_ai_results_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE SET NULL;

ALTER TABLE custom_rules
    ADD CONSTRAINT fk_custom_rules_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;

-- 语义坐标系（智能体架构对齐阶段 2）：表单语义/字段规则随模板级联删除（配置从属数据）
ALTER TABLE semantic_form_profiles
    ADD CONSTRAINT fk_semantic_form_profiles_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;

ALTER TABLE semantic_field_rules
    ADD CONSTRAINT fk_semantic_field_rules_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;

ALTER TABLE user_preferences
    ADD CONSTRAINT fk_user_preferences_default_template_id FOREIGN KEY (default_template_id)
        REFERENCES templates (template_id) ON DELETE SET NULL;

ALTER TABLE prompt_versions
    ADD CONSTRAINT fk_prompt_versions_prompt_id FOREIGN KEY (prompt_id)
        REFERENCES prompts (prompt_id) ON DELETE CASCADE;

ALTER TABLE prompt_loads
    ADD CONSTRAINT fk_prompt_loads_prompt_id FOREIGN KEY (prompt_id)
        REFERENCES prompts (prompt_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_prompt_loads_version_id FOREIGN KEY (version_id)
        REFERENCES prompt_versions (version_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_prompt_loads_session_id FOREIGN KEY (session_id)
        REFERENCES conversations (session_id) ON DELETE CASCADE;

ALTER TABLE thinking_records
    ADD CONSTRAINT fk_thinking_records_session_id FOREIGN KEY (session_id)
        REFERENCES conversations (session_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_thinking_records_result_id FOREIGN KEY (result_id)
        REFERENCES ai_results (result_id) ON DELETE SET NULL;

ALTER TABLE audit_logs
    ADD CONSTRAINT fk_audit_logs_result_id FOREIGN KEY (result_id)
        REFERENCES ai_results (result_id) ON DELETE SET NULL;

ALTER TABLE reports
    ADD CONSTRAINT fk_reports_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_reports_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_reports_result_id FOREIGN KEY (result_id)
        REFERENCES ai_results (result_id) ON DELETE SET NULL;

-- ------------------------------- P1 新增外键（v1.1） -------------------------------
ALTER TABLE standard_limits
    ADD CONSTRAINT fk_standard_limits_standard_id FOREIGN KEY (standard_id)
        REFERENCES standards (standard_id) ON DELETE SET NULL;

ALTER TABLE template_versions
    ADD CONSTRAINT fk_template_versions_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;

ALTER TABLE report_charts
    ADD CONSTRAINT fk_report_charts_report_id FOREIGN KEY (report_id)
        REFERENCES reports (report_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_report_charts_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE CASCADE;

ALTER TABLE compliance_checks
    ADD CONSTRAINT fk_compliance_checks_report_id FOREIGN KEY (report_id)
        REFERENCES reports (report_id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_compliance_checks_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE CASCADE;

ALTER TABLE annotation_quality_checks
    ADD CONSTRAINT fk_annotation_quality_checks_annotation_task_id FOREIGN KEY (annotation_task_id)
        REFERENCES annotation_tasks (annotation_task_id) ON DELETE CASCADE;

ALTER TABLE audit_feedbacks
    ADD CONSTRAINT fk_audit_feedbacks_result_id FOREIGN KEY (result_id)
        REFERENCES ai_results (result_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_audit_feedbacks_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL;

ALTER TABLE model_versions
    ADD CONSTRAINT fk_model_versions_optimization_id FOREIGN KEY (optimization_id)
        REFERENCES model_optimization_tasks (optimization_id) ON DELETE CASCADE;

ALTER TABLE personnel_credentials
    ADD CONSTRAINT fk_personnel_credentials_org_credential_id FOREIGN KEY (org_credential_id)
        REFERENCES org_credentials (credential_id) ON DELETE CASCADE;

ALTER TABLE service_records
    ADD CONSTRAINT fk_service_records_task_id FOREIGN KEY (task_id)
        REFERENCES detection_tasks (task_id) ON DELETE SET NULL,
    ADD CONSTRAINT fk_service_records_org_credential_id FOREIGN KEY (org_credential_id)
        REFERENCES org_credentials (credential_id) ON DELETE SET NULL;

COMMIT;


-- =============================================================================
-- 附录 A：sqlite 兼容说明（集成测试约定）
-- -----------------------------------------------------------------------------
-- 集成测试使用 sqlite（见 CLAUDE.md「关键决策记录」），本脚本不做任何 sqlite 妥协：
--   1. JSONB  → 由 SQLAlchemy 的 JSON 类型统一映射（PostgreSQL 方言编译为 JSONB，
--      sqlite 方言编译为 JSON 文本），因此本文件的 JSONB 写法无需调整；
--   2. BIGINT GENERATED ALWAYS AS IDENTITY → ORM 主键使用 Integer/BigInteger +
--      Identity()（sqlite 下自动退化为 INTEGER PRIMARY KEY AUTOINCREMENT）；
--   3. TIMESTAMPTZ → ORM 使用 DateTime(timezone=True)，sqlite 存 ISO 字符串；
--   4. CHECK 约束、UNIQUE 约束、普通索引 sqlite 均原生支持；
--   5. 建表以 ORM 元数据（Base.metadata.create_all / Alembic）为准，
--      本脚本作为 PostgreSQL 生产环境的权威 DDL 与 ORM 定义的对照基线，
--      二者若有出入，以本文件 + 需求文档 v6.0 为准并回报架构师修订。
--
-- 附录 B：与角色定义字段清单的差异（均已评审，理由如下）
--   1. detection_tasks 增加 task_id（UUID 业务键）：api-contract.md 的路径参数与
--      表关键字段均使用 task_id，而角色定义只有 task_no；二者并存 —— task_id 作
--      对外标识与外键引用目标，task_no 作展示编号。
--   2. 追溯增强：ai_results 增加 trace_id / session_id / template_id / reviewed_at，
--      thinking_records 增加 trace_id / result_id / step_seq / status，
--      落实「trace_id 贯穿 ai_results / audit_logs / llm_api_logs / thinking_records」
--      与思考过程分步展示（v6.0 第 9.2 节）的强制约束。
--   3. 契约对齐：annotation_tasks 增加 task_id / label_studio_project_id /
--      label_studio_task_id（AN-01 P0）、annotations 增加 annotation_task_id /
--      label_studio_result_id（标注任务与标注数据关联）、audit_logs 增加 operator_id
--      （/api/logs/audit 需按 operator 过滤）、raw_materials 增加 session_id /
--      error_message（会话级上传与 failed 状态排障）、conversations 增加 title
--      （会话列表展示）、templates 增加 file_path / is_active（RT-02 P0 上传与软删除）。
--   4. 锁定语义：prompt_loads 增加 released_at（为空即锁定中），显式表达
--      「加载到会话后锁定，会话期间不变」。
--   5. 新增补充表 reports / standards：P0 契约必需，理由见第三部分头部说明。
--   6. 外键与删除策略：角色定义仅标注 (FK)，未指定 ON DELETE 行为；本脚本在
--      第五部分统一给出（业务主数据 CASCADE，语料/结果/日志 SET NULL，
--      配置从属数据 CASCADE），ORM 模型须一一对应。
--
-- 附录 C：P1 增量（v1.1）设计说明
-- -----------------------------------------------------------------------------
--   1. 「新增表优先」：12 张 P1 表全部为新建，既有 19 表零 ALTER（sqlite 不支持
--      ADD COLUMN IF NOT EXISTS）。唯一存量变更是 ai_results.generation_type 的
--      CHECK 约束扩列（新增 standard_compare，AI-05），存量 PostgreSQL 库执行
--      backend/sql/migrations_p1.sql（DROP CONSTRAINT IF EXISTS + ADD，幂等）；
--      sqlite 集成测试库由 ORM create_all 直接建出新约束，存量 sqlite 文件库建议
--      直接重建（sqlite 无法修改 CHECK）。
--   2. 复用既有表零成本落地的 P1 功能：
--      RO-02 多格式导出 → reports.file_format（P0 已含 docx/xlsx）；
--      GC-04 合规报告   → reports.report_type = compliance_report；
--      AI-06 异常分析   → ai_results.generation_type = data_analysis；
--      RT-03 在线编辑   → PUT /api/templates/{template_id} + template_versions 自动建版。
--   3. 模板版本号口径：templates.version（INTEGER）保持 P0 不变，template_versions
--      以递增整数对齐（UNIQUE(template_id, version)）；「保存即建版本 / 回滚以新版本
--      写回 / is_active 唯一 / 加载锁定」等语义对齐 prompts 三表模式，仅版本号格式不同。
--   4. P1 新增外键删除策略补充：归档检查/合规检查/图表随其检查对象（任务/报告）CASCADE；
--      审核反馈、服务记录采用 SET NULL（法规留痕与训练语料保留）。
--   5. DR-05 对比服务为无状态确定性查表（standard_limits + unit 换算），不落库；
--      AI-05 经 agent chat 落 ai_results（generation_type=standard_compare，含置信度），
--      二者共用 standard_limits 数据源。
--   6. 敏感数据红线：personnel_credentials 仅存脱敏身份证号（id_card_masked），
--      证书扫描件路径不涉及密钥；机构/人员核验无外部数据源时记录人工核验依据。
-- =============================================================================
