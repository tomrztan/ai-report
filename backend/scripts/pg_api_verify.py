# -*- coding: utf-8 -*-
"""PG 集成验证 —— 接口级动态验证脚本（对 120.76.96.72:5432/ai_report 灌数后的在线验证）。

验证清单（对照任务要求 11 项）：
  1.  GET /health                                     db=ok
  2.  GET /api/detection-tasks?page=1&page_size=20    total≈598、items=20、<2s
  3.  GET /api/detection-tasks?page=2                 翻页正确性
  4.  GET /api/logs/llm?page_size=20                  total≈5981
  5.  GET /api/logs/agent?trace_id=… + /api/logs/trace/{trace_id}   SYS-07 联查
  6.  GET /api/audits/stats                           置信度三档均有数据
  7.  GET /api/templates?page_size=10                 含 GBZ 331 内置模板
  8.  GET /api/standards?keyword=GBZ                  命中
  9.  POST /api/templates/{id}/fill                   落 ai_results（D7 非对话路径）
  10. POST /api/reports/batch + 轮询 E3               批量生成（RO-04）
  11. GET /api/ai-results/{id}/download?format=xlsx   文件流下载

不调用 /api/agent/chat（避免真实 GLM 计费）；验证期间后端以 LLM_MODE=mock 启动。

用法（工作目录 backend/，后端已监听 8001）：
    python scripts/pg_api_verify.py --base http://127.0.0.1:8001
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import date
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

import httpx

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

_RESULTS: list[dict[str, Any]] = []


def record(step: str, method: str, path: str, status: int, elapsed_ms: float,
           passed: bool, assertion: str) -> None:
    """登记一条验证结果并即时打印。"""
    item = {
        "step": step, "method": method, "path": path, "status": status,
        "elapsed_ms": round(elapsed_ms, 1), "passed": passed, "assertion": assertion,
    }
    _RESULTS.append(item)
    flag = "PASS" if passed else "FAIL"
    print(f"[{flag}] {step:<4} {method:<4} {path[:72]:<72} -> {status} {elapsed_ms:7.1f}ms | {assertion}")


def request(client: httpx.Client, step: str, method: str, url: str,
            assertion_fn: Callable[[httpx.Response], tuple[bool, str]], **kwargs: Any) -> httpx.Response:
    """发起请求并按断言函数登记结果（断言异常视为失败并记录原因）。"""
    start = time.perf_counter()
    try:
        resp = client.request(method, url, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 网络异常计入验证结果
        record(step, method, url, 0, (time.perf_counter() - start) * 1000, False, f"请求异常: {exc}")
        raise
    elapsed = (time.perf_counter() - start) * 1000
    try:
        passed, assertion = assertion_fn(resp)
    except Exception as exc:  # noqa: BLE001 - 断言解析失败同样计入失败
        passed, assertion = False, f"断言解析异常: {exc}"
    record(step, method, url, resp.status_code, elapsed, passed, assertion)
    return resp


def json_ok(resp: httpx.Response) -> dict[str, Any]:
    """解析统一响应体（{code, message, data}），非 0 code 抛错。"""
    body = resp.json()
    if body.get("code") != 0:
        raise ValueError(f"业务错误 code={body.get('code')} message={body.get('message')}")
    return body.get("data") or {}


def pick_full_trace() -> str:
    """从 ai_report 库取一条 ai_results / audit_logs / llm_api_logs / thinking_records 四表齐全的 trace_id。"""
    import asyncpg
    from urllib.parse import urlsplit, urlunsplit

    raw = ""
    with open(os.path.join(_BACKEND_ROOT, ".env"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip().startswith("DATABASE_URL="):
                raw = line.split("=", 1)[1].strip()
    parts = urlsplit(raw)
    dsn = urlunsplit(("postgresql", parts.netloc, parts.path, parts.query, parts.fragment))

    async def _query() -> str:
        conn = await asyncpg.connect(dsn, timeout=30)
        try:
            row = await conn.fetchrow("""
                SELECT t.trace_id
                FROM (SELECT DISTINCT trace_id FROM ai_results) t
                WHERE EXISTS (SELECT 1 FROM audit_logs g WHERE g.trace_id = t.trace_id)
                  AND EXISTS (SELECT 1 FROM llm_api_logs l WHERE l.trace_id = t.trace_id)
                  AND EXISTS (SELECT 1 FROM thinking_records r WHERE r.trace_id = t.trace_id)
                LIMIT 1""")
            return row["trace_id"] if row else ""
        finally:
            await conn.close()

    return asyncio.run(_query())


def build_fill_payload(schema: dict[str, Any]) -> dict[str, Any]:
    """按模板 Schema 动态构造合法 fill 请求体（必填齐全 + 2 行表格数据）。"""
    values: dict[str, Any] = {}
    tables: dict[str, Any] = {}
    for section in schema.get("sections", []) or []:
        for fld in section.get("fields", []) or []:
            if not fld.get("required"):
                continue
            key, ftype = fld.get("key"), fld.get("type", "string")
            if ftype == "date":
                values[key] = date.today().isoformat()
            elif ftype == "enum":
                options = fld.get("options") or []
                values[key] = options[0] if options else "other"
            elif ftype in ("number", "int", "integer"):
                values[key] = 1
            else:
                values[key] = f"集成验证-{fld.get('label', key)}"
        table_def = section.get("table")
        if table_def:
            columns = table_def.get("columns") or []
            tables[section["key"]] = [
                {col.get("key"): f"V{row_no}-{i + 1}" for i, col in enumerate(columns)}
                for row_no in range(2)  # 任务要求：2 行表格数据
            ]
    return {"fields": values, "tables": tables}


def main() -> int:
    parser = argparse.ArgumentParser(description="PG 集成验证接口脚本")
    parser.add_argument("--base", default="http://127.0.0.1:8001", help="后端基地址")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    overall_ok = True

    with httpx.Client(base_url=base, timeout=30.0) as client:
        # ---- 1. 健康检查 -------------------------------------------------------
        resp = request(client, 1, "GET", "/health",
                       lambda r: (r.status_code == 200 and r.json().get("data", {}).get("checks", {})
                                  .get("database") == "up", "data.checks.database == up"))
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 2. 检测任务第 1 页 --------------------------------------------------
        def _check_page1(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            total, items = data.get("total"), data.get("items") or []
            ok = 550 <= total <= 620 and len(items) == 20
            return ok, f"total={total}(期望≈598) items={len(items)}"
        resp = request(client, 2, "GET", "/api/detection-tasks?page=1&page_size=20", _check_page1)
        overall_ok &= _RESULTS[-1]["passed"]
        task_ids = [item.get("task_id") for item in json_ok(resp).get("items", [])]
        elapsed1 = _RESULTS[-1]["elapsed_ms"]
        if elapsed1 >= 2000:
            _RESULTS[-1]["passed"] = False
            overall_ok = False
            _RESULTS[-1]["assertion"] += f"（耗时 {elapsed1}ms ≥ 2s，未达标）"

        # ---- 3. 检测任务第 2 页（翻页正确性） -------------------------------------
        def _check_page2(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            items = data.get("items") or []
            overlap = set(task_ids) & {i.get("task_id") for i in items}
            ok = len(items) == 20 and not overlap
            return ok, f"items=20 无重叠(重叠={len(overlap)}) total={data.get('total')}"
        request(client, 3, "GET", "/api/detection-tasks?page=2&page_size=20", _check_page2)
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 4. LLM 日志列表 -----------------------------------------------------
        request(client, 4, "GET", "/api/logs/llm?page=1&page_size=20",
                lambda r: (5500 <= json_ok(r).get("total", 0) <= 6100,
                           f"total={json_ok(r).get('total')}(期望≈5981) items=20"))
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 5. trace_id 全链路联查（SYS-07） -------------------------------------
        trace_id = pick_full_trace()
        has_trace = bool(trace_id)
        request(client, "5a", "GET", f"/api/logs/agent?trace_id={trace_id}&page=1&page_size=20",
                lambda r: (has_trace and json_ok(r).get("total", 0) > 0,
                           f"trace={trace_id[:8]}… thinking 联查 total={json_ok(r).get('total')}"))
        overall_ok &= _RESULTS[-1]["passed"]

        def _check_overview(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            counts = {key: len(data.get(key) or []) for key in
                      ("ai_results", "audit_logs", "llm_api_logs", "thinking_records")}
            ok = all(counts.values())
            return ok, f"四表联查命中 {counts}"
        request(client, "5b", "GET", f"/api/logs/trace/{trace_id}", _check_overview)
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 6. 置信度分布统计 ----------------------------------------------------
        def _check_stats(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            # 契约结构：distribution=[{bucket, count}]，三档 bucket 标签
            dist = {item.get("bucket"): item.get("count", 0)
                    for item in (data.get("distribution") or [])}
            ok = all(dist.get(b, 0) > 0 for b in ("0.95-1.0", "0.85-0.94", "0.0-0.84"))
            return ok, (f"三档均有数据 distribution={dist} "
                        f"avg={data.get('avg_confidence')} total={data.get('total')}")
        request(client, 6, "GET", "/api/audits/stats", _check_stats)
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 7. 模板列表（含 GBZ 331） --------------------------------------------
        def _check_templates(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            items = data.get("items") or []
            gbz = [i for i in items if i.get("standard_type") == "gbz331"]
            return bool(gbz), f"items={len(items)} 含 GBZ 331 内置模板 {len(gbz)} 条"
        resp = request(client, 7, "GET", "/api/templates?page=1&page_size=10", _check_templates)
        overall_ok &= _RESULTS[-1]["passed"]
        gbz_template = next(
            (i for i in json_ok(resp).get("items", []) if i.get("standard_type") == "gbz331"), None)

        # ---- 8. 标准检索 ----------------------------------------------------------
        def _check_standards(r: httpx.Response) -> tuple[bool, str]:
            data = json_ok(r)
            items = data.get("items") or []
            hit = [i for i in items if "GBZ" in (i.get("standard_no") or "")]
            return data.get("total", 0) > 0 and bool(hit), f"total={data.get('total')} 命中 GBZ={len(hit)}"
        request(client, 8, "GET", "/api/standards?keyword=GBZ&page=1&page_size=10", _check_standards)
        overall_ok &= _RESULTS[-1]["passed"]

        # ---- 9. D7 模板精准填充（非对话路径） --------------------------------------
        result_id = ""
        if gbz_template:
            detail = json_ok(client.get(f"/api/templates/{gbz_template['template_id']}"))
            schema = detail.get("schema_json") or {}
            payload = {"task_id": task_ids[0], "source_data": build_fill_payload(schema)}

            def _check_fill(r: httpx.Response) -> tuple[bool, str]:
                nonlocal result_id
                data = json_ok(r)
                result_id = data.get("result_id", "")
                score = data.get("confidence_score")
                ok = bool(result_id) and score is not None
                return ok, (f"result_id={result_id[:8]}… confidence={score} "
                            f"strategy={data.get('review_strategy')}")
            request(client, 9, "POST", f"/api/templates/{gbz_template['template_id']}/fill",
                    _check_fill, json=payload)
            overall_ok &= _RESULTS[-1]["passed"]
        else:
            record(9, "POST", "/api/templates/{id}/fill", 0, 0, False, "未找到 GBZ 331 模板")
            overall_ok = False

        # ---- 10. E7 批量报告生成 + 轮询 E3 ----------------------------------------
        if len(task_ids) >= 2 and gbz_template:
            batch_payload = {
                "task_ids": task_ids[:2],
                "template_id": gbz_template["template_id"],
                "report_type": "detection_report",
                "file_format": "pdf",
            }

            def _check_batch(r: httpx.Response) -> tuple[bool, str]:
                data = json_ok(r)
                report_ids = [i.get("report_id") for i in (data.get("items") or []) if i.get("success")]
                return data.get("succeeded") == 2 and len(report_ids) == 2, \
                    f"succeeded={data.get('succeeded')}/2 report_ids={[rid[:8] for rid in report_ids]}"
            batch_resp = request(client, "10a", "POST", "/api/reports/batch", _check_batch,
                                 json=batch_payload)
            overall_ok &= _RESULTS[-1]["passed"]

            report_ids = [i.get("report_id") for i in
                          (json_ok(batch_resp).get("items") or []) if i.get("success")]
            final_status = "pending"
            for _ in range(30):
                detail = json_ok(client.get(f"/api/reports/{report_ids[0]}"))
                final_status = detail.get("generation_status")
                if final_status in ("generated", "failed"):
                    break
                time.sleep(2)

            renderer = (detail.get("content") or {}).get("renderer")
            ok = final_status == "generated"
            record("10b", "GET", f"/api/reports/{report_ids[0]}(轮询)", 200, 0.0, ok,
                   f"E3 轮询终态={final_status} renderer={renderer} file_size={detail.get('file_size')}")
            overall_ok &= ok
        else:
            record("10a", "POST", "/api/reports/batch", 0, 0, False, "前置数据不足（task/template）")
            overall_ok = False

        # ---- 11. AI 结果 xlsx 下载 -------------------------------------------------
        if result_id:
            def _check_download(r: httpx.Response) -> tuple[bool, str]:
                ctype = r.headers.get("content-type", "")
                ok = r.status_code == 200 and "spreadsheetml" in ctype and len(r.content) > 100
                return ok, f"content-type={ctype} bytes={len(r.content)}"
            request(client, 11, "GET", f"/api/ai-results/{result_id}/download?format=xlsx",
                    _check_download)
            overall_ok &= _RESULTS[-1]["passed"]
        else:
            record(11, "GET", "/api/ai-results/{id}/download", 0, 0, False, "无 D7 产物")
            overall_ok = False

    # ---- 摘要落盘 ----------------------------------------------------------------
    passed_n = sum(1 for item in _RESULTS if item["passed"])
    print(f"\n===== 验证摘要：{passed_n}/{len(_RESULTS)} 通过 =====")
    out_path = os.path.join(_BACKEND_ROOT, "data", "pg_verify_result.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"all_passed": overall_ok, "results": _RESULTS}, fh, ensure_ascii=False, indent=2)
    print(f"结果已写入: {out_path}")
    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
