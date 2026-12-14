# -*- coding: utf-8 -*-
"""语义坐标系内置种子（智能体架构对齐阶段 2）。

三类内容（幂等：已存在按唯一键跳过）：
1. **领域语义条目**（confirmed）：职业卫生 + 大气环境检测专业术语的语义解析，
   运行时注入 LLM 抽取提示词（「相关术语解析」小节）；
2. **模板表单语义**（confirmed）：GBZ 331 核心调查表的场景与用途；
3. **字段填写规则**（confirmed）：GBZ 331 核心字段的填写口径 + 额外精确匹配别名
   （match_terms 并入字段映射白名单 → 资料键值命中即直接填写，确定性）。

执行：``python -m seeds.runner``（seed_all 内自动调用；模板存在时才写入 2/3 类）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.models import SemanticFieldRule, SemanticFormProfile, SemanticTerm, Template
from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)


def _uuid() -> str:
    import uuid

    return str(uuid.uuid4())


# ---------------------------------------------------------------- 领域语义条目
#: (domain, term, aliases, definition, usage_note)
_BUILTIN_TERMS: tuple[dict[str, Any], ...] = (
    # ---- 职业卫生 ----
    {"domain": "occupational_hygiene", "term": "呼尘", "aliases": ["呼吸性粉尘"],
     "definition": "可到达呼吸性细支气管并沉积的粉尘，空气动力学直径多在 7.07μm 以下（BMRC 曲线）",
     "usage_note": "接触浓度按 GBZ 2.1 呼尘时间加权平均容许浓度判定，与总尘分开填报"},
    {"domain": "occupational_hygiene", "term": "总尘", "aliases": ["总粉尘"],
     "definition": "可进入整个呼吸道（鼻、咽、喉、气管支气管、肺泡）的粉尘",
     "usage_note": "总尘与呼尘分列检测项目，不得合并填写"},
    {"domain": "occupational_hygiene", "term": "矽尘", "aliases": ["游离二氧化硅粉尘", "结晶型游离二氧化硅"],
     "definition": "含游离状态二氧化硅 10% 以上的粉尘，致病能力强，现行标准按游离 SiO2 含量分档管理",
     "usage_note": "填报时应注明游离二氧化硅含量检测结果与粉尘类型（矽尘/煤尘等）"},
    {"domain": "occupational_hygiene", "term": "TWA", "aliases": ["时间加权平均容许浓度", "8h 时间加权平均容许浓度"],
     "definition": "以时间为权数规定的 8 小时工作日的平均容许接触水平",
     "usage_note": "检测结果评价先算 C_TWA；采样需覆盖完整工作班（个体采样优先）"},
    {"domain": "occupational_hygiene", "term": "STEL", "aliases": ["短时间接触容许浓度", "15分钟短时间接触容许浓度"],
     "definition": "在遵守 C_TWA 前提下容许短时间（15 分钟）接触的浓度",
     "usage_note": "峰接触时段按 STEL 评价，与 TWA 分别填报判定结论"},
    {"domain": "occupational_hygiene", "term": "MAC", "aliases": ["最高容许浓度"],
     "definition": "工作地点在一个工作日内任何时间均不容许超过的浓度",
     "usage_note": "MAC 因子（如硫化氢、一氧化碳部分场景）任何一次瞬时读数超限即判定超标"},
    {"domain": "occupational_hygiene", "term": "超限倍数",
     "aliases": [],
     "definition": "对未制定 PC-TWA 但有 MAC 或最高容许浓度的粉尘/化学物，实测浓度与对应容许浓度的比值",
     "usage_note": "超限倍数 >1 即超出容许范围，需在评价结论中明确"},
    {"domain": "occupational_hygiene", "term": "个体采样",
     "aliases": [],
     "definition": "采样头佩戴于劳动者身体（呼吸带）随其移动的采样方式，用于 C_TWA 测定",
     "usage_note": "个体采样记录应含劳动者姓名/岗位、佩戴起止时间"},
    {"domain": "occupational_hygiene", "term": "定点采样",
     "aliases": ["短时间采样", "定点点采样"],
     "definition": "固定在工作地点呼吸带高度的采样方式，用于 C_STEL/MAC/超限倍数测定",
     "usage_note": "定点采样记录应含采样点编号、工序、地点描述"},
    {"domain": "occupational_hygiene", "term": "接触浓度", "aliases": ["实际接触浓度"],
     "definition": "劳动者实际吸入的空气中有害物质浓度（呼吸带位置测得）",
     "usage_note": "评价用接触浓度而非排放浓度，勿将环境监测值混填"},
    {"domain": "occupational_hygiene", "term": "噪声等效声级", "aliases": ["LEX,8h", "等效连续A计权声级", "8小时等效声级"],
     "definition": "把非稳态噪声换算为 8 小时等效连续 A 计权声级（dB(A)）",
     "usage_note": "噪声结果以 LEX,8h 填报，≥80dB(A) 为职业接触限值判定起点"},
    {"domain": "occupational_hygiene", "term": "WBGT", "aliases": ["湿球黑球温度", "高温作业WBGT指数"],
     "definition": "湿球黑球温度指数，综合评价热环境接触强度的指标（℃）",
     "usage_note": "高温评价按 WBGT 指数结合体力劳动强度分级判定"},
    {"domain": "occupational_hygiene", "term": "空气收集器", "aliases": ["吸收管", "固体吸附管", "滤膜采样夹"],
     "definition": "采集空气中气态/颗粒态有害物质的器具（液体吸收管、滤膜、固体吸附管等）",
     "usage_note": "按危害因素对应 GBZ/T 300 系列方法选择，填报时写明规格型号"},
    {"domain": "occupational_hygiene", "term": "采样体积", "aliases": ["标况采样体积", "标准状态采样体积"],
     "definition": "换算到标准状态（0℃，101.325kPa）的采气体积（L）",
     "usage_note": "浓度计算用标况体积；记录流量计前工况体积并注明换算"},
    {"domain": "occupational_hygiene", "term": "检出限", "aliases": ["方法检出限", "MDL", "LOD"],
     "definition": "分析方法能检出的最低量或最低浓度",
     "usage_note": "结果低于检出限填报「<检出限值」，不得填 0"},
    {"domain": "occupational_hygiene", "term": "职业病危害因素", "aliases": ["危害因素"],
     "definition": "工作中存在的可能危害劳动者健康的化学、物理、生物等因素",
     "usage_note": "按 GBZ 2.1/2.2 因子名录规范填写全称，不使用俗称"},
    {"domain": "occupational_hygiene", "term": "职业病防护设施", "aliases": ["防护设施"],
     "definition": "消除或降低职业病危害因素浓度/强度的设施（通风除尘、隔音降噪、密闭罩等）",
     "usage_note": "C.11 调查表需逐台填报设施名称、设置位置、运行状态"},
    # ---- 大气环境检测 ----
    {"domain": "atmospheric_env", "term": "PM2.5", "aliases": ["细颗粒物"],
     "definition": "空气动力学直径 ≤2.5μm 的颗粒物",
     "usage_note": "按 HJ 618/HJ 93 手工监测或自动监测口径填报，注明标准状态/参比状态"},
    {"domain": "atmospheric_env", "term": "PM10", "aliases": ["可吸入颗粒物"],
     "definition": "空气动力学直径 ≤10μm 的颗粒物",
     "usage_note": "与 PM2.5 分列项目填报，不得合并"},
    {"domain": "atmospheric_env", "term": "TSP", "aliases": ["总悬浮颗粒物"],
     "definition": "空气动力学直径 ≤100μm 的颗粒物",
     "usage_note": "按 GB/T 15432 重量法填报"},
    {"domain": "atmospheric_env", "term": "非甲烷总烃", "aliases": ["NMHC", "总烃"],
     "definition": "除甲烷以外的碳氢化合物总量（以碳计，mg/m3）",
     "usage_note": "按 HJ 604/HJ 38 方法填报；无组织排放执行监控点浓度限值"},
    {"domain": "atmospheric_env", "term": "VOCs", "aliases": ["挥发性有机物", "挥发性有机化合物"],
     "definition": "参与大气光化学反应的有机物总称，具体口径按行业排放标准界定",
     "usage_note": "不同标准定义有差异，填报时注明执行的界定口径与标准号"},
    {"domain": "atmospheric_env", "term": "臭气浓度", "aliases": ["恶臭臭气浓度", "OU"],
     "definition": "以无量纲的臭气倍数（OU）表征的恶臭污染物强度",
     "usage_note": "按 GB/T 14675 三点比较式臭袋法测定，结果为无量纲值"},
    {"domain": "atmospheric_env", "term": "无组织排放", "aliases": ["无组织排放监控点"],
     "definition": "不经过排气筒的无规则排放，在厂界设监控点采样",
     "usage_note": "填报需注明监控点位置（上风向参照点/下风向监控点）与风向"},
    {"domain": "atmospheric_env", "term": "有组织排放", "aliases": ["排气筒排放"],
     "definition": "经排气筒（烟囱）集中排放，在筒内按规范设采样断面",
     "usage_note": "填报注明采样断面位置、测孔数与采样嘴/皮托管标定"},
    {"domain": "atmospheric_env", "term": "基准氧含量折算", "aliases": ["折算浓度", "含氧量折算"],
     "definition": "实测浓度按基准氧含量折算为排放浓度：折算浓度=实测浓度×(21-基准氧)/(21-实测氧)",
     "usage_note": "有组织排放评价用折算浓度，实测与折算值分列填报"},
    {"domain": "atmospheric_env", "term": "标准状态", "aliases": ["标况", "干基标准状态"],
     "definition": "温度 273.15K、压力 101.325kPa 的干烟气状态（部分标准已改用参比状态）",
     "usage_note": "浓度计量状态需与执行标准一致并在备注注明"},
    {"domain": "atmospheric_env", "term": "采样布点", "aliases": ["网格布点", "扇形布点", "功能布点"],
     "definition": "按评价目标与主导风向确定环境空气采样点位的方法（网格/扇形/功能区）",
     "usage_note": "D.1 类计划表填报点位坐标与布点方式"},
)


# ---------------------------------------------------------------- GBZ 331 表单语义
#: form_no → (scenario, purpose, keywords)
_BUILTIN_PROFILES: dict[str, tuple[str, str, list[str]]] = {
    "C.1": (
        "用人单位委托检测后的基础信息调查环节，数据来源为营业执照、职业卫生管理制度文件与现场核实",
        "为全项目调查表与检测报告提供用人单位主体信息（单位名称、地址、法定代表人、联系人、行业与规模），后续 D.1 采样计划与 H 报告均引用本表",
        ["基本信息", "用人单位", "营业执照"],
    ),
    "C.9": (
        "接触评估环节，数据来源为岗位定员表、班组安排与现场调查访谈",
        "摸清各岗位劳动定员与职业病危害因素接触情况（接触人数、工时、接触水平），是判定个体采样对象与岗位布点的直接依据",
        ["劳动定员", "岗位", "接触情况"],
    ),
    "C.11": (
        "防护评估环节，数据来源为防护设施台账与现场核实",
        "逐台登记职业病防护设施的设置与运行情况，为防护有效性评价与 C.30 经费汇总提供明细",
        ["防护设施", "通风除尘", "运行状态"],
    ),
    "D.1": (
        "采样检测环节，数据来源为 C.1/C.9 等上游调查表与 GBZ 159 采样规范",
        "形成现场采样与测量计划（布点、项目、收集器、流量、时段），是现场采样执行与实验室检测的任务单",
        ["采样计划", "布点", "采样流量"],
    ),
}

#: form_no → (field_key, field_label, rule_text, unit, match_terms)
_BUILTIN_FIELD_RULES: dict[str, list[tuple[str, str, str, str, list[str]]]] = {
    "C.1": [
        ("client_name", "用人单位名称", "填写营业执照登记全称，不得使用简称", "", ["企业名称", "受检单位", "委托单位"]),
        ("legal_representative", "法定代表人", "填写营业执照登记的法定代表人或主要负责人姓名", "", ["主要负责人"]),
        ("contact_name", "联系人", "填写职业卫生管理负责人姓名", "", ["职业卫生管理联系人", "管理人员"]),
        ("contact_phone", "联系电话", "填写 11 位手机号或带区座机号", "", ["电话"]),
        ("registered_address", "注册地址", "按营业执照地址填写至门牌号", "", ["单位地址"]),
        ("employee_count", "职工人数", "填写在册职工总人数（纯数字，不含劳务派遣）", "人", ["在册职工", "从业人员数"]),
        ("dispatch_worker_count", "劳务派遣人员数", "填写劳务派遣用工人数（纯数字），无则填 0", "人", ["派遣人员数量"]),
        ("enterprise_scale", "企业规模类型", "填写大/中/小/微型之一", "", ["规模类型"]),
    ],
    "D.1": [
        ("sampling_date", "采样日期", "填写现场采样日期（YYYY-MM-DD），多个采样日按行分列", "", ["现场采样日期"]),
        ("sampler", "采样人员", "填写持证采样人员姓名，多人以、分隔", "", ["采样人", "采样员"]),
        ("companion", "陪同人员", "填写用人单位陪同人员姓名及职务", "", ["陪同人"]),
        ("sample_no", "样品编号", "按实验室编码规则填写（如 YT2026-001），保持与样品标签一致", "", ["样品号"]),
        ("sample_amount", "采样流量", "填写采样流量数值（保留到 0.1）", "L/min", ["采样流量"]),
        ("instrument", "采样仪器", "填写采样器名称与编号（如 QC-4S 大气采样器 №03）", "", ["仪器名称", "设备名称"]),
        ("hazard_factor", "危害因素", "按 GBZ 2.1/2.2 因子全称填写，粉尘注明总尘/呼尘", "", ["职业病危害因素", "有害因素"]),
        ("detection_basis", "检测依据", "填写 GBZ/T 300 系列或 HJ 标准的完整标准号与年号", "", ["检验依据"]),
    ],
}


@log_calls
async def seed_semantic_coordinate(session: Any) -> dict[str, int]:
    """写入语义坐标系内置数据（幂等；返回 created/skipped 统计）。"""
    stats = {"terms_created": 0, "terms_skipped": 0, "profiles_created": 0,
             "profiles_skipped": 0, "rules_created": 0, "rules_skipped": 0}

    # 1) 领域语义条目（confirmed）
    existing_terms = {
        (row.domain, row.term)
        for row in (await session.execute(select(SemanticTerm))).scalars().all()
    }
    for item in _BUILTIN_TERMS:
        key = (item["domain"], item["term"])
        if key in existing_terms:
            stats["terms_skipped"] += 1
            continue
        session.add(SemanticTerm(
            term_id=_uuid(),
            domain=item["domain"],
            term=item["term"],
            aliases=list(item.get("aliases") or []),
            definition=item["definition"],
            usage_note=item.get("usage_note"),
            status="confirmed",
            created_by="seed",
        ))
        stats["terms_created"] += 1

    # 2/3) 模板表单语义与字段规则：仅当对应 GBZ 331 模板已 seed 时写入
    form_no_by_template: dict[str, str] = {}
    title_by_form_no: dict[str, str] = {}
    for row in (await session.execute(select(Template))).scalars().all():
        schema = row.schema_json if isinstance(row.schema_json, dict) else {}
        template_no = str(schema.get("template_no") or "")
        if not template_no.startswith("GBZ331-"):
            continue
        form_no = template_no.replace("GBZ331-", "").strip()
        # 归一带点形态（GBZ331-C1 → C.1）
        if form_no.upper() in ("C1", "C9", "C11", "C30", "D1"):
            form_no = f"{form_no[0]}.{form_no[1:]}"
        elif form_no.upper() == "H":
            form_no = "H"
        form_no_by_template[row.template_id] = form_no
        title_by_form_no[form_no] = str(schema.get("title") or row.name or form_no)

    existing_profiles = set(await session.scalars(select(SemanticFormProfile.template_id)))
    for template_id, form_no in form_no_by_template.items():
        profile = _BUILTIN_PROFILES.get(form_no)
        if profile is None or template_id in existing_profiles:
            if profile is not None:
                stats["profiles_skipped"] += 1
            continue
        scenario, purpose, keywords = profile
        session.add(SemanticFormProfile(
            profile_id=_uuid(),
            template_id=template_id,
            scenario=scenario,
            purpose=purpose,
            keywords=keywords,
            status="confirmed",
        ))
        stats["profiles_created"] += 1

    for template_id, form_no in form_no_by_template.items():
        rules = _BUILTIN_FIELD_RULES.get(form_no) or []
        if not rules:
            continue
        existing_keys = set(await session.scalars(
            select(SemanticFieldRule.field_key).where(SemanticFieldRule.template_id == template_id)
        ))
        for field_key, field_label, rule_text, unit, match_terms in rules:
            if field_key in existing_keys:
                stats["rules_skipped"] += 1
                continue
            session.add(SemanticFieldRule(
                rule_id=_uuid(),
                template_id=template_id,
                field_key=field_key,
                field_label=field_label,
                rule_text=rule_text,
                unit=unit or None,
                match_terms=match_terms,
                status="confirmed",
                embedded_at=None,
            ))
            stats["rules_created"] += 1

    await session.flush()
    logger.info("semantic_coordinate_seeded | %s", stats)
    return stats
