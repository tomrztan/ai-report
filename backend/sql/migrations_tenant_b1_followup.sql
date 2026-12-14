-- =====================================================================
-- MT-B1 跟进迁移（存量 PG 库幂等执行）
-- 背景：主迁移 migrations_tenant.sql 已给 audit_logs 追加 tenant_id 列，
--       但未扩展 operation CHECK 枚举，也未提供 MT-07 要求的
--       target_tenant/action 结构化留痕列。
-- 本脚本补齐：
--   1) ck_audit_logs_operation 枚举扩展：原 12 项 + tenant_access_denied / admin_cross_tenant
--   2) audit_logs.details JSONB（可空）：{"target_tenant": "...", "action": "..."}
-- 幂等性：全部通过 DO $$ 块 + IF EXISTS / pg_constraint 探测，可重复执行。
-- 适用：ai_report（存量库）；ai_report_test 由 create_all 自动建最新结构，
--       无需执行本脚本。
-- =====================================================================

-- 1) details JSONB 列
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS details JSONB;

-- 2) operation CHECK 枚举扩展（drop + re-add，带存在性探测；枚举清单与 ORM
--    app/models/ops.py 的 ck_audit_logs_operation 保持一致）
DO $$
DECLARE
    v_constraint_name text;
BEGIN
    SELECT conname INTO v_constraint_name
    FROM pg_constraint
    WHERE conrelid = 'audit_logs'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%operation%'
    LIMIT 1;

    IF v_constraint_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE audit_logs DROP CONSTRAINT %I', v_constraint_name);
    END IF;

    ALTER TABLE audit_logs ADD CONSTRAINT ck_audit_logs_operation CHECK (
        operation IN ('submit_review', 'auto_approve', 'approve', 'reject',
                      'return', 'recheck', 'retry', 'archive',
                      'task_create', 'task_update', 'task_delete', 'report_generate',
                      'tenant_access_denied', 'admin_cross_tenant')
    );
END $$;

-- 3) tenant_id 索引（主迁移如已建 idx_audit_logs_tenant 则跳过）
CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs (tenant_id, trace_id);
