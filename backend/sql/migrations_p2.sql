-- =============================================================================
-- 职业卫生智能管理系统 —— P2 阶段存量库迁移脚本（PostgreSQL 方言）
-- -----------------------------------------------------------------------------
-- 版本      : v1.2（P2/RO-04 批量报告生成）
-- 编写角色  : backend-developer
-- 适用对象  : 已按 schema.sql v1.1（P1 31 表）建成表结构的**存量** PostgreSQL 库
-- 不适用    : 全新库（直接执行 schema.sql v1.2 即可，无需本脚本）
-- 执行方式  : psql -h <host> -U <user> -d <database> -f backend/sql/migrations_p2.sql
-- 幂等性    : DROP CONSTRAINT IF EXISTS + ADD CONSTRAINT，可重复执行；
--             重复执行时第二次的 ADD 将覆盖第一次的结果，结果一致
--
-- 重要说明
--   * P2 无新表（RO-04 复用 reports / detection_tasks / audit_logs / templates），
--     本脚本只负责「无法用 IF NOT EXISTS 表达的存量变更」。
--   * 本变更**取代** migrations_p1.sql 变更 2 中「audit_logs.operation 不扩展」的
--     评审结论：P2 RO-04（E7 批量报告生成）需要 operation='report_generate'
--     留痕（每份受理成功写一行，trace_id 与报告行联查），故执行本次约束扩列。
--   * 全脚本包裹在事务中，任一语句失败整体回滚，不会出现半迁移状态。
--   * 执行前请备份；执行后需重启应用以刷新 SQLAlchemy 元数据缓存。
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 变更 1：audit_logs.operation CHECK 约束扩列（P2 RO-04 批量报告生成留痕）
-- -----------------------------------------------------------------------------
-- P1 取值：submit_review / auto_approve / approve / reject / return / recheck /
--          retry / archive / task_create / task_update / task_delete
-- P2 新增：report_generate（E7 POST /api/reports/batch 每份受理成功写一行；
--          result='success'、bill_no=task_no、trigger_type='api'、trace_id 整批共用）
-- 说明：CREATE TABLE IF NOT EXISTS 不会刷新已存在表的约束，因此存量库必须执行本变更；
--       全新库由 schema.sql v1.2 直接建出新约束（见 ck_audit_logs_operation）。
-- 数据风险：无。本变更仅放宽取值范围，不修改任何已有行。
-- -----------------------------------------------------------------------------

ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS ck_audit_logs_operation;

ALTER TABLE audit_logs
    ADD CONSTRAINT ck_audit_logs_operation CHECK (
        operation IN ('submit_review', 'auto_approve', 'approve', 'reject',
                      'return', 'recheck', 'retry', 'archive',
                      'task_create', 'task_update', 'task_delete', 'report_generate'));

-- -----------------------------------------------------------------------------
-- 变更 2：无需变更项（供评审确认，列为「零改动」清单）
-- -----------------------------------------------------------------------------
--   * reports              ：RO-04 直接复用既有表（每任务一份 = 一行 report），
--                            file_format / report_type / version / is_latest 语义不变
--   * detection_tasks      ：批量生成不联动任务状态（与 E1 单份行为一致）
--   * templates            ：批量共用 template_id，不产生新版本（RT-04 不受影响）
--   * ai_results           ：批量报告不落 ai_results（报告数据的权威载体是 reports 行）

COMMIT;

-- =============================================================================
-- sqlite 兼容性说明（集成测试）
-- -----------------------------------------------------------------------------
-- sqlite 无法修改既有表的 CHECK 约束（不支持 ALTER TABLE ... DROP CONSTRAINT /
-- ADD CONSTRAINT），因此：
--   1. 全新 sqlite 库（集成测试默认行为，conftest 由 ORM Base.metadata.create_all
--      建表）：直接得到 P2 新约束，无需任何处理；
--   2. 存量 sqlite 文件库（如本地调试残留的 .db 文件）：**不支持**在线迁移，
--      建议直接删除后重建（与 migrations_p1.sql 的处理约定一致）。
-- =============================================================================

-- =============================================================================
-- 手工执行说明（生产上线步骤）
-- -----------------------------------------------------------------------------
--   1. 停写或低峰执行；备份目标库（pg_dump -Fc）。
--   2. 执行 schema.sql v1.2（本阶段无新表，幂等无效果亦无害）。
--   3. 执行本脚本 migrations_p2.sql（刷新 audit_logs.operation CHECK）。
--   4. 重启应用，验证：GET /health、POST /api/reports/batch（2 份小批量）、
--      GET /api/logs/audit?operation=report_generate（能看到受理留痕）。
-- =============================================================================
