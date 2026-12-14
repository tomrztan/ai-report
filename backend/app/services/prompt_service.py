# -*- coding: utf-8 -*-
"""提示词版本管理服务（PV-01~07 / H1~H8）。

规则：
- 版本号 ``主.次.修订``（如 v1.0.0）；保存即建版本（H4 内容变化时次版本 +1）；
- 回滚以**新版本**形式生效（H8：历史不删除，``is_active`` 迁移到新版本）；
- 加载到会话即锁定（H7 / PV-06：``prompt_loads.released_at`` 为空即锁定中），
  会话期间以锁定版本为准；会话结束或显式卸载时写 ``released_at``。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import ErrorCode
from app.core.errors import ConflictError, NotFoundError
from app.core.tenant import (
    apply_tenant_filter,
    current_principal,
    ensure_tenant_owned_row,
    tenant_values,
)
from app.models import Conversation, Prompt, PromptLoad, PromptVersion
from app.utils.logging import get_logger, log_calls
from app.utils.pagination import paginate

logger = get_logger(__name__)

_VERSION_PATTERN = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())


def bump_version(version: str, level: str = "minor") -> str:
    """版本号递增（主.次.修订）。

    Args:
        version: 当前版本（如 ``v1.2.3``）。
        level: ``major`` / ``minor`` / ``patch``。
    """
    match = _VERSION_PATTERN.match(version or "")
    major, minor, patch = (1, 0, 0) if not match else (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if level == "major":
        major, minor, patch = major + 1, 0, 0
    elif level == "minor":
        minor += 1
        patch = 0
    else:
        patch += 1
    return f"v{major}.{minor}.{patch}"


@log_calls
async def get_prompt(session: AsyncSession, prompt_id: str) -> Prompt:
    """获取提示词主记录，不存在抛 40401。

    MT-B2 S-02：提示词为**混合归属**表（tenant_id NULL = 平台内置基线，全租户可读），
    读路径用 include_shared 过滤；写路径（update/rollback）另行 ensure_tenant_owned_row 拦截。
    """
    prompt = (
        await session.execute(
            apply_tenant_filter(
                select(Prompt).where(Prompt.prompt_id == prompt_id), Prompt, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if prompt is None:
        raise NotFoundError(f"提示词不存在：{prompt_id}", code=ErrorCode.NOT_FOUND)
    return prompt


@log_calls
async def create_prompt(
    session: AsyncSession,
    *,
    name: str,
    category: str,
    content: str,
    description: Optional[str] = None,
    created_by: Optional[str] = None,
) -> tuple[Prompt, PromptVersion]:
    """创建提示词并自动建立 v1.0.0 版本（H3 / PV-02）。

    MT-B2 S-02：写路径落租户归属（租户自建提示词 tenant_id=本租户；auth-off 空 dict 行为不变）。
    """
    prompt = Prompt(
        prompt_id=new_uuid(),
        name=name,
        category=category,
        content=content,
        current_version="v1.0.0",
        description=description,
        created_by=created_by,
        **tenant_values(Prompt),
    )
    version = PromptVersion(
        version_id=new_uuid(),
        prompt_id=prompt.prompt_id,
        version="v1.0.0",
        content=content,
        changelog="初始版本",
        is_active=True,
        **tenant_values(PromptVersion),
    )
    session.add_all([prompt, version])
    await session.flush()
    logger.info("prompt_created | prompt_id=%s | version=v1.0.0", prompt.prompt_id)
    return prompt, version


@log_calls
async def update_prompt(
    session: AsyncSession,
    prompt_id: str,
    *,
    content: str,
    changelog: Optional[str] = None,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> tuple[Prompt, PromptVersion]:
    """保存修改（H4）：内容未变化返回 40901（避免空版本），变化则新建次版本。

    MT-B2 S-02：平台内置提示词（tenant_id NULL）写拦截 → 403（S-02 裁定）。
    """
    prompt = await get_prompt(session, prompt_id)
    ensure_tenant_owned_row(prompt, what="提示词")
    if name:
        prompt.name = name
    if description is not None:
        prompt.description = description
    if content == prompt.content:
        raise ConflictError("提示词内容未变化，不创建新版本")

    new_version = bump_version(prompt.current_version, "minor")
    await session.execute(
        update(PromptVersion)
        .where(PromptVersion.prompt_id == prompt_id, PromptVersion.is_active.is_(True))
        .values(is_active=False)
    )
    version = PromptVersion(
        version_id=new_uuid(),
        prompt_id=prompt_id,
        version=new_version,
        content=content,
        changelog=changelog or f"由 {prompt.current_version} 升级",
        is_active=True,
        # S-02：版本行跟随主记录归属（此处必为本租户，平台行已被上行拦截）
        **tenant_values(PromptVersion),
    )
    prompt.content = content
    prompt.current_version = new_version
    session.add(version)
    await session.flush()
    logger.info("prompt_version_created | prompt_id=%s | version=%s", prompt_id, new_version)
    return prompt, version


@log_calls
async def list_versions(session: AsyncSession, prompt_id: str) -> list[PromptVersion]:
    """版本历史列表（H5，版本倒序）。

    MT-B2 S-02：版本行继承主记录归属，查询补 include_shared 过滤（纵深防御，
    主记录 get_prompt 已做归属校验）。
    """
    await get_prompt(session, prompt_id)
    rows = (
        await session.execute(
            apply_tenant_filter(
                select(PromptVersion)
                .where(PromptVersion.prompt_id == prompt_id)
                .order_by(PromptVersion.created_at.desc(), PromptVersion.id.desc()),
                PromptVersion, include_shared=True,
            )
        )
    ).scalars().all()
    return list(rows)


@log_calls
async def get_version(session: AsyncSession, prompt_id: str, version: str) -> PromptVersion:
    """获取指定版本内容（H6），不存在抛 40401（跨租户同文案，不泄露存在性）。"""
    row = (
        await session.execute(
            apply_tenant_filter(
                select(PromptVersion).where(
                    PromptVersion.prompt_id == prompt_id, PromptVersion.version == version
                ),
                PromptVersion, include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"提示词版本不存在：{prompt_id}@{version}", code=ErrorCode.NOT_FOUND)
    return row


@log_calls
async def load_version_to_session(
    session: AsyncSession, prompt_id: str, version: str, session_id: str
) -> dict[str, Any]:
    """加载指定版本到会话（H7 / PV-04 / PV-06）：加载即锁定，重复加载返回已有记录。

    MT-B1 S3：会话查询接租户过滤（防御纵深——路由层已做归属校验，直连服务层
    调用同样不落跨租户绑定；auth-off 直通行为不变）。
    """
    await get_prompt(session, prompt_id)
    version_row = await get_version(session, prompt_id, version)
    conversation = (
        await session.execute(
            apply_tenant_filter(
                select(Conversation).where(Conversation.session_id == session_id), Conversation,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise NotFoundError(f"会话不存在：{session_id}", code=ErrorCode.NOT_FOUND)

    existing = (
        await session.execute(
            select(PromptLoad).where(
                PromptLoad.prompt_id == prompt_id,
                PromptLoad.session_id == session_id,
                PromptLoad.released_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        loaded_version = await get_version_by_id(session, existing.version_id)
        return _load_payload(existing, loaded_version, locked=True, reused=True)

    load = PromptLoad(
        load_id=new_uuid(),
        prompt_id=prompt_id,
        version_id=version_row.version_id,
        session_id=session_id,
        # QL-04 R-02：写入路径强制落租户归属（auth-on 时漏写会让本模块的租户读过滤
        # 永远查不到行，锁定语义静默失效；auth-off 空 dict 行为不变）
        **tenant_values(PromptLoad),
    )
    session.add(load)
    context = dict(conversation.context or {})
    context.setdefault("prompt_version_ids", {})[prompt_id] = version_row.version_id
    context["prompt_locked"] = True
    conversation.context = context
    await session.flush()
    logger.info("prompt_version_loaded | prompt_id=%s | version=%s | session=%s", prompt_id, version, session_id)
    return _load_payload(load, version_row, locked=True, reused=False)


async def get_version_by_id(session: AsyncSession, version_id: str) -> PromptVersion:
    row = (
        await session.execute(select(PromptVersion).where(PromptVersion.version_id == version_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"版本记录不存在：{version_id}", code=ErrorCode.NOT_FOUND)
    return row


def _load_payload(load: PromptLoad, version: PromptVersion, *, locked: bool, reused: bool) -> dict[str, Any]:
    return {
        "load_id": load.load_id,
        "prompt_id": load.prompt_id,
        "version_id": load.version_id,
        "version": version.version,
        "session_id": load.session_id,
        "loaded_at": load.loaded_at,
        "locked": locked,
        "reused": reused,
    }


@log_calls
async def release_session_loads(session: AsyncSession, session_id: str) -> int:
    """会话结束/删除时解锁该会话全部提示词加载记录（写 ``released_at``）。

    QL-04 R-02：update 语句同样接租户过滤（纵深防御——本会话的 load 行必属本租户，
    过滤不改变结果集，但杜绝任何异常残留跨租户行被本租户上下文释放）。
    """
    result = await session.execute(
        apply_tenant_filter(
            update(PromptLoad)
            .where(PromptLoad.session_id == session_id, PromptLoad.released_at.is_(None))
            .values(released_at=datetime.now(timezone.utc)),
            PromptLoad,
        )
    )
    count = int(result.rowcount or 0)
    if count:
        logger.info("prompt_loads_released | session_id=%s | count=%d", session_id, count)
    return count


@log_calls
async def rollback_prompt(session: AsyncSession, prompt_id: str, version: str) -> dict[str, Any]:
    """回滚到指定版本（H8 / PV-05）：以新版本（修订号 +1）形式生效，历史不删除。

    MT-B2 S-02：平台内置提示词写拦截 → 403（与 update_prompt 同口径）。
    """
    prompt = await get_prompt(session, prompt_id)
    ensure_tenant_owned_row(prompt, what="提示词")
    source = await get_version(session, prompt_id, version)
    if source.content == prompt.content:
        raise ConflictError(f"当前版本已是 {version}，无需回滚")

    new_version = bump_version(prompt.current_version, "patch")
    await session.execute(
        update(PromptVersion)
        .where(PromptVersion.prompt_id == prompt_id, PromptVersion.is_active.is_(True))
        .values(is_active=False)
    )
    row = PromptVersion(
        version_id=new_uuid(),
        prompt_id=prompt_id,
        version=new_version,
        content=source.content,
        changelog=f"回滚自 {version}",
        is_active=True,
        # S-02：版本行跟随主记录归属（此处必为本租户，平台行已被上行拦截）
        **tenant_values(PromptVersion),
    )
    prompt.content = source.content
    prompt.current_version = new_version
    session.add(row)
    await session.flush()
    logger.info("prompt_rollback | prompt_id=%s | from=%s | to=%s", prompt_id, version, new_version)
    return {
        "prompt_id": prompt_id,
        "current_version": new_version,
        "version_id": row.version_id,
        "rollback_from": version,
        "content": source.content,
    }


@log_calls
async def list_prompts(
    session: AsyncSession,
    *,
    category: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Prompt], int]:
    """提示词分页列表（H1）。

    MT-B2 S-02：混合归属口径——本租户自建 + 平台内置基线（NULL 行）可见，
    其他租户的私有提示词不出现在列表。
    """
    stmt = apply_tenant_filter(
        select(Prompt).order_by(Prompt.updated_at.desc()), Prompt, include_shared=True,
    )
    if category:
        stmt = stmt.where(Prompt.category == category)
    if keyword:
        stmt = stmt.where(Prompt.name.contains(keyword, autoescape=True))  # B6：转义通配符
    return await paginate(session, stmt, page, page_size)


@log_calls
async def get_locked_prompt_content(session: AsyncSession, session_id: str, category: str) -> Optional[str]:
    """读取会话中锁定的提示词内容（Agent 运行时使用；未锁定返回 None 走默认提示词）。

    QL-04 R-02：PromptLoad 读路径接租户过滤（跨租户会话 id 不可借锁定解析读到他方
    锁定内容；auth-off 直通行为不变）。
    """
    row = (
        await session.execute(
            apply_tenant_filter(
                select(PromptLoad)
                .join(Prompt, Prompt.prompt_id == PromptLoad.prompt_id)
                .where(PromptLoad.session_id == session_id, Prompt.category == category,
                       PromptLoad.released_at.is_(None)),
                PromptLoad,
            )
            # 后加载者胜出：显式 H7 加载覆盖自动加载；loaded_at 同秒并列时按 id（自增
            # 主键，插入顺序）次级排序，保证跨库（sqlite CURRENT_TIMESTAMP 秒级）确定性
            .order_by(PromptLoad.loaded_at.desc(), PromptLoad.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    version = await get_version_by_id(session, row.version_id)
    return version.content


async def latest_active_prompt_content(session: AsyncSession, category: str) -> Optional[str]:
    """读取某类别最新 active 版本内容（无锁定 load 时的自动兜底；不存在返回 None）。

    MT-B2 S-02 两段式解析（同类别本租户与平台内置并存时租户优先）：
    1. 本租户最新 active（严格过滤）；
    2. 平台内置（tenant_id NULL）最新 active。
    auth-off 直通：第一段即既有行为（全表最新 active），逐字节不变。
    """
    # 第 1 段：本租户最新 active（auth-on 租户身份；auth-off/平台/系统上下文直通）
    row = (
        await session.execute(
            apply_tenant_filter(
                apply_tenant_filter(
                    select(PromptVersion)
                    .join(Prompt, Prompt.prompt_id == PromptVersion.prompt_id)
                    .where(Prompt.category == category, PromptVersion.is_active.is_(True))
                    .order_by(PromptVersion.created_at.desc(), PromptVersion.id.desc())
                    .limit(1),
                    PromptVersion, include_shared=False,
                ),
                Prompt, include_shared=False,
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        return row.content
    # 第 2 段：平台内置最新 active（tenant_id NULL 行；系统/平台上下文在第 1 段已直通取回）
    principal = current_principal()
    if principal is None or not get_settings().auth_enabled or principal.is_platform:
        return None
    row = (
        await session.execute(
            select(PromptVersion)
            .join(Prompt, Prompt.prompt_id == PromptVersion.prompt_id)
            .where(
                Prompt.category == category,
                PromptVersion.is_active.is_(True),
                PromptVersion.tenant_id.is_(None),
                Prompt.tenant_id.is_(None),
            )
            .order_by(PromptVersion.created_at.desc(), PromptVersion.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row.content if row is not None else None


@log_calls
async def resolve_prompt_content(
    session: AsyncSession, session_id: str, category: str, default: Optional[str] = None
) -> Optional[str]:
    """解析会话生效的提示词内容（H7 语义落地，Agent 运行时统一入口）。

    解析顺序：
    1. 该会话该类别的锁定 load 内容（``get_locked_prompt_content``；手动加载即锁定，
       会话期间不变，新发布版本不影响）；
    2. 该类别最新 active 版本内容（存量会话无 load 时的自动兜底）；
    3. ``default``（调用方内置默认提示词）。

    查询失败仅 WARNING 并返回 ``default``，不阻断对话主流程。
    """
    try:
        locked = await get_locked_prompt_content(session, session_id, category)
        if locked:
            return locked
        latest = await latest_active_prompt_content(session, category)
        if latest:
            return latest
    except Exception:  # noqa: BLE001 - 提示词解析失败不影响对话主流程
        logger.warning(
            "resolve_prompt_content_failed | session_id=%s | category=%s", session_id, category,
            exc_info=True,
        )
    return default


@log_calls
async def ensure_session_prompt_loads(session: AsyncSession, session_id: str) -> int:
    """新会话创建时自动锁定全部存在 active 版本的提示词最新版本（幂等）。

    - 复用 ``load_version_to_session`` 的落库口径：prompt_loads 写入 + 会话 context
      记录 ``prompt_version_ids`` 与 ``prompt_locked``；
    - 幂等：该提示词已有未释放 load 的跳过；
    - 异常仅 WARNING 不阻断对话（返回已写入条数，失败返回 0）。
    """
    try:
        conversation = (
            await session.execute(
                # MT-B1 S3：会话查询接租户过滤（防御纵深；auth-off 直通行为不变）
                apply_tenant_filter(
                    select(Conversation).where(Conversation.session_id == session_id), Conversation,
                )
            )
        ).scalar_one_or_none()
        if conversation is None:
            logger.warning("ensure_session_prompt_loads_no_conversation | session_id=%s", session_id)
            return 0
        # 每个 prompt 的最新 active 版本（单查询取回后按 prompt 去重，保留最新一条）
        # MT-B2 S-02：混合归属口径——本租户自建 + 平台内置基线（NULL 行）都可自动锁定；
        # 其他租户私有提示词不出现在结果集（PromptVersion 与 Prompt 双层过滤，
        # 版本行继承主记录归属，两条件一致收敛）
        rows = (
            await session.execute(
                apply_tenant_filter(
                    apply_tenant_filter(
                        select(PromptVersion)
                        .join(Prompt, Prompt.prompt_id == PromptVersion.prompt_id)
                        .where(PromptVersion.is_active.is_(True))
                        .order_by(PromptVersion.created_at.desc(), PromptVersion.id.desc()),
                        PromptVersion, include_shared=True,
                    ),
                    Prompt, include_shared=True,
                )
            )
        ).scalars().all()
        latest_by_prompt: dict[str, PromptVersion] = {}
        for version in rows:
            latest_by_prompt.setdefault(version.prompt_id, version)
        if not latest_by_prompt:
            return 0
        existing_ids = set(
            (
                await session.execute(
                    select(PromptLoad.prompt_id).where(
                        PromptLoad.session_id == session_id, PromptLoad.released_at.is_(None)
                    )
                )
            ).scalars().all()
        )
        context = dict(conversation.context or {})
        created = 0
        for prompt_id, version in latest_by_prompt.items():
            if prompt_id in existing_ids:
                continue  # 幂等：已锁定（含手动 H7）的提示词不覆盖
            session.add(PromptLoad(
                load_id=new_uuid(),
                prompt_id=prompt_id,
                version_id=version.version_id,
                session_id=session_id,
                # QL-04 R-02：写入路径强制落租户归属（与 load_version_to_session 同口径）
                **tenant_values(PromptLoad),
            ))
            context.setdefault("prompt_version_ids", {})[prompt_id] = version.version_id
            context["prompt_locked"] = True
            created += 1
        if created:
            conversation.context = context
            await session.flush()
            logger.info(
                "session_prompt_loads_ensured | session_id=%s | created=%d", session_id, created,
            )
        return created
    except Exception:  # noqa: BLE001 - 自动加载失败不阻断对话创建
        logger.warning("ensure_session_prompt_loads_failed | session_id=%s", session_id, exc_info=True)
        return 0
