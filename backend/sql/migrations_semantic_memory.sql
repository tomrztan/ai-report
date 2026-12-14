-- =============================================================================
-- 语义坐标系与上下文记忆管理（智能体架构对齐阶段 2）—— 存量 PostgreSQL 库幂等迁移
-- 对应 backend/sql/schema.sql 第四部分（续）32~37 表；全新库直接执行 schema.sql 无需本脚本。
-- 用法：psql -h <host> -U <user> -d ai_report -f backend/sql/migrations_semantic_memory.sql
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

-- 外键（先删后建，幂等）：表单语义/字段规则随模板级联删除（配置从属数据）
ALTER TABLE semantic_form_profiles DROP CONSTRAINT IF EXISTS fk_semantic_form_profiles_template_id;
ALTER TABLE semantic_field_rules    DROP CONSTRAINT IF EXISTS fk_semantic_field_rules_template_id;

ALTER TABLE semantic_form_profiles
    ADD CONSTRAINT fk_semantic_form_profiles_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;

ALTER TABLE semantic_field_rules
    ADD CONSTRAINT fk_semantic_field_rules_template_id FOREIGN KEY (template_id)
        REFERENCES templates (template_id) ON DELETE CASCADE;
