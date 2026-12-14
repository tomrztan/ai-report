-- =====================================================================
-- MT-B2 批次 2 迁移（存量 PG 库幂等执行）
-- 背景：model_versions 原全局唯一约束 UNIQUE(version_type, target, version)
--       在多租户下会误伤——两个租户各自执行 dataset_export 时，
--       target=feedback_dataset_YYYYMM、version=v1.1.0 的登记互相冲突
--       （应用层查重已按租户过滤，查不到对方行 → INSERT 撞约束 → 500）。
-- 本脚本：
--   1) 丢弃旧全局唯一约束 uq_model_versions_target_version
--   2) 新建租户维度唯一约束 uq_model_versions_tenant_target_version
--      UNIQUE(tenant_id, version_type, target, version)
--      （PG 视 NULL 互异：auth-off 单租户态全 NULL 行不再硬约束，
--        查重由应用层 register_version 收敛，行为与迁移前一致）
-- 执行顺序：必须在 migrations_tenant.sql 之后（依赖 tenant_id 列存在；
--           存量 NULL 行已回填 'default'，分组唯一与迁移前全局唯一等价，
--           ADD CONSTRAINT 不会因存量重复数据失败）。
-- 幂等性：约束均 DROP IF EXISTS 后重建，可重复执行。
-- 适用：ai_report（存量库）；ai_report_test 由 create_all 自动建最新结构，
--       无需执行本脚本。
-- =====================================================================

ALTER TABLE model_versions DROP CONSTRAINT IF EXISTS uq_model_versions_tenant_target_version;
ALTER TABLE model_versions DROP CONSTRAINT IF EXISTS uq_model_versions_target_version;

ALTER TABLE model_versions ADD CONSTRAINT uq_model_versions_tenant_target_version
    UNIQUE (tenant_id, version_type, target, version);
