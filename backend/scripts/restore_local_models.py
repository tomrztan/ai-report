"""从 MinIO 回源本地数据目录（MINIO_KEEP_LOCAL_CACHE=false 口径的测试/调试辅助）。

MINIO_KEEP_LOCAL_CACHE=false 时本地不保留缓存副本，本地单测（如
tests/test_xlsx_template_renderer.py 依赖 data/331-excel-models 原表）在数据
迁移后缺夹具。本脚本按对象键前缀批量回源，幂等可重跑。

用法：
    python scripts/restore_local_models.py                    # 默认前缀 331-excel-models/
    python scripts/restore_local_models.py --prefix uploads/  # 任意前缀
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.config import get_settings  # noqa: E402
from app.utils.logging import configure_logging, get_logger  # noqa: E402

logger = get_logger(__name__)


async def restore(prefix: str) -> int:
    settings = get_settings()
    if settings.storage_backend != "minio":
        print(f"[skip] STORAGE_BACKEND={settings.storage_backend}，非 minio 模式无需回源")
        return 0
    from minio import Minio

    data_dir = Path(settings.data_dir).resolve()
    client = Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )
    count = 0
    for obj in client.list_objects(settings.minio_bucket, prefix=prefix, recursive=True):
        target = data_dir / obj.object_name
        target.parent.mkdir(parents=True, exist_ok=True)
        client.fget_object(settings.minio_bucket, obj.object_name, str(target))
        count += 1
        if count % 50 == 0:
            logger.info("restore_progress | count=%d", count)
    logger.info("restore_done | count=%d | prefix=%s | dest=%s", count, prefix, data_dir)
    print(f"[ok] 回源 {count} 个对象 -> {data_dir / prefix}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="MinIO 本地数据回源")
    parser.add_argument("--prefix", default="331-excel-models/", help="对象键前缀")
    args = parser.parse_args()
    configure_logging()
    return asyncio.run(restore(args.prefix))


if __name__ == "__main__":
    raise SystemExit(main())
