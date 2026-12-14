# -*- coding: utf-8 -*-
"""应用配置（pydantic-settings）。

强制约束：所有密钥（LLM_API_KEY / JWT_SECRET / API_KEY / LS_TOKEN）只存环境变量，
不入库、不入日志。日志脱敏逻辑见 ``app/utils/masking.py``。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List, Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: 可选 LLM 供应商与展示名（多模型选择：默认 DeepSeek V4 Pro）
LLM_PROVIDER_LABELS: Dict[str, str] = {
    "deepseek": "DeepSeek V4 Pro",
    "glm": "GLM 5.3",
    "qwen": "Qwen 3.8 多模态",
}


class Settings(BaseSettings):
    """全局配置项（与 tech-standards.md「配置项速查」一一对应）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ 应用
    app_name: str = "职业卫生智能管理系统"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = False
    cors_origins: List[str] = Field(
        default_factory=lambda: ["http://localhost:5173"],  # S6：默认显式白名单（前端 Vite 默认端口）
    )

    # ------------------------------------------------------------------ 数据库
    # 开发/集成测试默认 sqlite（CLAUDE.md 关键决策记录），生产使用 PostgreSQL
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    db_echo: bool = False
    redis_url: Optional[str] = None
    # PG 公网链路防护（本机 → 远端 PG 时中间网络设备会静默掐断闲置连接，黑洞式丢包无
    # RST，pool_pre_ping 无法拦截）：
    # - db_command_timeout_seconds：asyncpg 单条 SQL 最大等待（超时抛错快速失败，
    #   杜绝请求在死连接上永久挂起、事务僵尸）；含大 JSONB 写入的慢链路上传余量
    # - db_pool_recycle_seconds：连接用旧即主动重建，赶在防火墙/NAT 空闲回收之前
    db_command_timeout_seconds: int = 120
    db_pool_recycle_seconds: int = 240

    # ------------------------------------------------------------------ LLM
    llm_mode: str = "auto"  # auto | remote | mock
    # 多供应商选择（默认 DeepSeek V4 Pro；可选 GLM 5.3 / Qwen 3.8 多模态）。
    # 各 provider 密钥只从环境变量读取（强制约束），缺省键名 DEEPSEEK_API_KEY / GLM_API_KEY / QWEN_API_KEY
    llm_provider: str = "deepseek"  # deepseek | glm | qwen（运行时主模型）
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    glm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    deepseek_model: str = "deepseek-v4-pro"
    glm_model: str = "glm-5.3"
    qwen_model: str = "qwen3.8-vl"  # 多模态 VL 系列
    deepseek_api_key: Optional[str] = None
    glm_api_key: Optional[str] = None
    qwen_api_key: Optional[str] = None
    # 兼容旧配置：LLM_API_KEY / LLM_BASE_URL / LLM_MODEL 仅作用于当前所选 provider
    llm_api_key: Optional[str] = None
    llm_base_url: Optional[str] = None
    llm_model: Optional[str] = None
    llm_temperature: float = 0.15  # 强制约束：0.1~0.2
    llm_max_tokens: int = 8192
    llm_timeout_seconds: int = 60
    llm_fallback_url: str = "http://localhost:11434/v1"
    llm_fallback_model: str = "qwen2.5:7b-instruct"
    llm_rate_limit_qps: float = 10.0
    llm_max_retries: int = 3
    llm_log_payload_limit: int = 2000  # 日志截断长度（字符）

    # ------------------------------------------------------------------ 向量库 / 知识库
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    # OpenAI 兼容 /embeddings 接口（资料向量化 MATERIAL_VECTOR / 全局嵌入）：
    # 配置了 EMBEDDING_API_KEY 时启用 API 嵌入，未配置或调用失败降级本地哈希词袋
    # （WARNING 留痕，不阻断主链路）。密钥只存环境变量，不入库、不入日志。
    embedding_api_base: Optional[str] = None
    embedding_api_key: Optional[str] = None
    # 单次嵌入请求的批量文本数上限（OpenAI 兼容接口按批拆分请求）
    embedding_batch_size: int = 16
    embedding_timeout_seconds: int = 30
    # 资料片段向量集合（R-04 资料侧）：parse_material 成功后异步嵌入该资料全部
    # splits 进单一集合（租户靠 metadata 过滤不靠集合名）。默认关闭：关闭态
    # 解析/删除/检索链路与现状逐字节一致（无向量写入、无合并召回、无重排）。
    material_vector_enabled: bool = False
    # 资料片段向量集合名前缀（单集合：{prefix}，租户过滤见 metadata.tenant_id）
    material_vector_collection_prefix: str = "oh_mat"
    # auto：配置了 VECTOR_DB_URL 时优先 Milvus（连接失败自动降级本地）；否则本地
    vector_db_type: str = "auto"  # auto | milvus | chroma | local
    vector_db_url: Optional[str] = None
    vector_collection_prefix: str = "oh_std_"
    vector_top_k: int = 5
    # Milvus 认证（服务端关闭鉴权时留空；匿名连接无需配置）
    milvus_user: Optional[str] = None
    milvus_password: Optional[str] = None
    # Milvus 检索深度：先按扩大的候选集召回（保障过滤/截断后仍有足量结果）
    milvus_search_limit: int = 100

    # ------------------------------------------------------------------ 对象存储（S3/MinIO）
    # local：现状行为（文件落 DATA_DIR 本地磁盘）；minio：写入即上传对象存储（本地留缓存副本），
    # 读取时本地缺失自动从对象存储回源。对象键 = 相对 DATA_DIR 的规范化路径，数据库存量路径无需迁移。
    storage_backend: str = "local"  # local | minio
    minio_endpoint: Optional[str] = None        # 如 59.38.129.14:9000
    minio_access_key: Optional[str] = None
    minio_secret_key: Optional[str] = None
    minio_bucket: str = "ohs-report"
    minio_secure: bool = False
    # 上传成功后是否保留本地副本：false（默认，正式配置口径）= 对象存储为唯一正式存储，
    # 本地仅按需回源临时缓存；true = 写穿缓存（本地+远端双份）
    minio_keep_local_cache: bool = False
    # 对象存储不可用时的放行策略：true（默认）仅告警、本地文件照常可用；false 快速失败
    minio_degrade_on_error: bool = True

    # ------------------------------------------------------------------ 资料解析护栏
    # 单文件解析超时秒数（asyncio.wait_for 包装阻塞解析线程的等待上限）：超时把资料
    # 置 failed 并给可读提示（解析线程无法强杀属已知限制，事件循环不被拖死）。
    parse_timeout_seconds: int = 300
    # 扫描件 PDF OCR 回退（阶段二批次①）：空/近空文本页经 pypdfium2 光栅化后复用
    # 图片 OCR 降级链（paddleocr→easyocr）识别。默认开启：把原本「未解析到有效内容」
    # 硬失败的扫描件变为可用（缺陷修正性质）；关闭态整档与现状逐字节一致。
    # 降级语义：pypdfium2 未安装 / OCR 引擎缺失时回现状失败路径（WARNING 留痕），
    # OCR 回退同受 PARSE_TIMEOUT_SECONDS 解析超时护栏约束。
    pdf_ocr_fallback_enabled: bool = True
    # 每 sheet key_value 展开行数上限（阶段二批次③）：替代旧 rows[1:11] 硬编码，
    # 全量行级展开超限时截断并 WARNING 留痕（table 片段 raw 仍全量保留）。
    excel_key_value_max_rows: int = 200

    # ------------------------------------------------------------------ 存储
    data_dir: str = "./data"
    upload_dir: str = "./data/uploads"
    report_dir: str = "./data/reports"
    chart_dir: str = "./data/charts"        # P1 RO-03 图表产物目录
    dataset_dir: str = "./data/datasets"    # P1 CF-05 训练数据集导出目录

    # ------------------------------------------------------------------ 认证（P0 可关闭，见 README）
    auth_enabled: bool = False
    api_key: Optional[str] = None
    jwt_secret: Optional[str] = None
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    default_user_id: str = "anonymous"
    # P1（F10）：自签 JWT 写入的默认 role claim（P0 无用户表，来源为配置）；
    # AdminGuard 软校验据此可达 40301 分支，缺失/关闭鉴权时仍放行并记 WARNING
    default_user_role: str = "admin"

    # ------------------------------------------------------------------ 多租户（MT-B1，ADR-9/10）
    # 默认租户编码（单租户私有化退化形态的唯一租户）：tenants.tenant_code 引用值；
    # 迁移 sql/migrations_tenant.sql 第五部分保证存在 tenant_id='default' 且
    # tenant_code='default' 的种子行（seeds/runner.ensure_default_tenant 幂等对齐）。
    # AUTH_ENABLED=false（开发/测试态）租户链路整体直通时以该值作为直通租户标识。
    default_tenant_code: str = "default"
    # 平台超级管理员登录名（scripts/create_platform_admin.py 消费）
    platform_admin_username: str = "platform_admin"
    # 平台超级管理员初始口令：仅环境变量注入，空值时由 CLI --password 参数或交互输入提供；
    # 质量红线：口令不入库、不入日志（创建时一次性消费 PBKDF2 摘要后即弃）
    platform_admin_password: str = ""
    # MT-B2（G2）严格 claim 灰度开关：false（默认）时 auth-on 下无 tenant_id claim 的
    # 存量令牌回落 default_tenant_code（兼容升级窗口）；true 时同样令牌直接 403
    # （存量 token 全部过期后建议开启，杜绝默认租户兜底可能造成的越权）。
    strict_tenant_claim: bool = False
    # MT-B2（G3）登录限流（进程内存实现，SaaS 多实例演进项为 Redis 计数器）：
    # 同一 IP+用户名连续失败达阈值后锁定窗口秒数，成功登录清零计数。
    login_rate_limit_max_failures: int = 5
    login_rate_limit_window_seconds: int = 300

    # ------------------------------------------------------------------ 批量限制（强制约束）
    max_upload_files_per_batch: int = 10
    max_templates_per_batch: int = 20
    max_reports_per_batch: int = 10
    max_charts_per_report: int = 10  # P1 RO-03：单报告图表上限（契约 §1.1）
    max_page_size: int = 100

    # ------------------------------------------------------------------ 置信度阈值（强制约束）
    confidence_auto_approve_threshold: float = 0.95
    confidence_sampling_threshold: float = 0.85
    # 四维加权（实体识别/关系抽取/逻辑一致性/数据完整性）
    confidence_weight_entity: float = 0.30
    confidence_weight_relation: float = 0.25
    confidence_weight_logic: float = 0.25
    confidence_weight_completeness: float = 0.20

    # ------------------------------------------------------------------ 日志与调度
    api_log_retention_days: int = 90
    thinking_mode_default: bool = False
    sync_schedule: str = "0 0 6 * * *,0 30 12 * * *"
    standard_check_interval_seconds: int = 0  # 0 = 不启用内置定时检查

    # ------------------------------------------------------------------ Label Studio（未配置则降级本地标注）
    label_studio_url: Optional[str] = None
    label_studio_token: Optional[str] = None
    # 资料处理解析成功后自动创建标注任务（Label Studio 未配置时降级本地任务；
    # 失败仅告警不阻断解析主流程）
    auto_annotation_enabled: bool = True
    # 自动标注默认置信度（Label Studio 拉回的标注结果缺省置信度，0~1）
    auto_annotation_confidence: float = 0.92

    # ------------------------------------------------------------------ PDF（Windows 中文字体）
    # 逗号分隔的字体文件清单，按顺序作为 CSS @font-face 注册；Windows 常见：msyh.ttc / simhei.ttf / simsun.ttc
    pdf_font_files: Optional[str] = None
    pdf_font_family: str = "Microsoft YaHei"
    pdf_renderer: str = "auto"  # auto | weasyprint | minimal

    # ------------------------------------------------------------------ Agent
    agent_max_retries: int = 2
    agent_multi_agent_enabled: bool = True  # 协调失败自动降级单 Agent
    # 智能填报优化（AG-02/05/08）：split_results 表格片段注入 LLM 抽取时的每批行数
    #（长表格按批拆分调用，避免单次上下文过长导致丢行；失败带 1 次重试）
    llm_extract_table_rows_per_batch: int = 40
    # 表格批次并发上限（多批次 asyncio.gather 并行抽取，配合 llm_client 内置 QPS 限速）
    llm_extract_max_concurrency: int = 4
    # 表格跨批行去重（2026-12-02，session e3310336 表 C.8 行重复修复）：多批次行合并时，
    # 「候选行的非空格均被某已保留行覆盖（值相等或归一化后互为子串）」即判为重复行丢弃；
    # 信息量（非空格数）多的行优先作为保留基准，不依赖批次到达顺序（噪音片段批次常先于
    # 真实数据片段到达）。关闭时合并行为与现状逐字节一致
    # 表格批次单元格预算（2026-12-03 会话 9dd6d879 二次实证）：思考型模型推理与正文
    # 共享 max_tokens（默认 8192），宽表大批次（31 行×15 列）仅思考即耗尽预算 → 正文
    # 为空（finish_reason=length）→ 重试同败 → 整批零行。紧凑输出协议只减小正文体积，
    # 思考量随批次规模增长，须按「行数×列数」限制单批规模：每批行数上限 =
    # min(行数配置, 本预算 ÷ 模板最大列数)。200 ≈ 8192 预算下留足思考+正文余量的
    # 经验值（15 列宽表 → 13 行/批，7 列窄表 → 28 行/批）
    llm_extract_table_max_cells_per_batch: int = 200
    llm_extract_table_dedupe_enabled: bool = True
    # 表格必填列闸门（2026-12-03 与行去重同批交付，2026-12-03 晚会话 9dd6d879 实证后
    # 默认改关）：动态表格行缺失任一 required 列时整行丢弃。**实证反转**：真实调查
    # 资料的 required 列（单元/工作场所等）常为合并单元格分组列——docx 解析片段逐行
    # 无值属常态（表 5.2-1「生产车间」纵合并甚至整列丢失），LLM 按防编造约束如实返回
    # null → 真实数据行被整行系统性消灭（C.8/C.9/C.10 三表零填充，fill_sources 全 0）。
    # 无关片段噪音已由片段精选（上游）与覆盖去重（同层）治理，本闸门保留为显式 opt-in
    # （默认关闭=保留全部行含缺必填格的行，缺必填信息交由 pending/required_missing
    # 与 G4 封顶如实反映）
    llm_extract_table_required_gate_enabled: bool = False
    # 片段精选（2026-12-03 填报提速，用户裁定「片段精选提速」路线）：按「命中模板列数」
    # 给表格片段确定性评分（label/同义词全行子串命中计 1 列），仅保留最高分档片段——
    # 一份调查报告十几张表只送目标表进 LLM（session e3310336 实证 7 片段×2 模板=14 批
    # 无效调用占总耗时大头，精选后 2 批）。安全阀：最高分 < min_top_score（默认 2，
    # 弱信号判据不可靠）或保留集为空时回退既有保守过滤（任何情况不弱于现状）。
    # 关闭时恒走既有保守过滤（无标题片段不参与过滤的旧口径），行为与现状一致
    llm_extract_fragment_select_enabled: bool = True
    llm_extract_fragment_min_top_score: int = 2
    # 自校验-定向重抽循环（field_refine，QL-04 起默认开启）：校验结构一致通过但仍存在
    # 待补目标时，插入有限轮次的定向 LLM 补抽（只补目标字段、只依据资料证据、禁止编造；
    # LLM 失败 / 0 命中直接放行不报错，G4 置信度封顶照旧兜底）。QL-04 扩展触发源：
    # 必填缺失 + 类型非法之外，合并 QL-01 unverified 重抽候选与 QL-02 修复后仍违规字段；
    # 补抽值走完整证据校验链（verified 0.9 / unverified 0.75 经 data_filling 生效）。
    # 关闭时条件边永不路由到 field_refine，图路径与现状完全一致（触发源清单仍记录但不消费）
    field_refine_enabled: bool = True
    # 定向补抽轮次硬上限（每轮补抽后重走「填充 → 校验」闭环，超限直接放行）
    field_refine_max_rounds: int = 2
    # 多轮收敛填报循环（FILL_LOOP，2026-10-09 用户决策 P0）：在 field_refine 基础上
    # 扩展触发源（字段级置信 < fill_loop_low_confidence_threshold 的低置信标量字段、
    # 资料中存在证据但抽取为空的表格 section），轮次上限提升到 fill_loop_max_rounds，
    # 且每轮结束后向对话下发「待补清单」message 帧（缺填/低置信字段 + 补充资料指引，
    # 引导用户针对性补充资料后继续收敛）。收敛目标（可填口径）：可填完整率 100%
    # （资料真缺字段转入待补清单，不计入分母）且 verified 证据绑定率 ≥
    # fill_loop_verified_target；轮次耗尽或无新增命中即收敛。默认关闭，关闭时
    # 触发源/轮次/待补清单播报与现状完全一致。
    fill_loop_enabled: bool = False
    fill_loop_max_rounds: int = 4
    fill_loop_low_confidence: float = 0.85
    fill_loop_verified_target: float = 0.95
    # 分字段并行抽取（2026-10-09 用户决策 P0）：标量字段多于阈值时按 chunk 分组
    # 并行调用 LLM 后合并（长 schema 指令稀释是 331 模板长尾字段漏抽主因之一）。
    # 关闭时单次全量抽取与现状一致。
    extract_field_chunk_enabled: bool = False
    extract_field_chunk_size: int = 10
    # GraphRAG 图邻域扩展检索（2026-10-10）：知识检索命中标准后，经 Neo4j 知识图谱
    # （StandardDocument -REGULATES-> Form <-REGULATES- StandardDocument）找到共同管辖
    # 同一表单的关联标准，补取其代表性条文并入 RAG 上下文；思考链 graph_expand 留痕。
    # Neo4j 不可达/无关联时零扩展（降级安全）。默认 false（关闭时纯向量检索与现状一致）。
    graph_rag_enabled: bool = False
    # 知识问答快速通道（2026-10-24，用户需求）：知识/技术问答类意图（generation_type=other）
    # 且无模板、无上传/挂载资料时，在智能体网关层短路表单填报管线——知识库+知识图谱检索、
    # 确定性重排后直接生成回答，不再空跑字段映射/填充/校验。知识库与图谱对所有用户开放
    # 调用与问答，租户级管控为后续演进（当前不挂菜单/租户门控）。
    knowledge_qa_fastpath_enabled: bool = True
    # 字段级证据引文与确定性校验（QL-01，反幻觉核心）：LLM 补抽返回值可携带逐字证据
    # quote，服务端做「宽容归一化子串校验」（NFKC 全半角折叠/统一常见标点/去空白/大小写
    # 折叠）——命中 verified（字段级 source=llm_verified、置信 0.9）、给了 quote 但不命中
    # unverified（source=llm_unverified、置信 0.75、进 reextract_candidates 重抽候选）、
    # 未给 quote 维持现状（source=llm、0.85）。默认开启；关闭时提示词/解析/校验/字段级
    # 置信全部回退现状（与关闭前逐字节一致）。QL-03 待补清单（pending_fields/
    # pending_count extras 与 confidence_details.pending_fields 块、显式可空协议提示词）
    # 跟随本开关门控：关闭时待补清单不产出、提示词回退旧模板。
    extract_evidence_enabled: bool = True
    # 结构化输出契约强化（QL-02，反格式漂移/反惰性）：LLM 补抽返回先过本地结构校验器
    # （validate_extraction_structure：字段值类型 / 枚举可选值 / 日期粗格式、表格未知
    # section / 未知列 / 缺列 / 非 dict 行、顶层 values/tables 键残缺），发现违规时
    # **追加一次**定向修复调用（提示词附违规清单，要求只返回修正后的完整 JSON）；
    # 修复结果再次校验，仍违规则回退现状路径（容忍、不阻断）。每个抽取调用点至多
    # 1 次修复（总调用数 = 既有重试 + 1），无违规零额外调用。默认开启；关闭时完全
    # 跳过校验与修复（行为与现状逐字节一致）。
    extract_schema_repair_enabled: bool = True

    # ------------------------------------------------------------------ 检索查询改写/扩展（阶段三批次①）
    # 确定性查询扩展（默认开）：清洗填充词/边缘标点 + confirmed 语义术语命中扩展
    # （查询命中术语 → 其别名/同义词并入扩展词，最多 3 个）+ 中英单位归一变体
    # （mg/m3 ↔ mg/m³ 等）。扩展后查询用于向量检索与重排 bigram 覆盖计算。
    # 关闭时查询与原文逐字节一致（零清洗、零扩展、零术语查询）。
    query_expansion_enabled: bool = True
    # LLM 查询改写（默认关，成本敏感）：开启时一次 chat_json 生成改写查询
    # （失败/超时/空回退确定性扩展结果，WARNING 留痕）；关闭时零 LLM 调用
    query_rewrite_llm_enabled: bool = False
    # 意图检索策略路由（阶段三批次②）：按 generation_type 产出检索参数组合。
    # 默认 true：唯一差异化行为 = report 意图关闭资料片段向量召回（报告走 catalog）；
    # 标准 top_k 恒等 VECTOR_TOP_K 原值（不做下限覆盖）。false 时回改动前现状
    #（全通道参数恒等配置原值、不记录 retrieval_route 思考链步骤，逐字节一致）
    retrieval_strategy_enabled: bool = True

    # ------------------------------------------------------------------ 检测结果算术一致性校验（阶段三批次③）
    # form_validation 通过后对 filled_data 执行确定性算术校验（零 LLM，从宽启动）：
    # R1 判定一致性（结果/浓度列数值 vs 判定/结论列方向，需限值上下文否则跳过）/
    # R2 显式算式复核（单元格文本含字面算式 a+b=c 时复核，不做公式猜测）/
    # R3 单位量级抽查（同行浓度单位 mg/m³ vs μg/m³ 归一后 >1000 倍差仅标 suspicious）。
    # 结果落 details["arithmetic_check"]（只加键）；violations 计入置信度 logic 维
    # 既有扣分口径（每条按一条失败逻辑检查计入）。解析失败/列 label 不确定/单位不明
    # 一律跳过；每模板 violations 上限 20。关闭时零执行、置信度链路逐字节一致。
    arithmetic_check_enabled: bool = True

    # ------------------------------------------------------------------ 历史填报记录复用（三级填报顺序第 2 级）
    # 规则匹配之后、LLM 抽取之前，回看本租户内「同名称表单 × 同被调查/采样企业」的
    # 最近历史填报，把其标量字段值作为「预填层」复用：规则已命中字段绝不被覆盖；
    # 历史命中字段进入 LLM 抽取 skip_keys（LLM 只兜底剩余字段）；表格 section 不参与
    # 复用（行结构因次采样而异）；企业一致性判定=企业标识字段值归一化精确相等
    # （不做模糊/向量匹配，防跨企业串档）。关闭时整条链路与现状逐字节一致
    # （不查询、不留痕、不播报、skip_keys 不变）。
    history_reuse_enabled: bool = True
    # 每个模板最多回看最近 N 条同名表单历史（超出即停止该名称的回看）
    history_reuse_max_records: int = 5
    # 历史复用字段的置信度（默认 0.9：落在 [0.85, 0.95) 抽样审核带，
    # 不会触发 ≥0.95 自动通过的绕过）
    history_reuse_field_confidence: float = 0.9

    # ------------------------------------------------------------------ 报告生成三段管线（智能体架构对齐阶段 1）
    # 「规格生成(report_spec) → 分段并行生成(report_section×N) → 结构自检(report_check)」。
    # 默认关闭：关闭时 report_generation 走既有单次 LLM 流式路径（行为与现状逐字节一致）。
    # 开启后的既定语义是**行为切换**（复验 S1）：① 图内注册 report_generation 节点
    # （with_report_node=True，条件边把 report 意图路由到报告生成 Worker）；
    # ② report 意图在 form_generation 节点透传，不再走分析式 JSON 输出（无 llm_analysis
    # 调用、无先行 message 帧），报告正文统一由报告生成 Worker 以 GBZ 331 附录 H 结构
    # Markdown 三段管线产出。
    report_pipeline_enabled: bool = False
    # Step B 分段并行上限（asyncio.Semaphore；llm_client 内置 QPS 限速另行兜底）
    report_pipeline_section_concurrency: int = 3

    # ------------------------------------------------------------------ LangGraph 原生执行桥接（架构符合度审计 A3）
    # 默认关闭：关闭时使用内置顺序执行器（行为与现状逐字节一致）。
    # 开启时经 to_langgraph() 构建 LangGraph StateGraph 原生执行（相同节点实现/
    # 检查点/事件语义）；langgraph 库未安装（可选依赖，不强装）或构建失败时
    # WARNING 回退内置执行器（回退发生在执行开始前，无副作用）。
    langgraph_bridge_enabled: bool = False

    # ------------------------------------------------------------------ 智能体架构对齐（阶段 1）
    # 意图置信升级（intent_confirm）：LLM 意图与关键词规则意图（INTENT_KEYWORDS）分歧时，
    # 插入一次带候选判定依据的 LLM 二次确认仲裁（总开销上限 2 次调用、无循环；仲裁失败 /
    # 返回非法值沿用 LLM 判定不阻断）。默认关闭：关闭时意图判定行为与现状完全一致
    intent_confirm_enabled: bool = False
    # 抽样带 LLM 审校（sample_audit）：置信度落在 [0.85, 0.94) 抽样审核带的结果增加一次
    # 审校者 LLM 复核（对照 Schema 与字段证据查值贴错字段/单位错位/表格行串行/明显不合规值），
    # 规则确认后修正（字段存在于 Schema + 建议非空且异于现值 + cast_value 类型校验通过，
    # 表格行本轮一律跳过），修正后重算置信度（G4 必填缺失封顶 0.84 语义重新应用）；
    # LLM 失败 / 解析失败跳过不改分。默认关闭：关闭时置信度链路行为与现状完全一致
    sample_audit_enabled: bool = False

    # ------------------------------------------------------------------ 表单关联图谱（Neo4j）
    # GBZ 331-2024 表单关联关系存 Neo4j；不可达时自动降级内存图（关系数据为服务内置常量）
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""

    # ------------------------------------------------------------------ 语义坐标系（智能体架构对齐阶段 2）
    # 语义坐标系 Agent：领域术语/表单场景用途/字段填写规则/表单关联的维护、嵌入与运行时消费。
    # 精确匹配（字段别名/术语命中）为确定性直接填写（置信 1.0）；语义置信度低于
    # ``semantic_match_direct_threshold``（默认 0.95）的字段，将「填写规则 + 场景用途 +
    # 术语解析」扩充进提示词后交 LLM 填报。关闭时字段映射链路与现状完全一致。
    semantic_coordinate_enabled: bool = True
    # 提示词扩充子开关（低于阈值字段的填写规则注入 LLM 抽取上下文；主开关关闭时不生效）
    semantic_prompt_enrichment_enabled: bool = True
    # 语义直接填写判定阈值：仅精确/归一化命中（确定性）计 1.0；模糊向量匹配一律低于阈值走 LLM
    semantic_match_direct_threshold: float = 0.95
    # 嵌入向量库集合前缀（terms/fields/forms 三个集合：sem_coord_terms 等）
    semantic_embed_collection_prefix: str = "sem_coord_"

    # ------------------------------------------------------------------ 上下文记忆管理（智能体架构对齐阶段 2）
    # 记忆管理 Agent：observe 阶段加载跨会话用户偏好/历史交互摘要/当前任务状态，
    # 丰富意图规格四元组（intent/spec/prompt/constraints）与执行上下文；finalize 落交互摘要。
    # 关闭时不加载记忆、不写交互记录，链路与现状完全一致。
    memory_context_enabled: bool = True
    # observe 阶段注入的最近交互条数上限
    memory_interaction_limit: int = 5

    # ------------------------------------------------------------------ AgentTeams 团队配置运行时消费（架构审计 A4）
    # agent_teams 表此前为只写配置（唯一写点 seeds，全仓无读点）。开启后 TeamLeader
    # 意图路由消费团队配置：workers[].enabled=False 的 worker 承载的意图不再作为路由
    # 候选（回退 config.intent_fallback，默认 other=知识问答）；workers[].provider /
    # config.leader_provider 作 LLM provider 路由（经既有 llm_provider_selected 通道，
    # 用户显式指定优先）。默认 false：关闭时配置零读取，意图路由行为与现状逐字节一致；
    # 配置缺失/解析失败降级现状（WARNING 不阻断）
    agent_team_config_enabled: bool = False

    # ------------------------------------------------------------------ P1：图表渲染（RO-03）
    # 逗号分隔的 matplotlib 中文字体回退链（按顺序尝试，命中即生效）
    chart_font_family: str = "Microsoft YaHei,SimHei,Noto Sans CJK SC,WenQuanYi Micro Hei"
    chart_dpi: int = 200                    # 契约强制：DPI=200，尺寸适配 A4（约 6.5in 宽）

    # ------------------------------------------------------------------ P1：资质与服务记录（SP-01~03）
    archive_workday_limit: int = 20         # 报告签发后归档时限（工作日）
    # 节假日清单（逗号分隔 YYYY-MM-DD；P1 仅跳过周末 + 本配置，法定节假日需人工维护）
    holidays: Optional[str] = None
    archive_scan_interval_seconds: int = 86400  # SP-03 逾期扫描周期（默认每日）

    @property
    def chart_font_list(self) -> List[str]:
        """解析图表中文字体回退链为列表。"""
        return [item.strip() for item in (self.chart_font_family or "").split(",") if item.strip()]

    @property
    def holiday_dates(self) -> List[str]:
        """解析节假日配置为日期字符串列表（YYYY-MM-DD）。"""
        return [item.strip() for item in (self.holidays or "").split(",") if item.strip()]

    @field_validator("llm_temperature")
    @classmethod
    def _check_temperature(cls, value: float) -> float:
        """LLM temperature 允许区间 0.0~0.2，推荐 0.1~0.2（v6.0 强制约束）。"""
        if not 0.0 <= value <= 0.2:
            raise ValueError("LLM_TEMPERATURE 必须位于 0.0~0.2 区间（推荐 0.1~0.2，强制约束）")
        return value

    @field_validator("llm_provider")
    @classmethod
    def _check_llm_provider(cls, value: str) -> str:
        """主模型 provider 必须在注册表内。"""
        if value not in LLM_PROVIDER_LABELS:
            raise ValueError(f"LLM_PROVIDER 必须为 {' / '.join(LLM_PROVIDER_LABELS)} 之一，实际：{value}")
        return value

    @model_validator(mode="after")
    def _check_security_baseline(self) -> "Settings":
        """安全基线（S5）：启用鉴权时必须显式提供 JWT_SECRET，禁止启动。"""
        if self.auth_enabled and not self.jwt_secret:
            raise ValueError(
                "AUTH_ENABLED=true 时必须配置 JWT_SECRET 环境变量"
                "（安全红线：禁止回退到默认/可预测密钥）"
            )
        return self

    @property
    def llm_provider_specs(self) -> Dict[str, Dict[str, Any]]:
        """可选 LLM 供应商注册表（DeepSeek V4 Pro 默认 / GLM 5.3 / Qwen 3.8 多模态）。

        兼容旧配置：LLM_API_KEY / LLM_BASE_URL / LLM_MODEL 按 base_url 域名归属到对应
        供应商（缺省视为 GLM 历史默认端点），不会误覆盖其他供应商的默认模型。
        """
        specs = {
            "deepseek": {
                "label": LLM_PROVIDER_LABELS["deepseek"],
                "base_url": self.deepseek_base_url,
                "model": self.deepseek_model,
                "api_key": self.deepseek_api_key,
            },
            "glm": {
                "label": LLM_PROVIDER_LABELS["glm"],
                "base_url": self.glm_base_url,
                "model": self.glm_model,
                "api_key": self.glm_api_key,
            },
            "qwen": {
                "label": LLM_PROVIDER_LABELS["qwen"],
                "base_url": self.qwen_base_url,
                "model": self.qwen_model,
                "api_key": self.qwen_api_key,
            },
        }
        legacy = self._legacy_provider_name()
        if legacy:
            spec = specs[legacy]
            if self.llm_base_url:
                spec["base_url"] = self.llm_base_url
            if self.llm_model:
                spec["model"] = self.llm_model
            spec["api_key"] = spec["api_key"] or self.llm_api_key
        return specs

    def _legacy_provider_name(self) -> Optional[str]:
        """推断旧版 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL 归属的供应商。"""
        if not (self.llm_api_key or self.llm_base_url or self.llm_model):
            return None
        url = (self.llm_base_url or "").lower()
        if "deepseek" in url:
            return "deepseek"
        if "dashscope" in url or "aliyuncs" in url:
            return "qwen"
        return "glm"  # bigmodel 或未配置端点：历史默认即 GLM

    @property
    def llm_ready(self) -> bool:
        """是否配置了任一可用远程 LLM 密钥（否则进入 Mock/规则降级模式）。"""
        return any(bool(spec["api_key"]) for spec in self.llm_provider_specs.values())

    @property
    def use_mock_llm(self) -> bool:
        """MockLLM 模式判定：显式 mock，或 auto 模式下未配置密钥。"""
        if self.llm_mode == "mock":
            return True
        if self.llm_mode == "remote":
            return False
        return not self.llm_ready

    @property
    def label_studio_ready(self) -> bool:
        """Label Studio 是否已配置（未配置时标注功能降级为本地任务）。"""
        return bool(self.label_studio_url and self.label_studio_token)

    @property
    def pdf_font_file_list(self) -> List[str]:
        """解析 PDF 字体配置为列表。"""
        if not self.pdf_font_files:
            return []
        return [item.strip() for item in self.pdf_font_files.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回全局单例配置（供 FastAPI 依赖注入与模块级使用）。"""
    return Settings()
