# -*- coding: utf-8 -*-
"""MockLLM / 规则式降级模式（强制约束：无 LLM_API_KEY 时系统必须可运行）。

适用场景：
- 本地开发与单元/集成测试（不依赖外部 API、确定性输出、零耗时）；
- 远程 LLM 与 Ollama fallback 均不可用时的最终降级（保证 Agent 链路不中断，
  并在结果 ``confidence_details`` 中标注 ``llm_provider=mock`` 以便审核侧识别）。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.utils.logging import get_logger, log_calls

logger = get_logger(__name__)

_MOCK_JSON_TEMPLATES: dict[str, dict[str, Any]] = {
    "intent": {"intent": "form_fill", "generation_type": "form", "confidence": 0.9},
    "field_mapping": {"mappings": [], "confidence": 0.85},
    "analysis": {"conclusion": "按 GBZ 331—2024 执行检测", "confidence": 0.88},
}


class MockLLMClient:
    """确定性 Mock 客户端：接口与 ``LLMClient`` 完全一致，可无缝替换。"""

    provider = "mock"

    @log_calls
    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        task: str = "generic",
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """返回确定性响应（含 token 估算，保证日志与指标结构一致）。"""
        user_text = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        if json_mode:
            payload = self._json_payload(task, user_text)
            text = json.dumps(payload, ensure_ascii=False)
        else:
            text = self._text_payload(task, user_text)
        return {
            "text": text,
            "model": "mock-llm",
            "provider": self.provider,
            "prompt_tokens": self._estimate(user_text),
            "completion_tokens": self._estimate(text),
            "biz_success": True,
            "error_code": None,
        }

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        task: str = "generic",
        temperature: float | None = None,
        max_tokens: int | None = None,
    ):
        """流式返回（按句子切片，模拟增量输出）。"""
        user_text = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        text = self._text_payload(task, user_text)
        for chunk in self._split_chunks(text):
            yield chunk

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _estimate(text: str) -> int:
        """粗略 token 估算（中文按 1 字 ≈ 1 token，英文按 4 字符 ≈ 1 token）。"""
        if not text:
            return 0
        cjk = len(re.findall(r"[一-鿿]", text))
        return max(1, cjk + (len(text) - cjk) // 4)

    def _text_payload(self, task: str, user_text: str) -> str:
        digest = hashlib.md5(user_text.encode("utf-8")).hexdigest()[:6]
        head = user_text.strip().replace("\n", " ")[:60]
        if task == "report":
            return (
                f"已按 GBZ 331—2024 附录 H 结构生成报告正文（Mock 模式，摘要号 {digest}）。\n\n"
                f"**编制说明**\n\n- 输入要点：{head}\n- 检测依据：GBZ 331—2024《职业卫生技术服务工作规范》\n"
                f"- 评价结论：检测结果符合职业接触限值要求（待人工确认）\n"
            )
        if task == "analysis":
            return (
                f"已完成分析（Mock 模式，摘要号 {digest}）：{head}\n\n"
                "1. 危害因素识别：按工艺描述与标准限值对照。\n"
                "2. 建议措施：优先工程控制，其次个体防护。\n"
            )
        return (
            f"已根据您的描述完成填写（Mock 模式，摘要号 {digest}）。\n\n"
            f"- 输入要点：{head}\n"
            "- 填充策略：按模板 Schema 顺序填充，空字段保留占位。\n"
            "- 提示：未配置 LLM_API_KEY，当前为规则式降级模式。"
        )

    def _json_payload(self, task: str, user_text: str) -> dict[str, Any]:
        payload = dict(_MOCK_JSON_TEMPLATES.get(task, {"ok": True}))
        payload.setdefault("digest", hashlib.md5(user_text.encode("utf-8")).hexdigest()[:6])
        return payload

    @staticmethod
    def _split_chunks(text: str, size: int = 24) -> list[str]:
        return [text[index:index + size] for index in range(0, len(text), size)] or [""]
