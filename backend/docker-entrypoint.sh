#!/bin/sh
# =============================================================================
# 后端容器入口：等待数据库 → Alembic 迁移（建表/升级）→ 启动 Uvicorn
# 说明：
#   * Alembic 迁移以 backend/alembic/versions/0001_initial_schema.py 为基线
#     （等价于 Base.metadata.create_all + alembic_version 版本登记）；
#   * 应用启动钩子（app/api/middleware.py register_lifecycle）随后幂等执行
#     create_all 与种子数据（GBZ 331 模板 / 默认提示词 / AgentTeam）；
#   * 本地开发（sqlite、无容器）不走本脚本，直接 `uvicorn app.main:app` 即可。
# =============================================================================
set -e

ATTEMPTS="${DB_WAIT_ATTEMPTS:-30}"
INTERVAL="${DB_WAIT_INTERVAL_SECONDS:-2}"
i=0

echo "[entrypoint] applying database migrations (alembic upgrade head) ..."
until alembic upgrade head; do
    i=$((i + 1))
    if [ "$i" -ge "$ATTEMPTS" ]; then
        echo "[entrypoint] ERROR: database not reachable after ${i} attempts, giving up" >&2
        exit 1
    fi
    echo "[entrypoint] database not ready, retry ${i}/${ATTEMPTS} in ${INTERVAL}s ..."
    sleep "${INTERVAL}"
done
echo "[entrypoint] migration done, starting uvicorn app.main:app on 0.0.0.0:8000"

exec uvicorn app.main:app --host 0.0.0.0 --port 8000
