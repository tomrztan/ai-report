# -*- coding: utf-8 -*-
"""PostgreSQL 集成验证灌数脚本（asyncpg 直连，非 ORM）。

用途：向独立测试库（ai_report）灌入 3~5 万条可复现的模拟业务数据，
供 PG 环境下的接口级动态验证（分页性能 / trace 联查 / 置信度分布 / 报告链路）。

要点：
- 仅连接目标库：DSN 从环境变量 ``DATABASE_URL`` 或 ``--dsn`` 读取；
  脚本不做任何跨库操作，TRUNCATE/DROP 仅作用于下方硬编码白名单表。
- 枚举取值全部来自 ``app/constants.py``（与 schema.sql CHECK 约束一致）。
- 所有业务 UUID 使用 ``uuid5`` 派生（固定 ``--seed`` 可完全复现，重跑不撞唯一键）。
- 批量插入使用 ``executemany``，每批 500~1000 行。
- FK 依赖拓扑顺序：detection_tasks / standards / templates → conversations →
  raw_materials → split_results → ai_results →（thinking/audit/llm 日志）→
  reports → charts/compliance → 资质与服务记录。
- ``--truncate`` 默认不执行；开启后仅清空白名单内的业务表（TRUNCATE ... CASCADE）。

用法（工作目录 backend/）：
    python scripts/seed_pg_testdata.py --rows 40000 --seed 42
    python scripts/seed_pg_testdata.py --rows 40000 --truncate   # 先清空再灌
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import asyncpg

# 保证从任意工作目录运行均可导入 app.constants（backend 根目录入 sys.path）
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from app.constants import (  # noqa: E402  枚举唯一权威来源（与 schema.sql CHECK 一致）
    AnnotationTaskStatus,
    AnnotationType,
    ArchiveStatus,
    AuditOperation,
    CertStatus,
    ChartType,
    ComplianceCheckType,
    DetectionType,
    FeedbackStatus,
    FeedbackType,
    FileType,
    GenerationStatus,
    GenerationType,
    HazardCategory,
    LimitType,
    LogResult,
    OptimizationStatus,
    OptimizationType,
    PersonType,
    ProcessingStatus,
    ReportType,
    ReviewStatus,
    ReviewStrategy,
    StandardStatus,
    StandardSystem,
    StepPhase,
    TaskStatus,
    THINKING_PHASE_ORDER,
    TriggerType,
    VerifyStatus,
)

logger = logging.getLogger("seed_pg_testdata")

# ---------------------------------------------------------------- 灌数规模基准
#: 可缩放大表的基准行数（--rows 40000 时 scale ≈ 1.0，总计约 4.0~4.3 万行）
SCALE_BASE: int = 40_130

#: 允许 TRUNCATE 的白名单（硬编码，仅 ai_report 测试库的业务表；绝不拼接外部输入）
TRUNCATE_TABLES: tuple[str, ...] = (
    "detection_tasks", "templates", "conversations", "raw_materials", "split_results",
    "annotation_tasks", "annotations", "ai_results", "custom_rules", "user_preferences",
    "prompts", "prompt_versions", "prompt_loads", "thinking_records", "agent_teams",
    "audit_logs", "llm_api_logs", "reports", "standards", "standard_limits",
    "template_versions", "report_charts", "archive_checklist_items", "compliance_checks",
    "annotation_quality_checks", "audit_feedbacks", "model_optimization_tasks",
    "model_versions", "org_credentials", "personnel_credentials", "service_records",
)

BATCH_SIZE: int = 800  # executemany 单批行数（500~1000 区间）

# ---------------------------------------------------------------- 中文语料
INDUSTRIES: list[str] = [
    "机械制造", "化工", "矿山", "建材", "电子制造", "纺织服装", "家具制造", "汽车零部件",
    "金属冶炼", "印刷包装", "橡胶塑料", "锂电池制造", "船舶修造", "五金加工", "食品加工",
]

PROCESS_TEMPLATES: list[str] = (
    "车间设{proc}工位，作业人员{proc}过程中接触{factor}，配套{vent}通风设施，"
    "每日作业{hours}小时，岗位定员{headcount}人。"
    "生产线含上料、{proc}、装配、检验四个工序，{proc}环节噪声强度较高，"
    "部分岗位需佩戴防护用品，防护设施每季度维护一次。"
)
PROCESSES: list[str] = ["焊接", "打磨", "喷涂", "冲压", "注塑", "切割", "抛光", "电镀", "清洗", "破碎"]
VENTS: list[str] = ["局部排风", "全面机械通风", "自然通风", "除尘系统", "净化塔"]
HAZARD_FACTORS: list[str] = [
    "电焊烟尘", "砂轮磨尘", "矽尘", "木粉尘", "噪声", "苯", "甲苯", "二甲苯",
    "铅烟", "锰及其无机化合物", "三氯乙烯", "氢氧化钠", "硫酸", "正己烷",
    "紫外辐射", "高温", "手传振动",
]
CLIENT_PREFIXES: list[str] = [
    "华信", "中恒", "金泰", "宏远", "瑞丰", "蓝天", "恒昌", "伟业", "德力", "新纪元",
    "正大", "联合", "长风", "兴华", "凯盛",
]
CLIENT_SUFFIXES: list[str] = [
    "机械制造有限公司", "化工科技有限公司", "矿业有限公司", "建材有限公司",
    "电子科技有限公司", "纺织有限公司", "家具制造有限公司", "汽车零部件有限公司",
    "精密五金有限公司", "新材料有限公司",
]
PERSON_SURNAMES: list[str] = ["王", "李", "张", "刘", "陈", "杨", "赵", "周", "吴", "郑"]
PERSON_GIVEN: list[str] = [
    "伟", "芳", "娜", "敏", "静", "强", "磊", "军", "洋", "勇", "艳", "杰", "涛", "明",
    "超", "秀英", "建国", "建华", "国强", "志强",
]
STAFF_USERS: list[str] = ["user01", "user02", "user03", "user04", "user05", "auditor01", "admin"]
SPLIT_TEXT_TEMPLATES: list[str] = [
    "检测依据 GBZ/T 300.{idx}—2017，样品经{pretreat}处理后，用{instrument}测定{factor}浓度。",
    "第{page}页：现场调查记录显示，{proc}车间共{headcount}名作业人员，岗位接触时间{hours}小时/天。",
    "实验室分析结果：样品编号 SP-{idx}，{factor} 时间加权平均浓度为 {conc:.2f} mg/m3，判定{verdict}。",
    "采样记录：采样点 {point}，采样流量 {flow} L/min，采样时间 {minutes} 分钟，样品完好。",
    "职业病危害因素定期检测报告（{year} 年度）：本次检测覆盖 {headcount} 个岗位、{points} 个采样点。",
]
SPLIT_PRETREATS: list[str] = ["微波消解", "酸解", "溶剂解吸", "活性炭管采集", "滤膜称重"]
INSTRUMENTS: list[str] = ["原子吸收分光光度计", "气相色谱仪", "声级计", "个体采样器", "紫外可见分光光度计"]
VERDICTS: list[str] = ["符合", "不符合", "待复核"]
LLM_MODELS: tuple[tuple[str, str, float], ...] = [
    ("glm-5.3", "https://open.bigmodel.cn/api/paas/v4/chat/completions", 0.70),
    ("deepseek-v4-pro", "https://api.deepseek.com/v1/chat/completions", 0.20),
    ("qwen3.8-vl", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", 0.10),
]
LLM_ERROR_CODES: list[str] = ["timeout", "rate_limited", "parse_failed", "auth_failed"]

#: DBZ 331—2024 5.2.10 归档清单条目（24 条；与业务 seed 的 ARC-01~12 冲突时自动跳过）
ARCHIVE_ITEMS: list[tuple[str, str, bool, str]] = [
    # (item_code, item_name, is_required, match_type)
    ("ARC-01", "检测委托协议书", True, "manual"),
    ("ARC-02", "委托单位营业执照复印件", True, "manual"),
    ("ARC-03", "现场调查资料（含职业病危害因素识别记录）", True, "auto_material"),
    ("ARC-04", "检测方案（含采样计划）", True, "auto_template"),
    ("ARC-05", "现场采样原始记录", True, "auto_template"),
    ("ARC-06", "样品交接单", True, "auto_template"),
    ("ARC-07", "实验室检测原始记录", True, "auto_template"),
    ("ARC-08", "检测报告正本（含签发页）", True, "auto_report"),
    ("ARC-09", "检测报告送达回执", True, "manual"),
    ("ARC-10", "质量控制记录（平行样/空白样/标准物质）", True, "auto_material"),
    ("ARC-11", "仪器检定/校准证书复印件", True, "auto_material"),
    ("ARC-12", "现场采样影像资料", False, "auto_material"),
    ("ARC-13", "职业病危害评价结论与建议", True, "auto_report"),
    ("ARC-14", "委托单位基本情况调查表", True, "auto_template"),
    ("ARC-15", "职业病防护设施调查记录", True, "auto_material"),
    ("ARC-16", "个体防护用品发放与使用记录", False, "auto_material"),
    ("ARC-17", "职业健康检查结果汇总（如委托方提供）", False, "manual"),
    ("ARC-18", "检测任务变更/补充协议", False, "manual"),
    ("ARC-19", "报告三级审核记录", True, "auto_material"),
    ("ARC-20", "标准物质证书与色谱图等图谱", True, "auto_material"),
    ("ARC-21", "采样点布置示意图", True, "auto_material"),
    ("ARC-22", "气象条件记录（温度/气压/风速）", True, "auto_material"),
    ("ARC-23", "分包方资质与分包协议（如有分包）", False, "manual"),
    ("ARC-24", "归档清单与档案移交单", True, "manual"),
]

BUILTIN_STANDARDS: list[tuple[str, str, str, str]] = [
    # (standard_no, name, system, category)
    ("GBZ 1—2010", "工业企业设计卫生标准", "GBZ", "技术规范"),
    ("GBZ 2.1—2019", "工作场所有害因素职业接触限值 第1部分：化学有害因素", "GBZ", "限值"),
    ("GBZ 2.2—2007", "工作场所有害因素职业接触限值 第2部分：物理因素", "GBZ", "限值"),
    ("GBZ 159—2004", "工作场所空气中有害物质监测的采样规范", "GBZ", "采样方法"),
    ("GBZ 188—2014", "职业健康监护技术规范", "GBZ", "技术规范"),
    ("GBZ/T 192.1—2007", "工作场所空气中粉尘测定 第1部分：总粉尘浓度", "GBZ", "检测方法"),
    ("GBZ/T 192.2—2007", "工作场所空气中粉尘测定 第2部分：呼吸性粉尘浓度", "GBZ", "检测方法"),
    ("GBZ/T 189.8—2007", "工作场所物理因素测量 第8部分：噪声", "GBZ", "检测方法"),
    ("GBZ/T 300.1—2017", "工作场所空气有毒物质测定 第1部分：总则", "GBZ", "检测方法"),
    ("GBZ/T 229.1—2010", "工作场所职业病危害作业分级 第1部分：生产性粉尘", "GBZ", "评价"),
    ("GBZ/T 229.2—2010", "工作场所职业病危害作业分级 第2部分：化学物", "GBZ", "评价"),
    ("GBZ/T 229.3—2010", "工作场所职业病危害作业分级 第3部分：高温", "GBZ", "评价"),
    ("GBZ/T 229.4—2012", "工作场所职业病危害作业分级 第4部分：噪声", "GBZ", "评价"),
    ("GB/T 50087—2013", "工业企业噪声控制设计规范", "GB", "技术规范"),
    ("GB/T 18664—2002", "呼吸防护用品的选择、使用与维护", "GB", "技术规范"),
    ("GB 12348—2008", "工业企业厂界环境噪声排放标准", "GB", "限值"),
    ("GBZ 160—2004", "工作场所空气有毒物质测定 总则", "GBZ", "检测方法"),
    ("GBZ/T 206—2007", "密闭空间作业职业危害防护规范", "GBZ", "技术规范"),
    ("NIOSH Pocket Guide to Chemical Hazards", "NIOSH 化学危害袖珍指南", "NIOSH", "限值"),
    ("NIOSH REL Compendium", "NIOSH 推荐接触限值汇编", "NIOSH", "限值"),
    ("OSHA 29 CFR 1910.1000", "OSHA 空气污染物容许接触限值（Z-1 表）", "OSHA", "限值"),
    ("ACGIH TLVs and BEIs", "ACGIH 阈限值与生物接触指数", "ACGIH", "限值"),
    ("EN 689:2018", "工作场所暴露测量策略", "EN", "采样方法"),
    ("EN 482:2012", "工作场所暴露测量化学物质分析性能要求", "EN", "检测方法"),
]


def _uuid(namespace: str, key: str) -> str:
    """确定性 UUID（固定 seed 可复现，重跑不撞唯一键）。"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"seed-pg-testdata:{namespace}:{key}"))


def _mask_id_card(rng: random.Random) -> str:
    """身份证脱敏格式：前 6 位 + 8 个星号 + 后 4 位（质量红线：明文不入库）。"""
    area = f"{rng.randint(110000, 659000):06d}"
    tail = f"{rng.randint(0, 9999):04d}"
    return f"{area}********{tail}"


def _workdays_after(start: date, workdays: int) -> date:
    """自 start 起加 N 个工作日（跳过周末；法定节假日配置不参与灌数口径）。"""
    current = start
    remaining = workdays
    while remaining > 0:
        current = current + timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _rand_dt(rng: random.Random, days_back: int = 180) -> datetime:
    """近 N 天内的随机时间戳（UTC，秒级抖动）。"""
    delta = timedelta(
        days=rng.randint(0, days_back - 1),
        hours=rng.randint(0, 23),
        minutes=rng.randint(0, 59),
        seconds=rng.randint(0, 59),
    )
    return datetime.now(timezone.utc) - delta


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _weighted(rng: random.Random, options: list[tuple[str, float]]) -> str:
    """按 (值, 权重) 加权取值。"""
    values = [item[0] for item in options]
    weights = [item[1] for item in options]
    return rng.choices(values, weights=weights, k=1)[0]


class DataSeeder:
    """灌数执行器：按 FK 拓扑顺序生成并批量插入模拟数据。"""

    def __init__(self, conn: asyncpg.Connection, rng: random.Random, scale: float) -> None:
        self.conn = conn
        self.rng = rng
        self.scale = scale
        # FK 引用池（子表随机取用）
        self.task_ids: list[str] = []
        self.template_ids: list[str] = []
        self.session_ids: list[str] = []
        self.material_ids: list[str] = []
        self.result_ids: list[str] = []
        self.trace_ids: list[str] = []
        self.annotation_task_ids: list[str] = []
        self.generated_report_ids: list[str] = []
        self.org_credential_ids: list[str] = []
        # 会话 → 结果 / trace 映射（thinking_records 关联使用）
        self.session_to_results: dict[str, list[str]] = {}
        self.session_to_trace: dict[str, str] = {}
        self.result_to_trace: dict[str, str] = {}

    def scaled(self, base: int, minimum: int = 1) -> int:
        """按 scale 缩放并取整（至少 minimum 行）。"""
        return max(minimum, round(base * self.scale))

    async def _insert(self, table: str, columns: list[str], rows: list[tuple[Any, ...]],
                      conflict_target: Optional[str] = None) -> int:
        """批量插入（executemany 分批）；JSONB 列由 SQL 中 ::jsonb 转换。

        ``conflict_target`` 为唯一键列（如 "(task_id)"），提供时冲突行跳过（幂等重跑）。
        """
        if not rows:
            return 0
        placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
        conflict_clause = f" ON CONFLICT {conflict_target} DO NOTHING" if conflict_target else ""
        sql = (f'INSERT INTO {table} ({", ".join(columns)}) '
               f'VALUES ({placeholders}){conflict_clause}')
        inserted = 0
        for start in range(0, len(rows), BATCH_SIZE):
            batch = rows[start:start + BATCH_SIZE]
            await self.conn.executemany(sql, batch)
            inserted += len(batch)
            logger.debug("insert_progress | table=%s | rows=%d", table, inserted)
        logger.info("table_seeded | table=%s | rows=%d", table, inserted)
        return inserted

    # ------------------------------------------------------------ 1. 检测任务
    async def seed_detection_tasks(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            task_id = _uuid("detection_tasks", str(i))
            self.task_ids.append(task_id)
            client = f"{self.rng.choice(CLIENT_PREFIXES)}{self.rng.choice(CLIENT_SUFFIXES)}"
            rows.append((
                task_id,
                f"RW{created.strftime('%Y%m%d')}{i + 1:05d}",
                client,
                _weighted(self.rng, [(DetectionType.COMMISSION, 0.5), (DetectionType.PERIODIC, 0.3),
                                     (DetectionType.EVALUATION, 0.15), (DetectionType.OTHER, 0.05)]),
                self.rng.choice(INDUSTRIES),
                PROCESS_TEMPLATES.format(
                    proc=self.rng.choice(PROCESSES), factor=self.rng.choice(HAZARD_FACTORS),
                    vent=self.rng.choice(VENTS), hours=self.rng.randint(6, 12),
                    headcount=self.rng.randint(2, 40),
                ),
                _weighted(self.rng, [(TaskStatus.PENDING, 0.1), (TaskStatus.FILLED, 0.3),
                                     (TaskStatus.REVIEWED, 0.2), (TaskStatus.APPROVED, 0.25),
                                     (TaskStatus.REJECTED, 0.05), (TaskStatus.ARCHIVED, 0.1)]),
                self.rng.choice(STAFF_USERS),
                created,
                created + timedelta(days=self.rng.randint(0, 5)),
            ))
        await self._insert("detection_tasks",
                           ["task_id", "task_no", "client_name", "detection_type", "industry_type",
                            "process_desc", "task_status", "creator_id", "created_at", "updated_at"],
                           rows, conflict_target="(task_id)")

    # ------------------------------------------------------------ 2. 标准库
    async def seed_standards(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            no, name, system, category = BUILTIN_STANDARDS[i % len(BUILTIN_STANDARDS)]
            # 同编号允许不同版本并存：每 8 条出一个新版本
            version = f"v{(i // len(BUILTIN_STANDARDS)) + 1}.0"
            standard_id = _uuid("standards", f"{no}:{version}")
            effective = date(2015 + (i % 10), (i % 12) + 1, (i % 27) + 1)
            status = StandardStatus.ACTIVE.value if i % 5 else StandardStatus.SUPERSEDED.value
            checked_at = _rand_dt(self.rng, 30)
            rows.append((
                standard_id, no, name, system, category,
                f"{name}（测试灌数正文节选）：本标准规定了{category}相关技术要求，适用于职业卫生技术服务机构开展检测与评价工作。",
                version, effective, status,
                _weighted(self.rng, [("import", 0.7), ("sync", 0.2), ("manual", 0.1)]),
                None, f"oh_std_{abs(hash(no)) % 10_0000:06d}",
                checked_at, "无更新",
                "seed", checked_at, checked_at,
            ))
        await self._insert(
            "standards",
            ["standard_id", "standard_no", "name", "standard_system", "category", "content",
             "version", "effective_date", "status", "source_type", "file_path",
             "vector_collection", "last_checked_at", "last_checked_result", "created_by",
             "created_at", "updated_at"],
            rows, conflict_target="(standard_no, version)",
        )

    # ------------------------------------------------------------ 3. 自定义模板 + 全量模板版本
    async def seed_templates(self) -> None:
        """30 个自定义模板（standard_type=custom）；并为库内全部模板补 3 个版本快照。"""
        rows: list[tuple[Any, ...]] = []
        for i in range(30):
            template_id = _uuid("templates", f"custom:{i}")
            self.template_ids.append(template_id)
            schema = {
                "schema_version": "1.0",
                "template_no": f"CUSTOM-{i + 1:03d}",
                "title": f"自定义检测记录表 {i + 1}",
                "placeholder": None,
                "sections": [
                    {"key": "basic_info", "title": "基本信息", "order": 1, "fields": [
                        {"key": "client_name", "label": "用人单位名称", "type": "string", "required": True},
                        {"key": "task_no", "label": "任务编号", "type": "string", "required": True},
                        {"key": "industry_type", "label": "行业类型", "type": "string", "required": False},
                        {"key": "detection_type", "label": "检测类型", "type": "enum",
                         "required": True, "options": ["commission", "periodic", "evaluation", "other"]},
                        {"key": "sampling_date", "label": "采样日期", "type": "date", "required": True},
                    ]},
                    {"key": "sample_items", "title": "样品清单", "order": 2,
                     "table": {"columns": [
                         {"key": "sample_no", "label": "样品编号", "type": "string", "required": True},
                         {"key": "point_name", "label": "采样点", "type": "string", "required": False},
                         {"key": "hazard_factor", "label": "危害因素", "type": "string", "required": False},
                     ], "row_rule": {"dynamic": True, "min_rows": 1}}},
                ],
            }
            created = _rand_dt(self.rng)
            rows.append((
                template_id, f"自定义检测记录表 {i + 1}", "custom", "lab_record",
                _json(schema), "测试灌数自定义模板", 1, None, True, True, "seed",
                created, created,
            ))
        await self._insert(
            "templates",
            ["template_id", "name", "standard_type", "category", "schema_json", "description",
             "version", "file_path", "is_public", "is_active", "created_by", "created_at", "updated_at"],
            rows, conflict_target="(template_id)",
        )
        # 收集库内全部模板（含业务 seed 的 GBZ 331 模板），补版本快照（每模板共 3 版）
        exists = await self.conn.fetch("SELECT template_id, name, schema_json, version FROM templates")
        version_rows: list[tuple[Any, ...]] = []
        for row in exists:
            tid = row["template_id"]
            if tid not in self.template_ids:
                self.template_ids.append(tid)
            current = int(row["version"] or 1)
            for v in range(current + 1, 4):  # 依次补 v2 / v3（存量 v1 由业务 seed 或首版保证）
                version_rows.append((
                    _uuid("template_versions", f"{tid}:{v}"), tid, v, row["name"],
                    _json(row["schema_json"]), "edit", f"测试灌数版本 v{v}（结构微调）", v - 1,
                    v == 3, "seed", _rand_dt(self.rng, 60),
                ))
        await self._insert(
            "template_versions",
            ["version_id", "template_id", "version", "name", "schema_json", "change_type",
             "changelog", "base_version", "is_active", "edited_by", "created_at"],
            version_rows, conflict_target="(template_id, version)",
        )
        # 校正 is_active 唯一性：每个模板仅 v3 生效（与 templates.version=3 对齐，
        # 消除业务 seed 存量 v1 快照与新补 v3 的双 active 冲突）
        await self.conn.execute(
            "UPDATE template_versions SET is_active = (version = 3) "
            "WHERE template_id = ANY($1::varchar[])",
            self.template_ids,
        )
        # templates.version 恒等 active 版本号（P1 关键决策）
        await self.conn.execute("UPDATE templates SET version = 3 WHERE version < 3")
        # 每模板补 v1 快照（业务 seed 未跑时也能独立成立）
        missing = await self.conn.fetch(
            "SELECT t.template_id, t.name, t.schema_json FROM templates t "
            "WHERE NOT EXISTS (SELECT 1 FROM template_versions tv WHERE tv.template_id = t.template_id AND tv.version = 1)"
        )
        rows_v1: list[tuple[Any, ...]] = []
        for row in missing:
            rows_v1.append((
                _uuid("template_versions", f"{row['template_id']}:1"), row["template_id"], 1,
                row["name"], _json(row["schema_json"]), "create", "种子初始版本（灌数补建）", None,
                False, "seed", _rand_dt(self.rng, 90),
            ))
        if rows_v1:
            await self._insert(
                "template_versions",
                ["version_id", "template_id", "version", "name", "schema_json", "change_type",
                 "changelog", "base_version", "is_active", "edited_by", "created_at"],
                rows_v1, conflict_target="(template_id, version)",
            )

    # ------------------------------------------------------------ 4. 会话
    async def seed_conversations(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            session_id = _uuid("conversations", str(i))
            self.session_ids.append(session_id)
            template_id = self.rng.choice(self.template_ids) if self.rng.random() < 0.6 else None
            task_id = self.rng.choice(self.task_ids) if self.rng.random() < 0.5 else None
            thinking = self.rng.random() < 0.55
            messages = [
                {"role": "user", "content": "请根据现场资料帮我把采样计划表填好。", "files": []},
                {"role": "assistant", "content": "好的，正在按模板结构映射字段并填充，请稍候。"},
            ]
            rows.append((
                session_id, self.rng.choice(STAFF_USERS), f"填报会话 {i + 1}",
                template_id, task_id, _json(messages),
                _json({"loaded_prompt_version": None, "filled_ratio": round(self.rng.random(), 2)}),
                thinking,
                _weighted(self.rng, [("active", 0.3), ("closed", 0.55), ("archived", 0.15)]),
                created, created + timedelta(hours=self.rng.randint(1, 48)),
            ))
        await self._insert(
            "conversations",
            ["session_id", "user_id", "title", "template_id", "task_id", "messages", "context",
             "thinking_enabled", "status", "created_at", "updated_at"],
            rows, conflict_target="(session_id)",
        )

    # ------------------------------------------------------------ 5. 原始资料
    async def seed_raw_materials(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        file_types: list[tuple[str, float]] = [(FileType.PDF, 0.45), (FileType.WORD, 0.25),
                                               (FileType.EXCEL, 0.2), (FileType.IMAGE, 0.08),
                                               (FileType.OTHER, 0.02)]
        for i in range(count):
            created = _rand_dt(self.rng)
            material_id = _uuid("raw_materials", str(i))
            self.material_ids.append(material_id)
            file_type = _weighted(self.rng, file_types)
            status = _weighted(self.rng, [(ProcessingStatus.PARSED, 0.82), (ProcessingStatus.PARSING, 0.05),
                                          (ProcessingStatus.UPLOADED, 0.08), (ProcessingStatus.FAILED, 0.05)])
            failed = status == ProcessingStatus.FAILED.value
            rows.append((
                material_id,
                self.rng.choice(self.task_ids) if self.rng.random() < 0.7 else None,
                self.rng.choice(self.session_ids) if self.rng.random() < 0.3 else None,
                f"现场资料_{i + 1:05d}.{file_type}",
                file_type,
                self.rng.randint(20_000, 8_000_000),
                f"./data/uploads/test/material_{i + 1:05d}.{file_type}",
                status,
                None if failed else "（解析正文节选）作业现场存在噪声、粉尘等职业病危害因素，检测依据 GBZ/T 300 系列。",
                "OCR 识别失败：扫描件分辨率不足" if failed else None,
                self.rng.choice(STAFF_USERS),
                created, created,
            ))
        await self._insert(
            "raw_materials",
            ["material_id", "task_id", "session_id", "filename", "file_type", "file_size",
             "file_path", "processing_status", "parsed_content", "error_message",
             "uploaded_by", "uploaded_at", "created_at"],
            rows, conflict_target="(material_id)",
        )

    # ------------------------------------------------------------ 6. 拆分结果
    async def seed_split_results(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        content_types: list[tuple[str, float]] = [("text", 0.3), ("table", 0.28), ("key_value", 0.22),
                                                  ("section", 0.15), ("image", 0.05)]
        for i in range(count):
            ctype = _weighted(self.rng, content_types)
            page = self.rng.randint(1, 30)
            if ctype == "table":
                text = (
                    f"| 样品编号 | 采样点 | 危害因素 | 浓度(mg/m3) | 判定 |\n"
                    f"| SP-{i:05d} | {self.rng.choice(PROCESSES)}车间 | {self.rng.choice(HAZARD_FACTORS)} "
                    f"| {self.rng.uniform(0.1, 20):.2f} | {self.rng.choice(VERDICTS)} |"
                )
                meta = {"rows": 1, "cols": 5, "page_no": page}
            elif ctype == "key_value":
                text = f"检测项目：{self.rng.choice(HAZARD_FACTORS)}；采样方式：个体采样；接触限值：见 GBZ 2.1"
                meta = {"pairs": 3}
            elif ctype == "section":
                text = SPLIT_TEXT_TEMPLATES[i % len(SPLIT_TEXT_TEMPLATES)].format(
                    idx=i % 60 + 1, pretreat=self.rng.choice(SPLIT_PRETREATS),
                    instrument=self.rng.choice(INSTRUMENTS), factor=self.rng.choice(HAZARD_FACTORS),
                    page=page, proc=self.rng.choice(PROCESSES), headcount=self.rng.randint(2, 40),
                    hours=self.rng.randint(6, 12), year=2026, points=self.rng.randint(3, 20),
                    flow=self.rng.uniform(0.5, 5), minutes=self.rng.choice([15, 60, 120]),
                    point=f"P-{i % 30 + 1:02d}", conc=round(self.rng.uniform(0.2, 28), 2),
                    verdict=self.rng.choice(VERDICTS),
                ) + f"（章节：第{page}章 检测结果与分析）"
                meta = {"section_path": f"第{page}章/检测结果"}
            else:
                text = SPLIT_TEXT_TEMPLATES[i % len(SPLIT_TEXT_TEMPLATES)].format(
                    idx=i % 60 + 1, pretreat=self.rng.choice(SPLIT_PRETREATS),
                    instrument=self.rng.choice(INSTRUMENTS), factor=self.rng.choice(HAZARD_FACTORS),
                    page=page, proc=self.rng.choice(PROCESSES), headcount=self.rng.randint(2, 40),
                    hours=self.rng.randint(6, 12), year=2026, points=self.rng.randint(3, 20),
                    flow=self.rng.uniform(0.5, 5), minutes=self.rng.choice([15, 60, 120]),
                    point=f"P-{i % 30 + 1:02d}", conc=round(self.rng.uniform(0.2, 28), 2),
                    verdict=self.rng.choice(VERDICTS),
                )
                meta = {"confidence": round(self.rng.uniform(0.6, 0.99), 2)}
            rows.append((
                _uuid("split_results", str(i)),
                self.rng.choice(self.material_ids),
                ctype, text, _json(meta), page,
                _rand_dt(self.rng),
            ))
        await self._insert(
            "split_results",
            ["split_id", "material_id", "content_type", "content_text", "metadata", "page_no", "created_at"],
            rows, conflict_target="(split_id)",
        )

    # ------------------------------------------------------------ 7. AI 结果（置信度三档）
    async def seed_ai_results(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        gen_types: list[tuple[str, float]] = [
            (GenerationType.FORM, 0.40), (GenerationType.REPORT, 0.15),
            (GenerationType.DETECTION_SCHEME, 0.10), (GenerationType.ITEM_RECOMMEND, 0.08),
            (GenerationType.SAMPLING_METHOD, 0.08), (GenerationType.RESULT_EVALUATION, 0.08),
            (GenerationType.DATA_ANALYSIS, 0.05), (GenerationType.STANDARD_COMPARE, 0.04),
            (GenerationType.OTHER, 0.02),
        ]
        for i in range(count):
            created = _rand_dt(self.rng)
            result_id = _uuid("ai_results", str(i))
            trace_id = _uuid("trace", f"ai:{i}")
            # 置信度三档：≥0.95 自动通过 15% / 0.85~0.94 抽样 25% / <0.85 人工 60%
            bucket = self.rng.random()
            if bucket < 0.15:
                score = round(self.rng.uniform(0.95, 0.9999), 4)
                strategy = ReviewStrategy.AUTO_APPROVE.value
                review_status = ReviewStatus.AUTO_APPROVED.value
                reviewer = None
            elif bucket < 0.40:
                score = round(self.rng.uniform(0.85, 0.9499), 4)
                strategy = ReviewStrategy.SAMPLING_REVIEW.value
                # 抽样审核：半数已人工通过，其余待审
                if self.rng.random() < 0.5:
                    review_status = ReviewStatus.APPROVED.value
                    reviewer = self.rng.choice(STAFF_USERS)
                else:
                    review_status = ReviewStatus.PENDING.value
                    reviewer = None
            else:
                score = round(self.rng.uniform(0.30, 0.8499), 4)
                strategy = ReviewStrategy.MANUAL_REVIEW.value
                roll = self.rng.random()
                if roll < 0.35:
                    review_status = ReviewStatus.PENDING.value
                    reviewer = None
                elif roll < 0.75:
                    review_status = ReviewStatus.APPROVED.value
                    reviewer = self.rng.choice(STAFF_USERS)
                else:
                    review_status = ReviewStatus.REJECTED.value
                    reviewer = self.rng.choice(STAFF_USERS)
            session_id = self.rng.choice(self.session_ids) if self.rng.random() < 0.75 else None
            content = {
                "basic_info": {
                    "client_name": f"{self.rng.choice(CLIENT_PREFIXES)}{self.rng.choice(CLIENT_SUFFIXES)}",
                    "task_no": f"RW{created.strftime('%Y%m')}{i % 10000:04d}",
                    "detection_type": self.rng.choice(DetectionType.values()),
                },
                "sample_items": [
                    {"sample_no": f"SP-{i:04d}", "point_name": f"{self.rng.choice(PROCESSES)}车间",
                     "hazard_factor": self.rng.choice(HAZARD_FACTORS)},
                ],
            }
            details = {
                "entity": round(self.rng.uniform(0.6, 1.0), 3),
                "relation": round(self.rng.uniform(0.6, 1.0), 3),
                "logic": round(self.rng.uniform(0.6, 1.0), 3),
                "completeness": round(self.rng.uniform(0.5, 1.0), 3),
                "missing_fields": [],
            }
            reviewed_at = (created + timedelta(days=self.rng.randint(0, 3))
                           if review_status != ReviewStatus.PENDING.value else None)
            self.result_ids.append(result_id)
            self.trace_ids.append(trace_id)
            self.result_to_trace[result_id] = trace_id
            if session_id:
                self.session_to_results.setdefault(session_id, []).append(result_id)
                self.session_to_trace.setdefault(session_id, trace_id)
            rows.append((
                result_id,
                self.rng.choice(self.task_ids) if self.rng.random() < 0.8 else None,
                session_id,
                self.rng.choice(self.template_ids) if self.rng.random() < 0.7 else None,
                _weighted(self.rng, gen_types),
                _json(content), score, _json(details),
                strategy, review_status, reviewer,
                "字段值与模板不一致，请修正后重新提交" if review_status == ReviewStatus.REJECTED.value else None,
                reviewed_at, trace_id, created,
                reviewed_at or created,
            ))
        await self._insert(
            "ai_results",
            ["result_id", "task_id", "session_id", "template_id", "generation_type", "content",
             "confidence_score", "confidence_details", "review_strategy", "review_status",
             "reviewer_id", "review_comment", "reviewed_at", "trace_id", "created_at", "updated_at"],
            rows, conflict_target="(result_id)",
        )

    # ------------------------------------------------------------ 8. 标注任务与标注数据
    async def seed_annotations(self, task_count: int, annotation_count: int) -> None:
        status_pool = list(AnnotationTaskStatus.values())
        rows: list[tuple[Any, ...]] = []
        completed_ids: list[str] = []
        for i in range(task_count):
            status = self.rng.choice(status_pool)
            annotation_task_id = _uuid("annotation_tasks", str(i))
            if status == AnnotationTaskStatus.REVIEWED.value:
                completed_ids.append(annotation_task_id)
            due = date.today() + timedelta(days=self.rng.randint(-10, 30))
            done = (_rand_dt(self.rng, 30)
                    if status in (AnnotationTaskStatus.COMPLETED.value, AnnotationTaskStatus.REVIEWED.value)
                    else None)
            rows.append((
                annotation_task_id,
                self.rng.choice(self.material_ids),
                self.rng.choice(self.task_ids) if self.rng.random() < 0.5 else None,
                _weighted(self.rng, [(AnnotationType.NER, 0.45), (AnnotationType.RELATION, 0.25),
                                     (AnnotationType.CLASSIFICATION, 0.2), (AnnotationType.OTHER, 0.1)]),
                self.rng.choice(STAFF_USERS), status,
                f"ls-project-{self.rng.randint(1, 50)}" if self.rng.random() < 0.4 else None,
                f"ls-task-{i + 1}" if self.rng.random() < 0.4 else None,
                due, done, _rand_dt(self.rng),
            ))
        await self._insert(
            "annotation_tasks",
            ["annotation_task_id", "material_id", "task_id", "task_type", "assigned_to", "status",
             "label_studio_project_id", "label_studio_task_id", "due_date", "completed_at", "created_at"],
            rows, conflict_target="(annotation_task_id)",
        )
        self.annotation_task_ids = [row[0] for row in rows]

        review_pool = [ReviewStatus.PENDING.value, ReviewStatus.APPROVED.value, ReviewStatus.REJECTED.value]
        rows: list[tuple[Any, ...]] = []
        for i in range(annotation_count):
            created = _rand_dt(self.rng)
            review = self.rng.choices(review_pool, weights=[0.3, 0.55, 0.15], k=1)[0]
            annotation_type = self.rng.choice(AnnotationType.values())
            data: dict[str, Any] = (
                {"entities": [{"start": 12, "end": 20, "label": self.rng.choice(HAZARD_FACTORS),
                               "text": self.rng.choice(HAZARD_FACTORS)}]}
                if annotation_type == AnnotationType.NER.value
                else {"labels": [self.rng.choice(PROCESSES)]}
            )
            rows.append((
                _uuid("annotations", str(i)),
                self.rng.choice(self.task_ids) if self.rng.random() < 0.5 else None,
                self.rng.choice(self.material_ids) if self.rng.random() < 0.8 else None,
                self.rng.choice(self.annotation_task_ids) if self.rng.random() < 0.7 else None,
                annotation_type, _json(data),
                round(self.rng.uniform(0.5, 1.0), 3),
                f"ls-result-{i + 1}" if self.rng.random() < 0.4 else None,
                review,
                self.rng.choice(STAFF_USERS) if review != ReviewStatus.PENDING.value else None,
                created + timedelta(days=1) if review != ReviewStatus.PENDING.value else None,
                created,
            ))
        await self._insert(
            "annotations",
            ["annotation_id", "task_id", "material_id", "annotation_task_id", "annotation_type",
             "annotation_data", "confidence", "label_studio_result_id", "review_status",
             "reviewed_by", "reviewed_at", "created_at"],
            rows, conflict_target="(annotation_id)",
        )

    # ------------------------------------------------------------ 9. 思考过程（七阶段轮转）
    async def seed_thinking_records(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        i = 0
        sessions = self.session_ids[:]
        self.rng.shuffle(sessions)
        while i < count and sessions:
            for session_id in sessions:
                if i >= count:
                    break
                base_trace = self.session_to_trace.get(session_id) or _uuid("trace", f"th:{i}")
                results = self.session_to_results.get(session_id, [])
                for step_seq, phase in enumerate(THINKING_PHASE_ORDER):
                    if i >= count:
                        break
                    created = _rand_dt(self.rng)
                    result_id = (
                        results[0] if results and phase == StepPhase.GENERATION.value
                        else (results[0] if results and self.rng.random() < 0.2 else None)
                    )
                    rows.append((
                        _uuid("thinking_records", str(i)),
                        session_id, result_id,
                        self.result_to_trace.get(result_id, base_trace) if result_id else base_trace,
                        step_seq, phase,
                        f"{phase}：处理 {self.rng.randint(1, 40)} 个字段/片段",
                        json.dumps({"note": "测试灌数步骤详情", "hit_fragments": self.rng.randint(0, 12)},
                                   ensure_ascii=False),
                        _json({"duration_ratio": round(self.rng.random(), 2)}),
                        "completed" if self.rng.random() > 0.03 else "failed",
                        self.rng.randint(80, 8000),
                        created,
                    ))
                    i += 1
            sessions = sessions[len(sessions) // 3:] if sessions else []  # 部分会话生成多轮
        await self._insert(
            "thinking_records",
            ["record_id", "session_id", "result_id", "trace_id", "step_seq", "step_phase",
             "step_content", "detail", "metadata", "status", "duration_ms", "created_at"],
            rows, conflict_target="(record_id)",
        )

    # ------------------------------------------------------------ 10. 审核日志
    async def seed_audit_logs(self, count: int) -> None:
        review_ops: list[tuple[str, float]] = [
            (AuditOperation.SUBMIT_REVIEW, 0.3), (AuditOperation.AUTO_APPROVE, 0.15),
            (AuditOperation.APPROVE, 0.2), (AuditOperation.REJECT, 0.08),
            (AuditOperation.RETURN, 0.07), (AuditOperation.RECHECK, 0.08),
            (AuditOperation.RETRY, 0.05), (AuditOperation.ARCHIVE, 0.07),
        ]
        task_ops: list[str] = [AuditOperation.TASK_CREATE, AuditOperation.TASK_UPDATE,
                               AuditOperation.TASK_DELETE]
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            is_review_log = self.rng.random() < 0.7 and self.result_ids
            if is_review_log:
                result_id = self.rng.choice(self.result_ids)
                trace_id = self.result_to_trace.get(result_id) or _uuid("trace", f"al:{i}")
                operation = _weighted(self.rng, review_ops)
                form_id = None
                bill_no = None
            else:
                result_id = None
                trace_id = _uuid("trace", f"al:{i}")
                task_no = f"RW{_rand_dt(self.rng).strftime('%Y%m')}{self.rng.randint(1, 99999):05d}"
                operation = self.rng.choice(task_ops)
                form_id = None
                bill_no = task_no
            result = _weighted(self.rng, [(LogResult.SUCCESS, 0.86), (LogResult.PENDING, 0.1),
                                          (LogResult.FAILED, 0.04)])
            rows.append((
                _uuid("audit_logs", str(i)),
                result_id, form_id, bill_no, operation,
                _weighted(self.rng, [(TriggerType.AUTO, 0.35), (TriggerType.MANUAL, 0.4),
                                     (TriggerType.SAMPLING, 0.1), (TriggerType.SCHEDULED, 0.08),
                                     (TriggerType.API, 0.07)]),
                "system" if self.rng.random() < 0.3 else self.rng.choice(STAFF_USERS),
                self.rng.randint(0, 3),
                result,
                "LLM 响应解析失败，已重试" if result == LogResult.FAILED.value else None,
                self.rng.randint(100, 4000),
                trace_id, created,
            ))
        await self._insert(
            "audit_logs",
            ["audit_id", "result_id", "form_id", "bill_no", "operation", "trigger_type",
             "operator_id", "retry_count", "result", "error_message", "duration_ms",
             "trace_id", "created_at"],
            rows, conflict_target="(audit_id)",
        )

    # ------------------------------------------------------------ 11. LLM API 日志
    async def seed_llm_logs(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            trace_id = self.rng.choice(self.trace_ids) if self.trace_ids and self.rng.random() < 0.8 \
                else _uuid("trace", f"llm:{i}")
            model, endpoint = self.rng.choices(
                [(m, e) for m, e, _ in LLM_MODELS],
                weights=[w for _, _, w in LLM_MODELS], k=1)[0]
            success = self.rng.random() < 0.92
            latency = self.rng.randint(200, 8000)
            prompt_tokens = self.rng.randint(300, 8000)
            completion_tokens = self.rng.randint(50, 2000)
            request_payload = {
                "model": model,
                "messages": [{"role": "system", "content": "（系统提示词，已脱敏截断）…"},
                             {"role": "user", "content": f"请抽取以下文本中的字段：现场采样记录 SP-{i}（截断）"}],
                "temperature": 0.15, "max_tokens": 4096,
            }
            success_snippet = json.dumps(
                {"client_name": f"华信机械制造有限公司（截断 {i}）"}, ensure_ascii=False)
            response_payload = (
                {"choices": [{"message": {"content": success_snippet}}], "truncated": True}
                if success else {"error": {"code": self.rng.choice(LLM_ERROR_CODES)}}
            )
            rows.append((
                _uuid("llm_api_logs", str(i)),
                trace_id, model, endpoint,
                _json(request_payload), _json(response_payload),
                latency,
                _json({"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                       "total_tokens": prompt_tokens + completion_tokens}),
                success,
                None if success else self.rng.choice(LLM_ERROR_CODES),
                self.rng.randint(0, 2) if not success else 0,
                f"192.168.1.{self.rng.randint(2, 254)}",
                created,
            ))
        await self._insert(
            "llm_api_logs",
            ["log_id", "trace_id", "model", "endpoint", "request_payload", "response_payload",
             "duration_ms", "token_usage", "biz_success", "error_code", "retry_seq",
             "client_ip", "created_at"],
            rows, conflict_target="(log_id)",
        )

    # ------------------------------------------------------------ 12. 报告 / 图表 / 合规检查
    async def seed_reports(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        status_pool: list[tuple[str, float]] = [
            (GenerationStatus.GENERATED, 0.85), (GenerationStatus.FAILED, 0.05),
            (GenerationStatus.GENERATING, 0.05), (GenerationStatus.PENDING, 0.05),
        ]
        format_pool: list[tuple[str, float]] = [("pdf", 0.6), ("docx", 0.25), ("xlsx", 0.15)]
        for i in range(count):
            created = _rand_dt(self.rng)
            report_id = _uuid("reports", str(i))
            status = _weighted(self.rng, status_pool)
            file_format = _weighted(self.rng, format_pool)
            generated = status == GenerationStatus.GENERATED.value
            generated_at = created + timedelta(minutes=self.rng.randint(1, 30)) if generated else None
            if generated:
                self.generated_report_ids.append(report_id)
            rows.append((
                report_id,
                self.rng.choice(self.task_ids), self.rng.choice(self.template_ids),
                self.rng.choice(self.result_ids) if self.rng.random() < 0.6 else None,
                _weighted(self.rng, [(ReportType.DETECTION_REPORT, 0.7), (ReportType.SAMPLING_PLAN, 0.12),
                                     (ReportType.SAMPLE_HANDOVER, 0.08), (ReportType.LAB_RECORD, 0.05),
                                     (ReportType.COMPLIANCE_REPORT, 0.05)]),
                f"职业卫生检测报告（灌数 {i + 1}）",
                status, file_format,
                f"./data/reports/{report_id}.{file_format}" if generated else None,
                self.rng.randint(80_000, 6_000_000) if generated else None,
                _json({"renderer": "fallback", "note": "测试灌数内容快照"}),
                1, True,
                self.rng.choice(STAFF_USERS), generated_at,
                self.rng.choice(self.trace_ids) if self.trace_ids else _uuid("trace", f"rp:{i}"),
                created, generated_at or created,
            ))
        await self._insert(
            "reports",
            ["report_id", "task_id", "template_id", "result_id", "report_type", "title",
             "generation_status", "file_format", "file_path", "file_size", "content", "version",
             "is_latest", "generated_by", "generated_at", "trace_id", "created_at", "updated_at"],
            rows, conflict_target="(report_id)",
        )

    async def seed_report_charts(self, count: int) -> None:
        if not self.generated_report_ids:
            return
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            chart_type = self.rng.choice([ChartType.BAR, ChartType.LINE, ChartType.PIE])
            rows.append((
                _uuid("report_charts", str(i)),
                self.rng.choice(self.generated_report_ids),
                self.rng.choice(self.task_ids),
                chart_type,
                f"{self.rng.choice(HAZARD_FACTORS)}检测结果对比图 {i + 1}",
                i % 10, _json({"x_axis": "sample_no", "y_axis": "concentration", "threshold_line": True}),
                _json({"series": [{"name": "浓度", "values": [round(self.rng.uniform(0.1, 15), 2)
                                                              for _ in range(5)]}]}),
                f"./data/charts/test/chart_{i + 1}.png", "png", 1300, 800,
                GenerationStatus.GENERATED.value, None, "system",
                created + timedelta(seconds=30),
                self.rng.choice(self.trace_ids) if self.trace_ids else _uuid("trace", f"ch:{i}"),
                created,
            ))
        await self._insert(
            "report_charts",
            ["chart_id", "report_id", "task_id", "chart_type", "title", "chart_seq", "chart_config",
             "data_snapshot", "image_path", "image_format", "image_width", "image_height",
             "generation_status", "error_message", "generated_by", "generated_at", "trace_id", "created_at"],
            rows, conflict_target="(chart_id)",
        )

    async def seed_compliance_checks(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            check_type = _weighted(self.rng, [(ComplianceCheckType.CONTENT, 0.5),
                                              (ComplianceCheckType.SIGNATURE, 0.2),
                                              (ComplianceCheckType.ARCHIVE, 0.3)])
            has_report = check_type != ComplianceCheckType.ARCHIVE.value and self.generated_report_ids
            total = 12 if check_type == ComplianceCheckType.ARCHIVE.value else self.rng.randint(8, 14)
            passed_items = self.rng.randint(max(1, total - 4), total)
            passed = passed_items == total
            issues = [] if passed else [
                {"field": "sampling_date", "message": "必填要素缺失", "severity": "error"},
            ]
            rows.append((
                _uuid("compliance_checks", str(i)),
                self.rng.choice(self.generated_report_ids) if has_report else None,
                self.rng.choice(self.task_ids),
                check_type,
                {"content": "5.2.8.4", "signature": "5.2.9", "archive": "5.2.10"}[check_type],
                f"ARC-v{self.rng.randint(1, 3)}" if check_type == ComplianceCheckType.ARCHIVE.value else None,
                passed, total, passed_items, round(passed_items / total, 4),
                _json([{"item_code": f"ARC-{j + 1:02d}", "present": j < passed_items}
                       for j in range(min(total, 6))]),
                _json(issues),
                "system", created,
                self.rng.choice(self.trace_ids) if self.trace_ids else _uuid("trace", f"cc:{i}"),
                created,
            ))
        await self._insert(
            "compliance_checks",
            ["check_id", "report_id", "task_id", "check_type", "rule_no", "checklist_version",
             "passed", "total_items", "passed_items", "complete_ratio", "result", "issues",
             "checked_by", "checked_at", "trace_id", "created_at"],
            rows, conflict_target="(check_id)",
        )

    # ------------------------------------------------------------ 13. 归档清单（固定 24 条）
    async def seed_archive_checklist(self) -> None:
        rows: list[tuple[Any, ...]] = []
        for sort_no, (code, name, required, match_type) in enumerate(ARCHIVE_ITEMS, start=1):
            rows.append((
                _uuid("archive_checklist_items", code), code, name, "5.2.10", required,
                sort_no, match_type, _json({"min_count": 1}), True,
                _rand_dt(self.rng), _rand_dt(self.rng, 30),
            ))
        # 幂等：UNIQUE(item_code) 冲突时跳过（业务 seed 的 ARC-01~12 优先保留）
        inserted = 0
        checklist_columns = ["item_id", "item_code", "item_name", "clause_no", "is_required",
                             "sort_no", "match_type", "match_rule", "is_active",
                             "created_at", "updated_at"]
        placeholders = ", ".join(f"${i + 1}" for i in range(len(checklist_columns)))
        sql = (
            f'INSERT INTO archive_checklist_items ({", ".join(checklist_columns)}) '
            f'VALUES ({placeholders}) ON CONFLICT (item_code) DO NOTHING'
        )
        for row in rows:
            result = await self.conn.execute(sql, *row)
            inserted += 1 if result.endswith("1") else 0
        logger.info("table_seeded | table=archive_checklist_items | rows=%d (new)", inserted)

    # ------------------------------------------------------------ 14. 审核反馈
    async def seed_audit_feedbacks(self, count: int) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(count):
            created = _rand_dt(self.rng)
            status = _weighted(self.rng, [(FeedbackStatus.OPEN, 0.4), (FeedbackStatus.APPLIED, 0.4),
                                          (FeedbackStatus.DISMISSED, 0.2)])
            feedback_type = self.rng.choice(FeedbackType.values())
            handled = status != FeedbackStatus.OPEN.value
            rows.append((
                _uuid("audit_feedbacks", str(i)),
                self.rng.choice(self.result_ids) if self.result_ids and self.rng.random() < 0.85 else None,
                self.rng.choice(self.task_ids) if self.rng.random() < 0.7 else None,
                None,
                feedback_type,
                "basic_info.sampling_date" if feedback_type == FeedbackType.FIELD_ERROR.value else None,
                self.rng.choice(["error", "warning", "info"]),
                _json({"value": "2026-13-01"}), _json({"value": "2026-01-13"}),
                _json(self.rng.sample(["unit_wrong", "standard_outdated", "ocr_noise",
                                       "field_missed", "format_drift"], k=self.rng.randint(1, 3))),
                "采样日期月份与日期填写颠倒，请按原始记录修正。",
                "字段映射提示词需强化日期格式归一化约束。" if feedback_type == FeedbackType.FIELD_ERROR.value else None,
                status,
                self.rng.choice(STAFF_USERS),
                self.rng.choice(STAFF_USERS) if handled else None,
                created + timedelta(days=self.rng.randint(0, 5)) if handled else None,
                self.rng.choice(self.trace_ids) if self.trace_ids else _uuid("trace", f"fb:{i}"),
                created, created,
            ))
        await self._insert(
            "audit_feedbacks",
            ["feedback_id", "result_id", "task_id", "audit_log_id", "feedback_type", "error_field",
             "error_severity", "original_value", "corrected_value", "error_tags",
             "feedback_comment", "optimization_suggestion", "status", "reviewer_id",
             "handled_by", "handled_at", "trace_id", "created_at", "updated_at"],
            rows, conflict_target="(feedback_id)",
        )

    # ------------------------------------------------------------ 15. 标注质量检查
    async def seed_annotation_quality_checks(self, count: int) -> None:
        if not self.annotation_task_ids:
            return
        rows: list[tuple[Any, ...]] = []
        check_types = ["spec_check", "consistency_check", "quality_score"]
        methods = ["rule_engine", "cohen_kappa", "fleiss_kappa", "cross_annotation", "llm_review"]
        for i in range(count):
            created = _rand_dt(self.rng)
            kappa = round(self.rng.uniform(0.55, 0.99), 3)
            quality = round(self.rng.uniform(0.6, 0.99), 3)
            rows.append((
                _uuid("annotation_quality_checks", str(i)),
                self.rng.choice(self.annotation_task_ids),
                check_types[i % 3], self.rng.choice(methods),
                self.rng.randint(30, 200), self.rng.randint(0, 8),
                kappa if i % 3 == 1 else None,
                round(self.rng.uniform(0.7, 1.0), 3) if i % 3 != 0 else None,
                quality if i % 3 == 2 else None,
                quality >= 0.85 if i % 3 == 2 else None,
                _json({"note": "测试灌数检查明细"}), "system", created,
                self.rng.choice(self.trace_ids) if self.trace_ids else _uuid("trace", f"aqc:{i}"),
                created,
            ))
        await self._insert(
            "annotation_quality_checks",
            ["check_id", "annotation_task_id", "check_type", "method", "sample_size",
             "issue_count", "kappa", "agreement_ratio", "quality_score", "passed", "result",
             "checked_by", "checked_at", "trace_id", "created_at"],
            rows, conflict_target="(check_id)",
        )

    # ------------------------------------------------------------ 16. 模型优化任务与版本（固定量）
    async def seed_optimizations(self) -> None:
        rows: list[tuple[Any, ...]] = []
        for i in range(12):
            created = _rand_dt(self.rng, 90)
            status = self.rng.choice(list(OptimizationStatus.values()))
            done = status in (OptimizationStatus.COMPLETED.value, OptimizationStatus.FAILED.value)
            started = created + timedelta(days=1) if status != OptimizationStatus.PENDING.value else None
            completed = started + timedelta(days=self.rng.randint(1, 5)) if done else None
            opt_id = _uuid("model_optimization_tasks", str(i))
            rows.append((
                opt_id,
                f"反馈专项分析任务 {i + 1}（{created.strftime('%Y-%m')}）",
                self.rng.choice(list(OptimizationType.values())),
                status,
                _weighted(self.rng, [(TriggerType.MANUAL, 0.5), (TriggerType.SCHEDULED, 0.2),
                                     (TriggerType.API, 0.2)]),
                created - timedelta(days=30), created, self.rng.randint(50, 500),
                _json({"top_issue": "field_error", "error_rate": round(self.rng.uniform(0.05, 0.3), 3)}),
                f"./data/datasets/export_{i + 1}.jsonl" if done else None,
                self.rng.randint(100, 2000) if done else None,
                _json({"avg_confidence": 0.78, "manual_review_ratio": 0.55}),
                _json({"avg_confidence": 0.86, "manual_review_ratio": 0.42}) if done else _json({}),
                "建议按错误标签加权采样生成下一版数据集。" if done else None,
                started, completed, "admin",
                _uuid("trace", f"opt:{i}"), created, completed or created,
            ))
        await self._insert(
            "model_optimization_tasks",
            ["optimization_id", "title", "optimization_type", "status", "trigger_type",
             "feedback_from", "feedback_to", "feedback_count", "source_stats", "dataset_path",
             "dataset_size", "baseline_metrics", "result_metrics", "conclusion", "started_at",
             "completed_at", "created_by", "trace_id", "created_at", "updated_at"],
            rows, conflict_target="(optimization_id)",
        )
        v_rows: list[tuple[Any, ...]] = []
        opt_ids = [row[0] for row in rows]
        for i in range(15):
            vtype = self.rng.choice(["prompt", "dataset", "model"])
            target = self.rng.choice(self.template_ids[:5]) if vtype == "prompt" else f"ds-{i % 5}"
            version = f"v1.{i % 3}.{i % 2}"
            created = _rand_dt(self.rng, 90)
            v_rows.append((
                _uuid("model_versions", f"{vtype}:{target}:{version}"),
                self.rng.choice(opt_ids),
                vtype, target, version,
                "灌数版本记录（指标为模拟值）",
                _json({"avg_confidence": round(self.rng.uniform(0.7, 0.95), 3)}),
                f"./data/datasets/{target}.jsonl" if vtype == "dataset" else None,
                _json({"samples": self.rng.randint(100, 2000), "masked": True}),
                i == 0, "admin", created,
            ))
        # 幂等：UNIQUE(version_type, target, version) 冲突跳过
        sql = (
            "INSERT INTO model_versions (model_version_id, optimization_id, version_type, target, "
            "version, changelog, metrics, artifact_path, dataset_manifest, is_active, created_by, "
            "created_at) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) "
            "ON CONFLICT (version_type, target, version) DO NOTHING"
        )
        for row in v_rows:
            await self.conn.execute(sql, *row)
        logger.info("table_seeded | table=model_versions | rows=%d (attempted)", len(v_rows))

    # ------------------------------------------------------------ 17. 机构/人员资质与服务记录
    async def seed_credentials(self, org_count: int, person_count: int, record_count: int) -> None:
        verify_pool = list(VerifyStatus.values())
        org_rows: list[tuple[Any, ...]] = []
        for i in range(org_count):
            issue = date(2020 + i % 5, (i % 12) + 1, (i % 27) + 1)
            expiry = date(2027 + i % 3, (i % 12) + 1, (i % 27) + 1)
            verify = self.rng.choices(verify_pool, weights=[0.05, 0.75, 0.1, 0.1], k=1)[0]
            org_rows.append((
                _uuid("org_credentials", str(i)),
                f"{self.rng.choice(CLIENT_PREFIXES)}职业卫生技术服务有限公司 {i + 1}",
                f"91{self.rng.randint(10**13, 10**14 - 1)}",
                f"（京）职卫技字（{2020 + i % 5}）第{i + 1:03d}号",
                self.rng.choice(["grade_a", "grade_b", "grade_c", "other"]),
                _json(self.rng.sample(["定期检测", "现状评价", "建设项目职业病危害评价",
                                       "职业病防护设施检测"], k=3)),
                "省级卫生健康主管部门", issue, expiry,
                f"{self.rng.choice(PERSON_SURNAMES)}{self.rng.choice(PERSON_GIVEN)}",
                verify,
                _rand_dt(self.rng, 60) if verify != VerifyStatus.PENDING.value else None,
                _json({"passed": verify == VerifyStatus.VERIFIED.value,
                       "checked_items": ["qualification_valid", "scope_covered"]}),
                f"./data/uploads/test/org_cert_{i + 1}.pdf", None, "seed",
                _rand_dt(self.rng), _rand_dt(self.rng, 30),
            ))
        await self._insert(
            "org_credentials",
            ["credential_id", "org_name", "org_code", "qualification_no", "qualification_level",
             "business_scope", "issued_by", "issue_date", "expiry_date", "legal_rep",
             "verify_status", "verified_at", "verify_result", "cert_file_path", "remark",
             "created_by", "created_at", "updated_at"],
            org_rows, conflict_target="(credential_id)",
        )
        self.org_credential_ids = [row[0] for row in org_rows]

        cert_pool = list(CertStatus.values())
        person_rows: list[tuple[Any, ...]] = []
        for i in range(person_count):
            issue = date(2021 + i % 4, (i % 12) + 1, (i % 27) + 1)
            expiry = date(2026 + i % 3, (i % 12) + 1, (i % 27) + 1)
            status = self.rng.choices(cert_pool, weights=[0.7, 0.15, 0.1, 0.05], k=1)[0]
            verify = VerifyStatus.VERIFIED.value if self.rng.random() < 0.8 else VerifyStatus.PENDING.value
            person_rows.append((
                _uuid("personnel_credentials", str(i)),
                self.rng.choice(self.org_credential_ids),
                f"{self.rng.choice(PERSON_SURNAMES)}{self.rng.choice(PERSON_GIVEN)}",
                _mask_id_card(self.rng),
                self.rng.choice(list(PersonType.values())),
                "职业卫生技术服务人员培训合格证",
                f"CERT-{2021 + i % 4}-{i + 1:05d}",  # UNIQUE(cert_no)
                self.rng.choice(["高级工程师", "中级工程师", "助理工程师"]),
                self.rng.choice(["卫生工程", "分析化学", "职业卫生评价", "预防医学"]),
                issue, expiry, status, verify,
                _rand_dt(self.rng, 60) if verify == VerifyStatus.VERIFIED.value else None,
                _json({"passed": verify == VerifyStatus.VERIFIED.value,
                       "checked_items": ["cert_valid", "cert_authentic", "scope_match"]}),
                f"./data/uploads/test/person_cert_{i + 1}.pdf", None, "seed",
                _rand_dt(self.rng), _rand_dt(self.rng, 30),
            ))
        await self._insert(
            "personnel_credentials",
            ["person_id", "org_credential_id", "person_name", "id_card_masked", "person_type",
             "cert_name", "cert_no", "cert_level", "specialty", "issue_date", "expiry_date",
             "cert_status", "verify_status", "verified_at", "verify_result", "cert_file_path",
             "remark", "created_by", "created_at", "updated_at"],
            person_rows, conflict_target="(cert_no)",
        )

        archive_pool: list[tuple[str, float]] = [(ArchiveStatus.ARCHIVED, 0.5),
                                                 (ArchiveStatus.PENDING_ARCHIVING, 0.35),
                                                 (ArchiveStatus.OVERDUE, 0.15)]
        record_rows: list[tuple[Any, ...]] = []
        for i in range(record_count):
            service_date = date.today() - timedelta(days=self.rng.randint(30, 200))
            issued = datetime.combine(service_date + timedelta(days=self.rng.randint(3, 15)),
                                      time(10, 0), tzinfo=timezone.utc)
            deadline = _workdays_after(issued.date(), 20)  # 20 个工作日归档时限
            status = _weighted(self.rng, archive_pool)
            archived = (datetime.combine(deadline + timedelta(days=self.rng.randint(-5, 30)),
                                         time(15, 0), tzinfo=timezone.utc)
                        if status == ArchiveStatus.ARCHIVED.value else None)
            overdue_days = max(0, (date.today() - deadline).days) if status == ArchiveStatus.OVERDUE.value else None
            record_rows.append((
                _uuid("service_records", str(i)),
                f"FW{service_date.strftime('%Y%m')}{i + 1:05d}",  # UNIQUE(service_no)
                self.rng.choice(self.task_ids) if self.rng.random() < 0.8 else None,
                self.rng.choice(self.org_credential_ids) if self.org_credential_ids else None,
                self.rng.choice(DetectionType.values()),
                f"{self.rng.choice(CLIENT_PREFIXES)}{self.rng.choice(CLIENT_SUFFIXES)}",
                service_date, issued, deadline, status, archived,
                f"档案盒 A-{i % 40 + 1:02d}" if archived else None,
                self.rng.randint(5, 60) if archived else None, overdue_days,
                None,
                _uuid("trace", f"sr:{i}"), "seed",
                datetime.combine(service_date, time(9, 0), tzinfo=timezone.utc),
                archived or datetime.combine(service_date, time(9, 0), tzinfo=timezone.utc),
            ))
        await self._insert(
            "service_records",
            ["record_id", "service_no", "task_id", "org_credential_id", "service_type",
             "client_name", "service_date", "report_issued_at", "archive_deadline",
             "archive_status", "archived_at", "archive_location", "materials_count",
             "overdue_days", "remark", "trace_id", "created_by", "created_at", "updated_at"],
            record_rows, conflict_target="(service_no)",
        )

    # ------------------------------------------------------------ 18. 校验规则 / 偏好 / 提示词加载
    async def seed_aux_tables(self) -> None:
        # custom_rules：挂自定义模板
        rows: list[tuple[Any, ...]] = []
        for i in range(30):
            template_id = self.template_ids[i % len(self.template_ids)] if self.template_ids else None
            rows.append((
                _uuid("custom_rules", str(i)), template_id,
                f"规则 {i + 1}：必填字段非空", "$.basic_info.client_name != ''",
                self.rng.choice(["error", "warning", "info"]),
                "必填字段不能为空（灌数规则）", self.rng.random() < 0.9, _rand_dt(self.rng),
            ))
        await self._insert(
            "custom_rules",
            ["rule_id", "template_id", "name", "expression", "severity", "message",
             "is_active", "created_at"],
            rows, conflict_target="(rule_id)",
        )
        # user_preferences：40 个固定用户
        rows = []
        for i in range(40):
            user = f"user{i + 1:02d}"
            created = _rand_dt(self.rng)
            rows.append((
                user,
                _json({"thinking_mode_default": self.rng.random() < 0.5,
                       "common_industry": self.rng.choice(INDUSTRIES)}),
                self.rng.choice(self.template_ids) if self.template_ids and self.rng.random() < 0.7 else None,
                created, created,
            ))
        await self._insert(
            "user_preferences",
            ["user_id", "preferences_json", "default_template_id", "created_at", "updated_at"],
            rows, conflict_target="(user_id)",
        )
        # prompt_loads：依赖业务 seed 的 prompts/prompt_versions（未灌则跳过）
        prompt_rows = await self.conn.fetch(
            "SELECT p.prompt_id, v.version_id FROM prompts p "
            "JOIN prompt_versions v ON v.prompt_id = p.prompt_id AND v.is_active LIMIT 10"
        )
        if prompt_rows:
            rows = []
            for i in range(150):
                pair = prompt_rows[i % len(prompt_rows)]
                session_id = self.rng.choice(self.session_ids)
                loaded = _rand_dt(self.rng)
                released = loaded + timedelta(hours=self.rng.randint(1, 24)) if self.rng.random() < 0.6 else None
                rows.append((
                    _uuid("prompt_loads", str(i)), pair["prompt_id"], pair["version_id"],
                    session_id, loaded, released,
                ))
            await self._insert(
                "prompt_loads",
                ["load_id", "prompt_id", "version_id", "session_id", "loaded_at", "released_at"],
                rows, conflict_target="(load_id)",
            )
        else:
            logger.warning("prompt_loads_skipped | reason=prompts_empty（请先运行 python -m seeds.runner）")


async def print_summary(conn: asyncpg.Connection) -> int:
    """打印各表行数摘要，返回总行数。"""
    order = list(TRUNCATE_TABLES)
    print("\n===== 灌数结果摘要（表 : 行数）=====")
    total = 0
    for table in order:
        count = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")  # noqa: S608 - 表名来自硬编码白名单
        total += count or 0
        print(f"{table:<32} {count:>8}")
    print("-" * 42)
    print(f"{'TOTAL':<32} {total:>8}")
    return total


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="职业卫生智能管理系统 PG 测试数据灌入脚本")
    parser.add_argument("--rows", type=int, default=40_000,
                        help="总规模目标（30000~50000，默认 40000）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子（默认 42，数据可复现）")
    parser.add_argument("--truncate", action="store_true",
                        help="灌数前清空白名单业务表（仅 ai_report 测试库；默认不执行）")
    parser.add_argument("--dsn", type=str, default=None,
                        help="asyncpg DSN 覆盖（默认读环境变量 DATABASE_URL）")
    return parser.parse_args()


def _read_env_database_url() -> str:
    """从 backend/.env 读取 DATABASE_URL（环境变量未设置时的回退）。"""
    env_path = os.path.join(_BACKEND_ROOT, ".env")
    if not os.path.exists(env_path):
        return ""
    try:
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError as exc:
        logger.warning("env_file_read_failed | error=%s", exc)
    return ""


def resolve_dsn(args_dsn: Optional[str]) -> str:
    """从 --dsn、环境变量 DATABASE_URL 或 backend/.env 解析 asyncpg DSN（scheme 规范化）。"""
    raw = args_dsn or os.environ.get("DATABASE_URL") or _read_env_database_url()
    if not raw:
        raise SystemExit("未提供 DSN：请设置 DATABASE_URL 环境变量、配置 backend/.env 或使用 --dsn")
    parts = urlsplit(raw)
    if parts.scheme not in ("postgresql", "postgres", "postgresql+asyncpg"):
        raise SystemExit(f"DATABASE_URL scheme 不受支持：{parts.scheme}（仅支持 PostgreSQL）")
    # asyncpg 使用 postgresql:// scheme（驱动由 connect() 决定）
    return urlunsplit(("postgresql", parts.netloc, parts.path, parts.query, parts.fragment))


def safe_dsn(dsn: str) -> str:
    """日志用 DSN（隐藏密码）。"""
    parts = urlsplit(dsn)
    host = parts.hostname or "?"
    port = parts.port or 5432
    db = (parts.path or "/").lstrip("/")
    return f"postgresql://***@{host}:{port}/{db}"


async def main_async(args: argparse.Namespace) -> None:
    if not (30_000 <= args.rows <= 50_000):
        raise SystemExit("--rows 必须位于 30000~50000 区间（保证 PG 集成验证数据量）")
    dsn = resolve_dsn(args.dsn)
    logger.info("connect_start | dsn=%s | rows=%d | seed=%d", safe_dsn(dsn), args.rows, args.seed)
    conn = await asyncpg.connect(dsn, timeout=30)
    try:
        # 防呆：确认目标库（防误连其他系统的库）
        dbname = await conn.fetchval("SELECT current_database()")
        if dbname != "ai_report":
            raise SystemExit(f"目标库为 {dbname}，本脚本仅允许写入 ai_report 库")
        if args.truncate:
            table_list = ", ".join(TRUNCATE_TABLES)
            logger.warning("truncate_start | tables=%d（白名单硬编码）", len(TRUNCATE_TABLES))
            await conn.execute(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE")  # noqa: S608
            logger.warning("truncate_done")

        rng = random.Random(args.seed)
        scale = args.rows / SCALE_BASE
        seeder = DataSeeder(conn, rng, scale)
        logger.info("seed_start | scale=%.3f", scale)

        await seeder.seed_detection_tasks(seeder.scaled(600))
        await seeder.seed_standards(seeder.scaled(150))
        await seeder.seed_templates()
        await seeder.seed_conversations(seeder.scaled(1_500))
        await seeder.seed_raw_materials(seeder.scaled(1_200))
        await seeder.seed_split_results(seeder.scaled(6_000))
        await seeder.seed_ai_results(seeder.scaled(3_500))
        await seeder.seed_annotations(seeder.scaled(300), seeder.scaled(1_500))
        await seeder.seed_thinking_records(seeder.scaled(8_000))
        await seeder.seed_audit_logs(seeder.scaled(9_000))
        await seeder.seed_llm_logs(seeder.scaled(6_000))
        await seeder.seed_reports(seeder.scaled(800))
        await seeder.seed_report_charts(seeder.scaled(300))
        await seeder.seed_compliance_checks(seeder.scaled(400))
        await seeder.seed_archive_checklist()
        await seeder.seed_audit_feedbacks(seeder.scaled(500))
        await seeder.seed_annotation_quality_checks(60)
        await seeder.seed_optimizations()
        await seeder.seed_credentials(20, 80, seeder.scaled(300))
        await seeder.seed_aux_tables()

        total = await print_summary(conn)
        logger.info("seed_done | total_rows=%d", total)
    finally:
        await conn.close()


def main() -> None:
    """命令行入口：解析参数并执行灌数。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args = parse_args()
    try:
        asyncio.run(main_async(args))
    except SystemExit:
        raise
    except asyncpg.PostgresError as exc:
        logger.error("seed_failed_pg_error | error=%s", exc)
        raise SystemExit(1) from exc
    except OSError as exc:
        logger.error("seed_failed_network | error=%s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
