# -*- coding: utf-8 -*-
"""存量库「表单填报-字段映射」提示词格式修复（幂等）。

背景（session 6a783ddc 零命中故障复盘）：种子提示词第 3 条要求输出
``{"mappings": [...]}``，而抽取链路 user 消息实际要求 ``{"values", "tables"}``——
格式指令冲突会显著拉长思考型模型（deepseek-v4-pro）的推理链，叠加 4096 输出
预算耗尽后正文为空，整批抽取静默失败。

seeds 幂等（已存在则跳过）不会更新存量行，本脚本对已部署环境做一次性就地修复：
- ``prompts.content`` 与其全部 ``prompt_versions.content`` 中含旧 mappings 格式的
  行更新为 seeds 中的新内容（版本号不变；已修复的行自动跳过）。

用法（工作目录 ``backend/``）::

    python scripts/fix_extract_prompt_format.py          # 修复并打印结果
    python scripts/reset_database.py 后无需执行（新库直接用新种子）
"""

from __future__ import annotations

import asyncio
import os
import sys

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from sqlalchemy import select  # noqa: E402

PROMPT_NAME = "表单填报-字段映射"
OLD_MARKER = '"mappings"'
NEW_MARKER = "格式以用户消息开头的格式说明为准"


def _new_content() -> str:
    from seeds.prompts import DEFAULT_PROMPTS

    for item in DEFAULT_PROMPTS:
        if item["name"] == PROMPT_NAME:
            return str(item["content"])
    raise SystemExit(f"[失败] seeds.prompts 中未找到「{PROMPT_NAME}」")


async def main_async() -> None:
    from app.db import get_session_factory
    from app.models import Prompt, PromptVersion

    new_content = _new_content()
    factory = get_session_factory()
    async with factory() as session:
        prompts = (
            await session.execute(select(Prompt).where(Prompt.name == PROMPT_NAME))
        ).scalars().all()
        if not prompts:
            print(f"库中不存在「{PROMPT_NAME}」，无需修复。")
            return
        fixed = 0
        for prompt in prompts:
            if NEW_MARKER in (prompt.content or ""):
                print(f"prompt {prompt.prompt_id} 已是新格式，跳过。")
            elif OLD_MARKER in (prompt.content or ""):
                prompt.content = new_content
                fixed += 1
                print(f"prompt {prompt.prompt_id} content 已更新。")
            versions = (
                await session.execute(
                    select(PromptVersion).where(PromptVersion.prompt_id == prompt.prompt_id)
                )
            ).scalars().all()
            for version in versions:
                if NEW_MARKER in (version.content or ""):
                    continue
                if OLD_MARKER in (version.content or ""):
                    version.content = new_content
                    fixed += 1
                    print(f"prompt_version {version.version_id}（{version.version}）已更新。")
        await session.commit()
        print(f"完成：共更新 {fixed} 行。")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
