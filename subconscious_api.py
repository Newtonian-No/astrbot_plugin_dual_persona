"""
subconscious_api.py — 潜意识独立异步 LLM 调用封装

本模块负责向独立的（或主 provider 回退的）LLM 发送轻量请求，
提取用户消息中隐含的情绪状态，返回简短的格式化情绪短语。

设计原则：
    1. 使用 openai.AsyncOpenAI 客户端，兼容所有 OpenAI 协议端点。
    2. 独立 API 优先；若未配置，可接收主 provider 的 client 做回退。
    3. 严格 5 秒超时；任何异常均回退到默认情绪 "[平静]"。
    4. 从 LLM 返回中提取方括号包裹的短语；若无法提取则用原始返回。
    5. Session 复用：整个插件生命周期共用一个 AsyncOpenAI 实例。
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Optional

from openai import AsyncOpenAI

from .config import SubconsciousAPIConfig
from .prompts_template import FALLBACK_EMOTION

logger = logging.getLogger("astrbot_dual_persona.subconscious")

# 潜意识请求的超时秒数
EMOTION_TIMEOUT: float = 5.0

# 用于从 LLM 响应中提取方括号情绪短语的正则
EMOTION_EXTRACT_RE: re.Pattern[str] = re.compile(r"\[([^\]]*)\]")


# ---------------------------------------------------------------------------
# SubconsciousClient
# ---------------------------------------------------------------------------


class SubconsciousClient:
    """潜意识 LLM 客户端。

    生命周期：在插件 __init__ 时创建，__del__ 或显式 shutdown() 时释放。

    两种工作模式：
        1. 独立模式：使用 subconscious_api_config 中配置的独立端点。
        2. 回退模式：调用 fetch_emotion() 时传入主 provider 的 AsyncOpenAI 实例。

    Usage:
        client = SubconsciousClient(api_config)
        emotion = await client.fetch_emotion(
            user_text="今天天气真好",
            sub_prompt="你是情感探测器，请用[情绪]格式简短输出。",
            fallback_client=main_async_openai,   # 可选，独立 API 为空时使用
            fallback_model="gpt-3.5-turbo",     # 可选
        )
    """

    def __init__(self, api_config: SubconsciousAPIConfig) -> None:
        """初始化潜意识客户端。

        Args:
            api_config: 独立潜意识 API 配置（可能全部为空）。
        """
        self._config: SubconsciousAPIConfig = api_config
        self._client: Optional[AsyncOpenAI] = None

        # 若独立 API 已完整配置，直接创建客户端
        if self._config.is_fully_configured():
            self._client = AsyncOpenAI(
                base_url=self._config.base_url,
                api_key=self._config.api_key,
            )
            logger.info(
                f"潜意识客户端已就绪 (model={self._config.model_name})"
            )
        else:
            logger.info(
                "独立潜意识 API 未完整配置，将在首次调用时使用主 provider 回退"
            )

    # ------------------------------------------------------------------
    # 公共接口
    # ------------------------------------------------------------------

    async def fetch_emotion(
        self,
        user_text: str,
        sub_prompt: str,
        fallback_client: Optional[AsyncOpenAI] = None,
        fallback_model: str = "",
    ) -> str:
        """异步提取用户消息中的情绪状态。

        流程：
            1. 选择客户端（独立 > 回退 > 返回默认）。
            2. 组装极简请求（System = sub_prompt, User = user_text）。
            3. 异步调用 + 5s 超时。
            4. 从响应中提取 [...] 格式的情绪短语。
            5. 任何异常 → 返回 "[平静]"。

        Args:
            user_text: 用户原始消息文本。
            sub_prompt: 潜意识 System Prompt（来自当前人格配置）。
            fallback_client: 主 provider 的 AsyncOpenAI 实例，独立 API 不可用时使用。
            fallback_model: 回退模型的名称。

        Returns:
            格式化情绪短语，如 "[极度好奇]"、"[平静]"。
        """
        # ---- 1. 确定使用的客户端和模型 ----
        client: Optional[AsyncOpenAI] = None
        model: str = ""

        if self._client is not None:
            # 优先使用独立配置
            client = self._client
            model = self._config.model_name
        elif fallback_client is not None and fallback_model:
            # 回退到主 provider
            client = fallback_client
            model = fallback_model
            logger.debug(f"使用主 provider 回退 (model={fallback_model})")
        else:
            logger.warning("无可用潜意识客户端，直接返回 [平静]")
            return FALLBACK_EMOTION

        # ---- 2. 组装请求并调用 ----
        if not sub_prompt.strip():
            # 未配置潜意识 Prompt，不做请求，直接回退
            logger.debug("sub_prompt 为空，跳过潜意识调用")
            return FALLBACK_EMOTION

        try:
            # 带超时的异步调用
            response = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": sub_prompt},
                        {"role": "user", "content": user_text},
                    ],
                    max_tokens=32,          # 情绪短语仅需极少 token
                    temperature=0.3,        # 低温度保证输出稳定
                ),
                timeout=EMOTION_TIMEOUT,
            )

            # 提取 LLM 响应文本
            raw_output = response.choices[0].message.content or ""
            raw_output = raw_output.strip()

            # ---- 3. 提取情绪短语 ----
            emotion = self._extract_emotion(raw_output)
            logger.debug(
                f"潜意识返回: raw={raw_output!r} → emotion={emotion!r}"
            )
            return emotion

        except asyncio.TimeoutError:
            logger.warning(f"潜意识 API 超时 ({EMOTION_TIMEOUT}s)，回退到 [平静]")
            return FALLBACK_EMOTION
        except Exception as exc:
            logger.warning(
                f"潜意识 API 调用失败: {type(exc).__name__}: {exc}，回退到 [平静]"
            )
            return FALLBACK_EMOTION

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_emotion(raw: str) -> str:
        """从 LLM 原始输出中提取 [...] 格式情绪短语。

        优先匹配方括号内容；若无匹配则回退到截取开头 16 字符。
        总是确保返回值以 [ 开头、] 结尾。

        Args:
            raw: LLM 原始响应文本。

        Returns:
            格式化情绪短语，如 "[极度好奇]"。
        """
        match = EMOTION_EXTRACT_RE.search(raw)
        if match:
            emotion = match.group(1).strip()
            return f"[{emotion}]"
        # 无方括号：截取第一句做情绪描述
        short = raw.split("\n")[0].strip()[:16]
        if not short:
            return FALLBACK_EMOTION
        return f"[{short}]"

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def shutdown(self) -> None:
        """优雅关闭底层 HTTP 会话。"""
        if self._client is not None:
            await self._client.close()
            logger.info("潜意识客户端已关闭")
        self._client = None
