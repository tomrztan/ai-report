-- =============================================================================
-- 职业卫生智能管理系统 —— P1 阶段存量库迁移脚本（PostgreSQL 方言）
-- -----------------------------------------------------------------------------
-- 版本      : v1.1（P1/Plan 阶段）
-- 编写角色  : system-architect
-- 适用对象  : 已按 schema.sql v1.0（P0 19 表）建成表结构的**存量** PostgreSQL 库
-- 不适用    : 全新库（直接执行 schema.sql v1.1 即可，无需本脚本）
-- 执行方式  : psql -h <host> -U <user> -d <database> -f backend/sql/migrations_p1.sql
-- 幂等性    : 全部使用 DROP CONSTRAINT IF EXISTS + ADD CONSTRAINT / DROP INDEX IF EXISTS，
--             可重复执行；重复执行时第二次的 ADD 将覆盖第一次的结果，结果一致
--
-- 重要说明
--   * P1 的 12 张新表（standard_limits / template_versions / report_charts /
--     archive_checklist_items / compliance_checks / annotation_quality_checks /
--     audit_feedbacks / model_optimization_tasks / model_versions /
--     org_credentials / personnel_credentials / service_records）**不在**本脚本中：
--     直接执行 schema.sql v1.1 即可（CREATE TABLE IF NOT EXISTS 幂等，已有表跳过）。
--     本脚本只负责「无法用 IF NOT EXISTS 表达的存量变更」。
--   * 全脚本包裹在事务中，任一语句失败整体回滚，不会出现半迁移状态。
--   * 执行前请备份；执行后需重启应用以刷新 SQLAlchemy 元数据缓存。
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 变更 1：ai_results.generation_type CHECK 约束扩列（AI-05 多标准对比评价）
-- -----------------------------------------------------------------------------
-- P0 取值：form / report / detection_scheme / item_recommend / sampling_method /
--          result_evaluation / data_analysis / other
-- P1 新增：standard_compare（多标准对比评价，经 POST /api/agent/chat 落 ai_results）
-- AI-06 异常数据分析沿用 P0 已有的 data_analysis，无需变更。
-- 说明：CREATE TABLE IF NOT EXISTS 不会刷新已存在表的约束，因此存量库必须执行本变更；
--       全新库由 schema.sql v1.1 直接建出新约束（见 ck_ai_results_generation_type）。
-- 数据风险：无。本变更仅放宽取值范围，不修改任何已有行；执行前先校验存量数据
--           均在取值范围内（不在范围内会导致 ADD CONSTRAINT 失败，事务整体回滚）。
-- -----------------------------------------------------------------------------

-- 预检（可选，仅提示不阻断）：列出不在 P1 取值范围内的存量值
DO $$
DECLARE
    bad_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO bad_count FROM ai_results
     WHERE generation_type NOT IN ('form', 'report', 'detection_scheme', 'item_recommend',
                                   'sampling_method', 'result_evaluation', 'data_analysis',
                                   'standard_compare', 'other');
    IF bad_count > 0 THEN
        RAISE WARNING 'ai_results.generation_type 存在 % 行不在 P1 取值范围内，请先人工归一化（建议改为 other）', bad_count;
    END IF;
END $$;

ALTER TABLE ai_results DROP CONSTRAINT IF EXISTS ck_ai_results_generation_type;

ALTER TABLE ai_results
    ADD CONSTRAINT ck_ai_results_generation_type CHECK (
        generation_type IN ('form', 'report', 'detection_scheme', 'item_recommend',
                            'sampling_method', 'result_evaluation', 'data_analysis',
                            'standard_compare', 'other'));

-- -----------------------------------------------------------------------------
-- 变更 2：无需变更项（供评审确认，列为「零改动」清单）
-- -----------------------------------------------------------------------------
--   * reports.file_format  ：P0 CHECK 已含 pdf/docx/xlsx，RO-02 直接可用
--   * reports.report_type  ：P0 CHECK 已含 compliance_report，GC-04 直接可用
--   * standards.standard_system：P0 CHECK 已含 NIOSH/OSHA/ACGIH/EN，DR-05 直接可用
--   * audit_logs.operation ：CF-04 反馈不写 audit_logs（结构化反馈落 audit_feedbacks），
--                            故不扩展 operation 枚举，避免二次存量约束迁移
--   * annotation_tasks / annotations：AN-04 质量评分权威数据落新表
--     annotation_quality_checks，不对既有两表加列
--   * templates            ：RT-04 版本历史落新表 template_versions，templates.version
--                            （INTEGER）语义不变，仅成为「当前生效版本」指针

COMMIT;

-- =============================================================================
-- v1.2 增量：枚举列宽修正（PG 集成验证发现，2026-09-15）
-- -----------------------------------------------------------------------------
-- 背景：以下 VARCHAR(16) 列的 CHECK 枚举值实际长度为 17~18 字符，PG 严格校验
-- 列宽导致 INSERT 报错「value too long for type character varying(16)」；
-- sqlite 不强制 VARCHAR 宽度，故集成测试未暴露。已同步修正 schema.sql 与
-- app/models/p1.py 的列定义为 VARCHAR(32)，存量 PG 库执行以下 ALTER：
-- =============================================================================
BEGIN;

ALTER TABLE annotation_quality_checks
    ALTER COLUMN check_type TYPE VARCHAR(32);
ALTER TABLE model_optimization_tasks
    ALTER COLUMN optimization_type TYPE VARCHAR(32),
    ALTER COLUMN trigger_type TYPE VARCHAR(32);
ALTER TABLE personnel_credentials
    ALTER COLUMN person_type TYPE VARCHAR(32);
ALTER TABLE service_records
    ALTER COLUMN archive_status TYPE VARCHAR(32);

COMMIT;

-- =============================================================================
-- sqlite 兼容性说明（集成测试）
-- -----------------------------------------------------------------------------
-- sqlite 无法修改既有表的 CHECK 约束（不支持 ALTER TABLE ... DROP CONSTRAINT /
-- ADD CONSTRAINT，也不支持 ALTER COLUMN），因此：
--   1. 全新 sqlite 库（集成测试默认行为，conftest 由 ORM Base.metadata.create_all
--      建表）：直接得到 P1 新约束，无需任何处理；
--   2. 存量 sqlite 文件库（如本地调试残留的 .db 文件）：**不支持**在线迁移，
--      建议直接删除后重建；确需保留数据的，按 SQLite 官方 12 步流程
--      （PRAGMA foreign_keys=off → 改名旧表 → 按新定义建表 → 拷贝数据 → 删旧表 →
--      改名 → 建索引 → PRAGMA foreign_keys=on）手工处理，通常没有必要。
-- 本脚本不针对 sqlite 提供等效实现，集成测试请一律使用新建内存/临时文件库。
-- =============================================================================

-- =============================================================================
-- 手工执行说明（生产上线步骤）
-- -----------------------------------------------------------------------------
--   1. 停写或低峰执行；备份目标库（pg_dump -Fc）。
--   2. 执行 schema.sql v1.1（建 12 张 P1 新表 + 索引 + 外键，幂等）。
--   3. 执行本脚本 migrations_p1.sql（刷新 ai_results.generation_type CHECK）。
--   4. 执行 seeds：python -m seeds.runner（新增 P1 种子：GBZ/NIOSH/OSHA/ACGIH/EN
--      限值数据 → standard_limits；GBZ 331—2024 5.2.10 归档清单 → archive_checklist_items）。
--   5. 重启应用，验证：GET /health、POST /api/standards/compare、
--      GET /api/templates/{template_id}/versions（存量模板需先补建 v1 版本快照，
--      见 API契约-P1.md「O2 迁移说明」）。
-- =============================================================================
