# -*- coding: utf-8 -*-
"""Agent 全局状态定义（对应需求文档 §9.1 AgentState）。"""

from __future__ import annotations

from typing import Annotated, Any, Optional, TypedDict


def merge_list(current: Optional[list], incoming: Optional[list]) -> list:
    """LangGraph reducer：列表追加去重（用于 thinking_steps）。"""
    base = list(current or [])
    for item in (incoming or []):
        if item not in base:
            base.append(item)
    return base


class AgentState(TypedDict, total=False):
    """Agent 全局状态（LangGraph 状态图共享内存）。

    字段与《需求与架构设计说明书》§9.1 保持一致，并补充 P0 落库所需标识。
    """

    # 会话信息
    session_id: str
    user_id: str
    task_id: Optional[str]
    template_id: Optional[str]
    template_ids: list[str]

    # 思考模式
    thinking_enabled: bool
    thinking_steps: Annotated[list[dict[str, Any]], merge_list]

    # 对话历史
    messages: list[dict[str, Any]]
    user_text: str

    # 模板数据
    templates: list[dict[str, Any]]
    template_schema: dict[str, Any]
    # 多模板批量闭环：每个模板的独立产出（field_mapping / filled_data / 置信度等），
    # 各自落 ai_results；单模板路径不写入该键（保持既有单模板链路零改动）
    template_outputs: list[dict[str, Any]]

    # 输入数据
    uploaded_files: list[str]  # material_id 清单
    parsed_content: dict[str, Any]
    material_texts: list[str]
    # 智能填报优化：资料 split_results 结构化片段（key_value 走规则 structured 路径、
    # table 以「表头+行」序列化单独注入 LLM 抽取上下文，不与纯文本混块截断）
    material_key_values: list[dict[str, Any]]
    material_tables: list[dict[str, Any]]
    # 表格行内 label-value 键值候选（仅供规则精确匹配消费，不注入 LLM 上下文）
    material_table_key_candidates: list[dict[str, Any]]

    # 意图
    intent: str
    generation_type: str

    # 历史填报记录复用（三级填报顺序第 2 级）
    # field_mapping 入口查询的同企业同名表单历史命中元信息（单模板路径；
    # 多模板路径经 template_outputs[].history_reuse 逐模板携带）：
    # {history_result_id, history_filled_at, template_name, reused, reused_keys}
    history_reuse: dict[str, Any]
    # data_filling 产出的填报来源统计（单模板路径；多模板经 output 透传）：
    # {rule_matched, history, llm, missing, history_result_id?, history_filled_at?}
    fill_sources: dict[str, Any]
    # 提示词会话绑定（H7 语义落地）：字段映射阶段解析出的 form_fill 类别提示词
    # （锁定 load → 最新 active → 内置默认），None 表示使用服务内置默认；
    # locked_prompt_fill_source 为思考链留痕用的来源标记（locked | latest | default）
    locked_prompt_fill: Optional[str]
    locked_prompt_fill_source: Optional[str]
    # 上下文记忆管理（智能体架构对齐阶段 2）：observe 阶段加载的跨会话记忆上下文
    # 与「意图规格四元组」（intent + spec + prompt + constraints，memory_manager 产出）
    memory_context: dict[str, Any]
    intent_spec: dict[str, Any]
    # 语义坐标系（智能体架构对齐阶段 2）：field_mapping 加载的运行时语义坐标
    #（extra_terms/profiles/rules/terms/rule_ids，多模板共享）与扩充提示词块
    semantic_runtime: dict[str, Any]
    semantic_prompt_block: str

    # 填报状态
    field_mapping: list[dict[str, Any]]
    filled_data: dict[str, Any]
    empty_fields: list[str]
    overrides: dict[str, Any]
    # 字段级证据引文（QL-01）：LLM 补抽的字段状态（verified/unverified/no_evidence）
    # 与原文摘录（key → quote）；开关关闭或无证据时不写入（链路与现状一致）
    llm_evidence: dict[str, str]
    llm_quotes: dict[str, str]
    # 字段级置信度分档分数（QL-05，{key: score}）：evidence_field_confidence 产出、
    # confidence_service 施加类型加分后落 confidence_details.evidence[].field_confidence；
    # 跟随 evidence 开关，关闭时不写入（映射明细回退既有档位常量）
    llm_field_confidence: dict[str, float]
    # 待补清单（QL-03，显式可空协议）：LLM 补抽后仍未找到字段的空值原因分类
    #（[{key, label, reason}]，纯确定性零 LLM）；跟随 evidence 开关，关闭时不写入。
    # llm_pending_fields 为 field_mapping 抽取时点原始清单，pending_fields 为
    # data_filling 按最终填充值过滤后的清单（置信度 pending_fields 块来源）。
    # 注意与 memory_task_states.pending_fields（memory_manager 的会话任务态）不同：
    # 本清单是单次会话内单模板粒度的待补字段，随 ai_results.confidence_details 落库，
    # 后者按 (user, form_no) 聚合跨会话任务进度，二者不共享结构也不互相覆写。
    llm_pending_fields: list[dict[str, Any]]
    pending_fields: list[dict[str, Any]]
    # 验证驱动闭环重抽（QL-04）触发源清单：field_mapping 抽取时点记录、补抽命中后由
    # _advance_refine_tracking 推进——
    # llm_reextract_candidates：QL-01 证据校验 unverified（quote 疑编造/退化）的字段 key，
    #   补抽换值后移出，补后仍 unverified 保留重抽资格（轮次硬上限兜底）；
    # llm_schema_repair_keys：QL-02 结构修复（reverted=true）后仍违规的标量字段 key，
    #   值已被丢弃置空，补抽命中即移出。
    # 仅 field_refine 条件边消费（collect_refine_targets 合并入口），关闭 refine 开关时
    # 键仍写入但不触发任何路由（行为与关闭态一致）。
    llm_reextract_candidates: list[str]
    llm_schema_repair_keys: list[str]

    # 生成内容（AI-01~04 等非表单类）
    generated_payload: dict[str, Any]
    assistant_message: str
    # P1（AI-05/AI-06）：分析模块预计算的置信度（Auditor 节点在无模板场景下采纳）
    analysis_confidence: dict[str, Any]
    llm_provider: str
    # 多模型选择：请求指定的供应商（deepseek / glm / qwen），缺省用 LLM_PROVIDER 配置
    llm_provider_selected: Optional[str]

    # 校验
    validation: dict[str, Any]
    compliance_status: str
    # 自校验-定向重抽循环（field_refine）：已执行的定向补抽轮次（硬上限见配置
    # field_refine_max_rounds；条件边据此判定是否继续补抽，防止死循环）
    refine_attempts: int

    # 置信度
    confidence_score: float
    confidence_details: dict[str, Any]
    review_strategy: str
    review_status: str

    # 结果
    result_id: Optional[str]
    result_payload: dict[str, Any]

    # 多 Agent 协同
    agent_mode: str  # multi | single（降级后为 single）
    worker_errors: Annotated[list[dict[str, Any]], merge_list]
    # 跨表字段复用（表单关联图谱）：field_mapping 节点原地写入的同会话上游表单
    # 已填字段值（worker 不经返回值直接写 state，LangGraph 通道需显式声明键）
    related_form_values: dict[str, Any]

    # 错误处理
    error: Optional[str]
    retry_count: int
    max_retries: int

    # 检查点
    checkpoint: dict[str, Any]

    # LangGraph 原生执行桥接（A3）：包装节点写入的下一跳路由标记（内置执行器
    # 不消费该键；仅供 to_langgraph 统一条件路由读取，"END" 或节点名）
    _lg_next: Optional[str]


def new_state(**kwargs: Any) -> AgentState:
    """构造带默认值的初始状态。"""
    state: AgentState = {
        "session_id": kwargs.get("session_id", ""),
        "user_id": kwargs.get("user_id", "anonymous"),
        "task_id": kwargs.get("task_id"),
        "template_id": kwargs.get("template_id"),
        "template_ids": list(kwargs.get("template_ids") or []),
        "thinking_enabled": bool(kwargs.get("thinking_enabled", False)),
        "thinking_steps": [],
        "messages": list(kwargs.get("messages") or []),
        "user_text": kwargs.get("user_text", ""),
        "templates": [],
        "template_schema": {},
        "template_outputs": [],
        "uploaded_files": list(kwargs.get("uploaded_files") or []),
        "parsed_content": {},
        "material_texts": [],
        "material_key_values": [],
        "material_tables": [],
        "material_table_key_candidates": [],
        "intent": "",
        "generation_type": kwargs.get("generation_type", "form"),
        "locked_prompt_fill": None,
        "locked_prompt_fill_source": None,
        "memory_context": {},
        "intent_spec": {},
        "semantic_runtime": {},
        "semantic_prompt_block": "",
        "field_mapping": [],
        "filled_data": {},
        "empty_fields": [],
        "llm_pending_fields": [],
        "pending_fields": [],
        "overrides": dict(kwargs.get("overrides") or {}),
        "generated_payload": {},
        "assistant_message": "",
        "validation": {},
        "compliance_status": "unknown",
        "refine_attempts": 0,
        "confidence_score": 0.0,
        "confidence_details": {},
        "review_strategy": "",
        "review_status": "pending",
        "result_id": None,
        "result_payload": {},
        "agent_mode": kwargs.get("agent_mode", "multi"),
        "worker_errors": [],
        "error": None,
        "retry_count": 0,
        "max_retries": int(kwargs.get("max_retries", 2)),
        # 检查点：从会话 context 恢复（失败接续续跑，见 agent.py C1 / graph.run）
        "checkpoint": dict(kwargs.get("checkpoint") or {}),
    }
    return state
