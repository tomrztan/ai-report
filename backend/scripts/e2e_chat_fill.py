# -*- coding: utf-8 -*-
"""会话式智能填报端到端真机验证脚本（E2E，可复用）。

验证链路：选模板 + 上传素材 + 对话填写提示词 → Agent SSE（GLM-5/Mock）→
模板表单智能填写 → 补充填报（C9）→ 提交重算（C5）→ 预览/下载（C8）→ 多模板批量（AG-02）。

用法（backend 目录下）::

    python scripts/e2e_chat_fill.py                       # 默认 http://127.0.0.1:8001
    BASE_URL=http://127.0.0.1:8001 python scripts/e2e_chat_fill.py
    python scripts/e2e_chat_fill.py --skip-db             # 跳过 ai_results 落库直查

环境变量：
    BASE_URL      服务地址（默认 http://127.0.0.1:8001）
    DATABASE_URL  PG 连接串（缺省从 backend/.env 读取；仅用于 ai_results 落库断言）

行为约定：
    - 每步输出 PASS/FAIL/SKIP + 关键证据（JSON 截断 ≤300 字符）；
    - 单步失败不阻断后续步骤，退出码 = 失败步骤数；
    - LLM 计费控制：仅 S3/S5/S7 产生 LLM 调用（真实 GLM 轮合计约 8 次 chat）；
    - 密钥不入脚本/日志：数据库口令只从 .env/环境变量读取，输出一律脱敏。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx

# Windows 控制台强制 UTF-8，避免中文证据输出乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
FIXTURE_DIR = BASE_DIR / "data" / "e2e_fixture"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# ---------------------------------------------------------------- 结果收集


@dataclass
class StepResult:
    """单步执行结果（PASS/FAIL/SKIP + 证据清单）。"""

    name: str
    status: str = "PASS"  # PASS / FAIL / SKIP
    evidences: list[str] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        self.status = "FAIL"
        self.evidences.append(f"[FAIL] {reason}")

    def note(self, text: str) -> None:
        self.evidences.append(f"[INFO] {text}")

    def ok(self, text: str) -> None:
        self.evidences.append(f"[PASS] {text}")


def _short(obj: Any, limit: int = 300) -> str:
    """JSON 证据截断（≤300 字符）。"""
    try:
        text = json.dumps(obj, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(obj)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------- SSE 消费


@dataclass
class ChatStream:
    """一次 chat SSE 的完整帧记录。"""

    frames: list[tuple[str, dict]] = field(default_factory=list)
    session_frame: Optional[dict] = None
    thinking_frames: list[dict] = field(default_factory=list)
    message_text: str = ""
    result_frame: Optional[dict] = None
    error_frames: list[dict] = field(default_factory=list)
    done_frame: Optional[dict] = None
    raw_text: str = ""  # 非 SSE JSON 的原始响应（同步错误时为 JSON 体）


def consume_chat_sse(client: httpx.Client, payload: dict) -> ChatStream:
    """流式消费 /api/agent/chat SSE（逐帧解析 event/data，容忍跨行 data 拼接）。"""
    stream = ChatStream()
    event_name = ""
    data_lines: list[str] = []

    def _flush() -> None:
        nonlocal event_name, data_lines
        if not event_name and not data_lines:
            return
        raw = "\n".join(data_lines).strip()
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {"_raw": raw[:500]}
        stream.frames.append((event_name or "unknown", data))
        if event_name == "session":
            stream.session_frame = data
        elif event_name == "thinking":
            stream.thinking_frames.append(data)
        elif event_name == "message":
            stream.message_text += str(data.get("delta") or "")
        elif event_name == "result":
            stream.result_frame = data
        elif event_name == "error":
            stream.error_frames.append(data)
        elif event_name == "done":
            stream.done_frame = data
        event_name, data_lines = "", []

    with client.stream("POST", "/api/agent/chat", json=payload) as response:
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            for line in response.iter_lines():
                line = line.rstrip("\r")
                if line == "":
                    _flush()  # 空行 = 帧结束
                elif line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:"):].strip())
                else:
                    stream.raw_text += line + "\n"
            _flush()
        else:
            stream.raw_text = response.read().decode("utf-8", errors="replace")
    return stream


# ---------------------------------------------------------------- fixture 构造


def build_docx_fixture(path: Path) -> None:
    """生成《XX机械有限公司现场调查记录》docx：自然段落 + 8 数据行采样点表格。"""
    import docx

    document = docx.Document()
    document.add_heading("XX机械有限公司现场调查记录", level=0)
    document.add_paragraph("企业名称：XX机械有限公司")
    document.add_paragraph("行业类别：通用设备制造业")
    document.add_paragraph(
        "生产工艺描述：企业主要从事机械设备零部件加工制造，工艺流程为下料→车削→铣削→"
        "焊接→喷漆→装配。焊接工序采用焊条电弧焊，喷漆工序使用调和漆手工喷涂，"
        "车间以自然通风为主，喷漆房设机械排风。"
    )
    document.add_paragraph(
        "接触岗位：车工（车床操作，接触噪声、砂轮磨尘）；焊工（焊接作业，接触电焊烟尘、"
        "锰及其化合物、紫外线）；喷漆工（调漆喷漆，接触苯、甲苯、二甲苯）。"
    )
    document.add_paragraph("现场采样点设置如下表：")
    headers = ["采样点编号", "岗位", "危害因素", "采样时段", "样品编号"]
    rows = [
        ("P01", "车工", "噪声", "09:00-09:15", "YC-2026-001"),
        ("P02", "车工", "砂轮磨尘", "09:20-10:20", "YC-2026-002"),
        ("P03", "焊工", "电焊烟尘", "10:30-11:30", "YC-2026-003"),
        ("P04", "焊工", "锰及其化合物", "10:30-11:30", "YC-2026-004"),
        ("P05", "喷漆工", "苯", "14:00-15:00", "YC-2026-005"),
        ("P06", "喷漆工", "甲苯", "14:00-15:00", "YC-2026-006"),
        ("P07", "喷漆工", "二甲苯", "14:00-15:00", "YC-2026-007"),
        ("P08", "车工", "噪声", "15:10-15:25", "YC-2026-008"),
    ]
    table = document.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    for col, text in enumerate(headers):
        table.rows[0].cells[col].text = text
    for row_idx, row in enumerate(rows, start=1):
        for col, text in enumerate(row):
            table.rows[row_idx].cells[col].text = text
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))


# ---------------------------------------------------------------- 数据库直查（仅断言用）


def load_database_url(explicit: Optional[str]) -> Optional[str]:
    """读取 DATABASE_URL：环境变量优先，其次 backend/.env（密钥不打印）。"""
    if explicit:
        return explicit
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    env_file = BASE_DIR / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^DATABASE_URL\s*=\s*(.+)$", line.strip())
            if match and not line.strip().startswith("#"):
                return match.group(1).strip()
    return None


def pg_query(database_url: str, sql: str, params: tuple) -> list[dict]:
    """执行只读查询（asyncpg 同步包装，仅用于 ai_results 落库断言）。"""
    import asyncio

    import asyncpg

    match = re.match(
        r"postgresql\+?a?syncpg://([^:]+):([^@]+)@([^:/]+):(\d+)/([^?]+)", database_url
    )
    if not match:
        raise ValueError("DATABASE_URL 格式无法解析（需 postgresql+asyncpg://...）")
    user, password, host, port, dbname = match.groups()

    async def _run() -> list[dict]:
        conn = await asyncpg.connect(
            host=host, port=int(port), user=user, password=password,
            database=dbname, timeout=15,
        )
        try:
            rows = await conn.fetch(sql, *params)
            return [dict(row) for row in rows]
        finally:
            await conn.close()

    return asyncio.run(_run())


# ---------------------------------------------------------------- 主流程


class E2ERunner:
    """端到端步骤编排（单步失败不阻断，收集全部结果）。"""

    def __init__(self, client: httpx.Client, skip_db: bool) -> None:
        self.client = client
        self.skip_db = skip_db
        self.database_url = None if skip_db else load_database_url(None)
        self.results: list[StepResult] = []
        # 跨步骤共享状态
        self.t1: dict = {}
        self.t2: dict = {}
        self.material_id: str = ""
        self.session_id: str = ""
        self.trace_ids: list[str] = []
        self.result_id: str = ""
        self.filled_after_refill: dict = {}
        # LLM 计费基线（K3 日志总数；结束时差值 = 本轮真实调用次数，无重复计数）
        self.llm_total_baseline = self._llm_log_total()

    def _llm_log_total(self) -> int:
        """llm_api_logs 当前总数（用于差值统计本轮 LLM 调用次数）。"""
        try:
            data = self._get_json("/api/logs/llm", params={"page": 1, "page_size": 1})
            return int((data.get("data") or {}).get("total") or 0)
        except Exception:  # noqa: BLE001 —— 统计失败不影响主流程
            return -1

    # ---- 工具
    def _get_json(self, url: str, **kwargs) -> dict:
        resp = self.client.get(url, **kwargs)
        return resp.json()

    def _db(self, step: StepResult, sql: str, params: tuple) -> Optional[list[dict]]:
        if self.database_url is None:
            return None
        try:
            return pg_query(self.database_url, sql, params)
        except Exception as exc:  # noqa: BLE001 —— DB 断言失败记为证据而非中断
            step.note(f"DB 直查失败（不计失败）：{type(exc).__name__}: {exc}")
            return None

    def _llm_calls(self, step: StepResult, trace_id: str) -> Optional[int]:
        """按 trace_id 统计 LLM 调用次数（K3 日志接口）。"""
        data = self._get_json(
            "/api/logs/llm", params={"trace_id": trace_id, "page": 1, "page_size": 1}
        )
        total = (data.get("data") or {}).get("total")
        if total is not None:
            step.note(f"trace {trace_id[:8]}... 的 LLM 调用次数 = {total}")
        return total if isinstance(total, int) else None

    # ---- S1 模板选择
    def step1(self) -> None:
        step = StepResult("S1 模板列表与选择（优先含表格 GBZ331 模板）")
        try:
            data = self._get_json("/api/templates", params={"page": 1, "page_size": 50})
            items = (data.get("data") or {}).get("items") or []
            if not items:
                step.fail("模板列表为空")
                self.results.append(step)
                return
            step.note(f"模板总数 total={len(items)}")

            def _has_table(template_id: str) -> bool:
                detail = self._get_json(f"/api/templates/{template_id}")
                schema = (detail.get("data") or {}).get("schema_json") or {}
                return any(sec.get("table") for sec in schema.get("sections") or [])

            def _pick(name_part: str) -> Optional[dict]:
                for item in items:
                    if name_part in str(item.get("name")) and _has_table(str(item["template_id"])):
                        detail = self._get_json(f"/api/templates/{item['template_id']}")
                        return detail.get("data") or {}
                return None

            # 优先：现场采样计划表（t1，含采样人字段，便于覆盖断言）+ 现场采样原始记录（t2）
            self.t1 = _pick("现场采样计划表") or {}
            self.t2 = _pick("现场采样原始记录") or {}
            if not self.t1 or not self.t2:
                # 兜底：取前两个含表格的模板
                for item in items:
                    if len({self.t1.get("template_id"), self.t2.get("template_id")}) >= 2 and self.t1 and self.t2:
                        break
                    if self.t1 and item["template_id"] == self.t1.get("template_id"):
                        continue
                    if _has_table(str(item["template_id"])):
                        detail = self._get_json(f"/api/templates/{item['template_id']}")
                        if not self.t1:
                            self.t1 = detail.get("data") or {}
                        elif not self.t2:
                            self.t2 = detail.get("data") or {}
            if not self.t1 or not self.t2:
                step.fail(f"未选出两个含表格模板（t1={bool(self.t1)}, t2={bool(self.t2)}）")
                self.results.append(step)
                return

            for tag, tpl in (("t1", self.t1), ("t2", self.t2)):
                schema = tpl.get("schema_json") or {}
                sections = schema.get("sections") or []
                n_fields = sum(len(sec.get("fields") or []) for sec in sections)
                headers_info = []
                for sec in sections:
                    table = sec.get("table") or {}
                    cols = table.get("columns") or []
                    labels = [c.get("label") or c.get("key") for c in cols]
                    if labels:
                        headers_info.append(f"{sec.get('key')}:{headers_info and '' or ''}{labels}")
                step.ok(
                    f"{tag}={tpl.get('name')} (id={tpl.get('template_id')[:8]}..., "
                    f"字段数={n_fields}, 表格列头={_short(headers_info)})"
                )
            step.ok("已选出两个含表格 GBZ331 模板 t1/t2")
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S2 素材构造 + 上传 + 解析
    def step2(self) -> None:
        step = StepResult("S2 素材 docx 构造/上传/解析（split 含 table 片段）")
        try:
            fixture = FIXTURE_DIR / "XX机械有限公司现场调查记录.docx"
            build_docx_fixture(fixture)
            step.ok(f"fixture 已生成：{fixture.name}（{fixture.stat().st_size} bytes）")
            with open(fixture, "rb") as handle:
                resp = self.client.post(
                    "/api/materials",
                    files=[("files[]", (fixture.name, handle.read(), DOCX_MIME))],
                    data={"session_id": "e2e-chat-fill-fixture", "uploaded_by": "e2e"},
                )
            body = resp.json()
            items = ((body.get("data") or {}).get("items")) or []
            failed = (body.get("data") or {}).get("failed") or []
            if resp.status_code != 200 or not items:
                step.fail(f"上传失败 http={resp.status_code} body={_short(body)}")
                self.results.append(step)
                return
            if failed:
                step.note(f"被拒文件：{_short(failed)}")
            self.material_id = str(items[0]["material_id"])
            step.ok(f"上传成功 material_id={self.material_id[:8]}... file_type={items[0].get('file_type')}")

            resp = self.client.post(f"/api/materials/{self.material_id}/parse")
            if resp.status_code != 200:
                step.fail(f"触发解析失败 http={resp.status_code} body={_short(resp.json())}")
                self.results.append(step)
                return
            # 轮询至 parsed（最长 60s）
            deadline = time.time() + 60
            detail: dict = {}
            while time.time() < deadline:
                detail = ((self._get_json(f"/api/materials/{self.material_id}")).get("data")) or {}
                if detail.get("processing_status") in ("parsed", "failed"):
                    break
                time.sleep(1.5)
            if detail.get("processing_status") != "parsed":
                step.fail(f"解析未完成 status={detail.get('processing_status')} err={detail.get('error_message')}")
                self.results.append(step)
                return
            splits = detail.get("splits") or []
            type_counts: dict[str, int] = {}
            for split in splits:
                kind = str(split.get("content_type"))
                type_counts[kind] = type_counts.get(kind, 0) + 1
            table_splits = [s for s in splits if s.get("content_type") == "table"]
            if not table_splits:
                step.fail(f"split_results 缺少 table 片段 types={type_counts}")
            else:
                meta = (table_splits[0].get("metadata") or {})
                step.ok(
                    f"解析完成 splits={type_counts}；table 片段 rows={meta.get('rows')} "
                    f"columns={meta.get('columns')}"
                )
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S3 单模板 + 素材 + 提示词 + 思考开启
    def step3(self) -> None:
        step = StepResult("S3 单模板 chat 填报（素材+提示词+thinking=true）")
        try:
            message = (
                "请根据上传的现场调查记录帮我填写现场采样计划表。"
                "采样单位为华信职业卫生技术服务有限公司，采样人为李明，陪同人员为王芳，"
                "计划采样日期为2026-09-18。用人单位、行业类别、生产工艺与采样点设置以调查记录为准。"
            )
            started = time.perf_counter()
            stream = consume_chat_sse(self.client, {
                "message": message,
                "template_ids": [self.t1["template_id"]],
                "files": [self.material_id],
                "thinking": True,
            })
            elapsed = time.perf_counter() - started
            if stream.raw_text.strip() and not stream.frames:
                step.fail(f"非 SSE 响应：{_short(stream.raw_text)}")
                self.results.append(step)
                return
            # 帧序断言：session 先到
            if not stream.frames or stream.frames[0][0] != "session":
                step.fail(f"首帧非 session：{[name for name, _ in stream.frames[:3]]}")
            else:
                self.session_id = str((stream.session_frame or {}).get("session_id") or "")
                self.trace_ids.append(str((stream.session_frame or {}).get("trace_id") or ""))
                step.ok(f"session 帧先到 session_id={self.session_id[:8]}...")
            # 思考帧七阶段覆盖
            phases = [str(f.get("step_phase")) for f in stream.thinking_frames]
            required = {
                "intent_recognition", "template_matching", "knowledge_retrieval",
                "field_mapping", "data_filling", "validation", "generation",
            }
            missing_phases = required - set(phases)
            if missing_phases:
                step.fail(f"thinking 帧缺阶段：{sorted(missing_phases)}（实际={phases}）")
            else:
                step.ok(f"thinking 七阶段全覆盖（{len(phases)} 帧）")
            # error 帧
            if stream.error_frames:
                step.fail(f"出现 error 帧：{_short(stream.error_frames)}")
            else:
                step.ok("无 error 帧")
            # result 帧
            result = stream.result_frame
            if not result:
                step.fail(f"无 result 帧；message={_short(stream.message_text)} done={_short(stream.done_frame)}")
                self.results.append(step)
                return
            self.result_id = str(result.get("result_id") or "")
            filled = result.get("filled_data") or {}
            if not filled:
                step.fail("filled_data 为空")
                self.results.append(step)
                return
            schema = self.t1.get("schema_json") or {}
            total_fields = sum(len(sec.get("fields") or []) for sec in schema.get("sections") or [])
            filled_count = empty_count = 0
            empty_keys: list[str] = []
            placeholder = filled.get("placeholder")
            for sec in filled.get("sections") or []:
                for key, value in (sec.get("fields") or {}).items():
                    if value in (None, "") or (placeholder is not None and value == placeholder):
                        empty_count += 1
                        empty_keys.append(key)
                    else:
                        filled_count += 1
            table_rows = {
                sec.get("key"): len(((sec.get("table") or {}).get("rows") or []))
                for sec in filled.get("sections") or [] if sec.get("table")
            }
            step.ok(f"字段覆盖：已填 {filled_count}/{total_fields}，空占位保留 {empty_count} 个（键未删除）")
            if empty_keys:
                step.note(f"空字段占位示例：{_short(empty_keys[:6])}")
            step.note(f"表格行数（动态生成）：{_short(table_rows)}")
            # 置信度与审核策略
            score = result.get("confidence_score")
            strategy = result.get("review_strategy")
            if not isinstance(score, (int, float)) or not 0 <= float(score) <= 1:
                step.fail(f"confidence_score 非法：{score}")
            else:
                step.ok(f"confidence_score={score}")
            if strategy not in ("auto_approve", "sampling_review", "manual_review"):
                step.fail(f"review_strategy 非法：{strategy}")
            else:
                step.ok(f"review_strategy={strategy}")
            step.ok(f"message 帧正文长度={len(stream.message_text)}；全链路耗时 {elapsed:.1f}s")
            self._llm_calls(step, self.trace_ids[-1])
            step.note(f"result 帧={_short({k: result.get(k) for k in ('result_id', 'template_id', 'generation_type')})}")
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S4 三格式下载
    def step4(self) -> None:
        step = StepResult("S4 结果下载 pdf/docx/xlsx")
        try:
            if not self.result_id:
                step.status = "SKIP"
                step.note("缺少 result_id（S3 未产出）")
                self.results.append(step)
                return
            for fmt in ("pdf", "docx", "xlsx"):
                resp = self.client.get(
                    f"/api/ai-results/{self.result_id}/download", params={"format": fmt}
                )
                size = len(resp.content)
                if resp.status_code == 200 and size > 0:
                    step.ok(f"format={fmt} http=200 bytes={size} renderer={resp.headers.get('X-Renderer')}")
                else:
                    step.fail(f"format={fmt} http={resp.status_code} bytes={size} body={_short(resp.text)}")
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S5 C9 纯文本补充填报
    def step5(self) -> None:
        step = StepResult("S5 C9 补充填报（additional_text 覆盖采样人员 + 仅补空）")
        try:
            if not self.result_id:
                step.status = "SKIP"
                step.note("缺少 result_id（S3 未产出）")
                self.results.append(step)
                return
            before = ((self._get_json(f"/api/ai-results/{self.result_id}")).get("data")) or {}
            old_filled = before.get("filled_data") or {}
            resp = self.client.post(
                f"/api/ai-results/{self.result_id}/refill",
                json={"additional_text": "备注栏填写：因生产负荷调整，第二采样日数据作废。\n请将采样人员修改为张建国。"},
            )
            body = resp.json()
            if resp.status_code != 200 or body.get("code") != 0:
                step.fail(f"refill 失败 http={resp.status_code} body={_short(body)}")
                self.results.append(step)
                return
            data = body.get("data") or {}
            self.filled_after_refill = data.get("filled_data") or {}
            summary = data.get("refill_summary") or {}
            step.ok(f"refill 成功：summary={_short(summary)}")
            # 注意：refill 响应的 trace_id 是结果创建时的 trace（非本次请求级 trace），
            # 本次 refill 的 LLM 调用次数以最终「日志差值法」汇总为准，此处不做按 trace 统计
            # 采样人字段覆盖断言（t1 为采样计划表，含 sampler/采样人）
            sampler_value, sampler_key = None, None
            for sec in self.filled_after_refill.get("sections") or []:
                for key, value in (sec.get("fields") or {}).items():
                    if key == "sampler" or "采样人" in str(key):
                        sampler_key, sampler_value = key, value
            if sampler_key is None:
                step.note("模板无采样人字段，跳过覆盖断言")
            elif sampler_value == "张建国":
                step.ok(f"采样人员已被覆盖：{sampler_key}=张建国")
            else:
                step.fail(f"采样人员未覆盖为张建国：{sampler_key}={sampler_value!r}（覆盖句式解析疑似缺陷）")
            # 原已填字段未被破坏
            def _value_map(content: dict) -> dict:
                out: dict = {}
                for sec in content.get("sections") or []:
                    out.update(sec.get("fields") or {})
                return out

            old_map, new_map = _value_map(old_filled), _value_map(self.filled_after_refill)
            broken = [
                key for key, value in old_map.items()
                if value not in (None, "") and new_map.get(key) != value
                and key != (sampler_key or "")
            ]
            if broken:
                step.fail(f"原已填字段被破坏：{_short(broken)}")
            else:
                step.ok("原已填字段值未被破坏")
            filled_new = [k for k, v in new_map.items() if v not in (None, "") and old_map.get(k) in (None, "")]
            step.note(f"本次补空字段：{_short(filled_new)}")
            # refill_history 落库（asyncpg 返回 jsonb 为 str，需解析）
            rows = self._db(
                step,
                "select confidence_details->'refill_history' as hist from ai_results where result_id=$1",
                (self.result_id,),
            )
            if rows is not None:
                hist_raw = rows[0]["hist"] if rows else None
                if isinstance(hist_raw, str):
                    try:
                        hist_raw = json.loads(hist_raw)
                    except json.JSONDecodeError:
                        hist_raw = None
                if isinstance(hist_raw, list) and len(hist_raw) >= 1:
                    step.ok(f"refill_history 已落库（{len(hist_raw)} 条）")
                else:
                    step.fail("refill_history 未写入 ai_results.confidence_details")
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S6 C5 提交重算
    def step6(self) -> None:
        step = StepResult("S6 C5 提交（人工编辑重算置信度与审核策略）")
        try:
            if not (self.result_id and self.session_id and self.filled_after_refill):
                step.status = "SKIP"
                step.note("缺少 result_id/session_id（前序未产出）")
                self.results.append(step)
                return
            before = ((self._get_json(f"/api/ai-results/{self.result_id}")).get("data")) or {}
            score_before = before.get("confidence_score")
            # 构造人工编辑 diff：修改陪同人员（若已填）或行业类型
            content = json.loads(json.dumps(self.filled_after_refill, ensure_ascii=False))
            edited_key, edited_value = None, None
            for sec in content.get("sections") or []:
                fields = sec.get("fields") or {}
                if "companion" in fields:
                    edited_key, edited_value = "companion", "王芳、赵铁柱（人工复核补充）"
                    fields["companion"] = edited_value
                    break
                if "industry_type" in fields and fields.get("industry_type"):
                    edited_key, edited_value = "industry_type", str(fields["industry_type"]) + "（人工复核确认）"
                    fields["industry_type"] = edited_value
                    break
            if edited_key is None:
                step.note("未找到可编辑字段，使用原样提交")
            resp = self.client.post(
                f"/api/agent/sessions/{self.session_id}/submit",
                json={"result_id": self.result_id, "filled_data": content, "confirm": True},
            )
            body = resp.json()
            if resp.status_code != 200 or body.get("code") != 0:
                step.fail(f"submit 失败 http={resp.status_code} body={_short(body)}")
                self.results.append(step)
                return
            data = body.get("data") or {}
            score_after = data.get("confidence_score")
            strategy = data.get("review_strategy")
            if strategy not in ("auto_approve", "sampling_review", "manual_review"):
                step.fail(f"review_strategy 非法：{strategy}")
            else:
                step.ok(f"提交成功：confidence={score_before} → {score_after}，strategy={strategy}")
            edited_list = data.get("manual_edited_fields") or []
            if edited_key and edited_key in edited_list:
                step.ok(f"人工编辑字段留痕：{edited_key}")
            elif edited_key:
                step.fail(f"人工编辑字段未留痕：{edited_key} 不在 {edited_list}")
            rows = self._db(
                step,
                "select confidence_score, review_strategy, "
                "confidence_details->>'confidence_source' as source, "
                "confidence_details->'manual_edited_fields' as edited "
                "from ai_results where result_id=$1",
                (self.result_id,),
            )
            if rows is not None and rows:
                row = rows[0]
                if row.get("source") == "post_edit_recompute":
                    step.ok("DB 确认 confidence_source=post_edit_recompute（已重算）")
                else:
                    step.fail(f"DB confidence_source={row.get('source')}（预期 post_edit_recompute）")
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- S7 多模板批量
    def step7(self) -> None:
        step = StepResult("S7 多模板批量 chat（2 模板 → results 数组 + 各自落库）")
        try:
            stream = consume_chat_sse(self.client, {
                "message": "请根据现场调查记录同时填写这两张表单，计划采样日期为2026-09-18，采样人为李明。",
                "template_ids": [self.t1["template_id"], self.t2["template_id"]],
                "files": [self.material_id],
                "thinking": False,
            })
            if stream.raw_text.strip() and not stream.frames:
                step.fail(f"非 SSE 响应：{_short(stream.raw_text)}")
                self.results.append(step)
                return
            if stream.error_frames:
                step.fail(f"出现 error 帧：{_short(stream.error_frames)}")
            result = stream.result_frame
            if not result:
                step.fail(f"无 result 帧：done={_short(stream.done_frame)}")
                self.results.append(step)
                return
            sid = str((stream.session_frame or {}).get("session_id") or "")
            self.trace_ids.append(str((stream.session_frame or {}).get("trace_id") or ""))
            results = result.get("results")
            if not isinstance(results, list) or len(results) != 2:
                step.fail(f"results 数组长度异常：{len(results) if isinstance(results, list) else results}")
            else:
                step.ok("result 帧 results 数组长度 = 2（顶层字段=首个结果）")
                ids = [str(item.get("result_id")) for item in results]
                step.note(f"两条 result_id={_short([i[:8] for i in ids])}")
                scores = [item.get("confidence_score") for item in results]
                strategies = [item.get("review_strategy") for item in results]
                step.note(f"两条 confidence={scores} strategies={strategies}")
            # DB：该会话新增 2 条 ai_results 且置信度独立
            rows = self._db(
                step,
                "select result_id, template_id, confidence_score, review_strategy, "
                "confidence_details->>'template_name' as tname "
                "from ai_results where session_id=$1 order by created_at",
                (sid,),
            )
            if rows is not None:
                if len(rows) >= 2:
                    step.ok(f"DB 该 session ai_results = {len(rows)} 条")
                    distinct_scores = {(r["template_id"], float(r["confidence_score"])) for r in rows}
                    step.note(f"逐条置信度：{_short([{'tpl': r['tname'], 'score': float(r['confidence_score'])} for r in rows])}")
                    if len({r["result_id"] for r in rows}) == len(rows):
                        step.ok("两条结果独立落库（result_id 唯一）")
                    else:
                        step.fail("result_id 存在重复（未独立落库）")
                    step.note(f"独立置信度组合数：{len(distinct_scores)}")
                else:
                    step.fail(f"DB 该 session ai_results 仅 {len(rows)} 条（预期 ≥2）")
            self._llm_calls(step, self.trace_ids[-1])
        except Exception as exc:  # noqa: BLE001
            step.fail(f"异常 {type(exc).__name__}: {exc}")
        self.results.append(step)

    # ---- 汇总
    def summary(self) -> int:
        failures = 0
        print("\n" + "=" * 72)
        print("E2E 执行汇总")
        print("=" * 72)
        for step in self.results:
            mark = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP"}.get(step.status, step.status)
            print(f"[{mark}] {step.name}")
            for line in step.evidences:
                print(f"    {line}")
            if step.status == "FAIL":
                failures += 1
        print("-" * 72)
        print(f"结果：{len(self.results) - failures} PASS / {failures} FAIL / "
              f"{sum(1 for s in self.results if s.status == 'SKIP')} SKIP")
        return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="会话式智能填报 E2E 真机验证")
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1:8001"))
    parser.add_argument("--skip-db", action="store_true", help="跳过 ai_results 落库直查断言")
    args = parser.parse_args()

    timeout = httpx.Timeout(connect=10.0, read=300.0, write=60.0, pool=10.0)
    with httpx.Client(base_url=args.base_url, timeout=timeout) as client:
        health = client.get("/health")
        print(f"BASE_URL={args.base_url}  /health → http {health.status_code} {_short({}) if False else ''}")
        try:
            print(f"  body: {_short(health.json())}")
        except (ValueError, json.JSONDecodeError):
            print(f"  body(非JSON): {health.text[:200]}")

        runner = E2ERunner(client, skip_db=args.skip_db)
        for step_func in (runner.step1, runner.step2, runner.step3, runner.step4,
                          runner.step5, runner.step6, runner.step7):
            print(f"\n>>> 执行 {step_func.__name__} ...")
            step_func()
        failures = runner.summary()

        # 全程 LLM 计费统计：以 K3 日志总数差值为准（避免 trace 归属口径重复计数）
        final_total = runner._llm_log_total()
        if runner.llm_total_baseline >= 0 and final_total >= 0:
            print(f"LLM 调用总次数（本轮真实计费，日志差值法）：{final_total - runner.llm_total_baseline}")
        else:
            print("LLM 调用总次数：统计不可用（K3 日志接口异常）")
    return min(failures, 250)


if __name__ == "__main__":
    sys.exit(main())
