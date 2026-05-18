"""
main.py — AstrBot 双重人格插件入口

本文件是插件的唯一入口点，实现了：
    1. 插件注册与生命周期管理（基于 AstrBot Star 基类）。
    2. @filter.on_llm_request() 钩子 —— A→B→C 三步流水线。
    3. /dp 指令组：运行时查看人格列表、切换人格、查看状态。

架构概览
---------
    A. 意图嗅探 (Router)
       ├── 匹配 /c 前缀 或 code_trigger_regex → 代码专家分支
       └── 否则 → 进入潜意识分支 (B)

    B. 潜意识激活 (Subconscious)
       ├── 使用独立 API 或主 provider 回退
       ├── 发起异步 LLM 调用获取情绪短语
       └── 超时/异常 → 回退为 "[平静]"

    C. 主意识融合 (Main Consciousness)
       ├── 将情绪短语注入 active_persona 的主意识 Prompt
       ├── 覆写 req.system_prompt
       └── 覆写 req.temperature → persona_mode_temp，放行

指令
----
    /dp list        — 列出所有人格及其激活状态
    /dp use <name>  — 切换激活人格
    /dp status      — 查看当前插件状态
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Optional

# ---------------------------------------------------------------------------
# AstrBot V3 导入 — 版本兼容说明
#
# 以下导入基于 AstrBot V3 官方 API 约定。
# 若你的 AstrBot 版本路径不同，请参考官方文档调整。
# ---------------------------------------------------------------------------

try:
    from astrbot.api.plugin import Star, AstrBotConfig, register
    from astrbot.api.filter import filter
    from astrbot.api.event import ProviderRequest, Context, MessageEvent
    from astrbot.api.provider import Provider
except ImportError as exc:
    raise ImportError(
        "无法导入 AstrBot V3 API。"
        "请确保 astrbot_plugin_dual_persona 已安装在 AstrBot 的插件目录中。"
        f"原始错误: {exc}"
    )

# ---------------------------------------------------------------------------
# 插件内部模块
# ---------------------------------------------------------------------------

from .config import (
    PersonaItem,
    PluginConfig,
    SubconsciousAPIConfig,
    TemperatureSettings,
)
from .prompts_template import (
    CODE_PREFIX,
    FALLBACK_EMOTION,
    build_code_system_prompt,
    build_persona_system_prompt,
    is_code_intent,
    make_emotion_line,
)
from .subconscious_api import SubconsciousClient

logger = logging.getLogger("astrbot_dual_persona")


# ============================================================================
# 插件主体
# ============================================================================


@register(
    name="astrbot_plugin_dual_persona",
    author="AstrBot Plugin Contributors",
    desc="双层意识流人格插件：潜意识提取情感 → 主意识表达。支持代码专家模式自动路由。",
    version="1.0.0",
)
class DualPersonaPlugin(Star):
    """双重人格插件主类。

    Attributes:
        plugin_config: 经过 Pydantic 校验的强类型配置。
        subconscious: 潜意识 LLM 客户端（可能为 None，表示未配置）。
        _main_provider: AstrBot 主 provider 实例引用（用于回退潜意识调用）。
    """

    def __init__(self, config: AstrBotConfig) -> None:
        super().__init__(config)

        # ---- 1. 加载 & 校验配置 ----
        raw: dict[str, Any] = dict(config) if config else {}
        self.plugin_config: PluginConfig = PluginConfig.from_raw(raw)
        logger.info(
            f"双重人格插件已加载 | active_persona={self.plugin_config.active_persona_name!r} "
            f"| personas_count={len(self.plugin_config.personas)} "
            f"| sub_api_ready={self.plugin_config.is_subconscious_available()}"
        )

        # ---- 2. 初始化潜意识客户端 ----
        self.subconscious: Optional[SubconsciousClient] = None
        if self.plugin_config.is_subconscious_available():
            self.subconscious = SubconsciousClient(self.plugin_config.subconscious_api_config)
        else:
            # 独立 API 未配：将使用主 provider 回退（在 on_llm_request 中动态注入）
            self.subconscious = SubconsciousClient(SubconsciousAPIConfig())

        # ---- 3. 主 provider 引用（延迟绑定） ----
        self._main_provider: Optional[Provider] = None

    # ==================================================================
    # LLM 请求拦截 —— 三步流水线
    # ==================================================================

    @filter.on_llm_request()
    async def on_llm_request(
        self,
        req: ProviderRequest,
        context: Context,
    ) -> ProviderRequest:
        """AstrBot 的 LLM 请求拦截钩子。

        在每次用户消息被提交给主 LLM 前，执行以下流程：
            A. 意图嗅探（代码 / 非代码）
            B. 潜意识提取（非代码路径）
            C. 主意识融合（重写 System Prompt + temperature）
        """
        user_text: str = (req.prompt or "").strip()
        if not user_text:
            return req  # 空消息，不做处理

        # ------- A. 意图嗅探 -------
        code_pattern: Optional[re.Pattern[str]] = self.plugin_config.get_code_trigger_pattern()
        is_code, cleaned_text = is_code_intent(user_text, code_pattern)

        if is_code:
            await self._handle_code_intent(req, cleaned_text)
        else:
            await self._handle_persona_intent(req, context, cleaned_text)

        return req

    # ==================================================================
    # A. 代码意图分支
    # ==================================================================

    async def _handle_code_intent(
        self,
        req: ProviderRequest,
        cleaned_text: str,
    ) -> None:
        """处理代码意图：注入 code_expert_prompt，清空历史，覆盖 temperature。

        剥离 /c 前缀后的纯文本写回 req.prompt。
        """
        code_prompt: str = self.plugin_config.code_expert_prompt.strip()

        if not code_prompt:
            logger.debug("代码意图已识别，但 code_expert_prompt 为空，跳过注入")
            return

        logger.info("检测到代码意图，切换到代码专家模式")

        # 1. 清空原 System Prompt，注入代码专家 Prompt
        req.system_prompt = code_prompt

        # 2. 将剥离 /c 后的纯文本写回
        if cleaned_text != req.prompt:
            req.prompt = cleaned_text

        # 3. 覆写 temperature
        self._set_temperature(req, self.plugin_config.temperature_settings.code_mode_temp)

    # ==================================================================
    # B + C. 人格意图分支（潜意识 → 主意识融合）
    # ==================================================================

    async def _handle_persona_intent(
        self,
        req: ProviderRequest,
        context: Context,
        user_text: str,
    ) -> None:
        """处理非代码意图：潜意识提取 → 主意识融合。

        若 active_persona 未配置或不存在，不做任何修改直接放行。
        """
        persona: Optional[PersonaItem] = self.plugin_config.get_active_persona()
        if persona is None:
            logger.debug(f"未找到激活人格 '{self.plugin_config.active_persona_name}'，放行原始请求")
            return

        # ------- B. 潜意识提取 -------
        emotion: str = await self._fetch_emotion(user_text, persona.subconscious_prompt, context)

        # ------- C. 主意识融合 -------
        system_prompt: str = build_persona_system_prompt(
            consciousness_prompt=persona.consciousness_prompt,
            emotion=emotion,
            persona_name=persona.name,
        )

        if system_prompt:
            req.system_prompt = system_prompt
        else:
            # 主意识 Prompt 为空时至少追加情绪标注
            req.system_prompt = make_emotion_line(emotion)

        # 覆写 temperature
        self._set_temperature(
            req, self.plugin_config.temperature_settings.persona_mode_temp
        )

        logger.info(f"人格模式已应用: persona={persona.name!r}, emotion={emotion!r}")

    # ==================================================================
    # 潜意识调用辅助
    # ==================================================================

    async def _fetch_emotion(
        self,
        user_text: str,
        sub_prompt: str,
        context: Context,
    ) -> str:
        """调用潜意识客户端提取情绪，自动处理回退逻辑。

        Args:
            user_text: 用户消息。
            sub_prompt: 潜意识 System Prompt。
            context: AstrBot 上下文（用于获取主 provider 引用）。

        Returns:
            格式化情绪短语，如 "[极度好奇]"。
        """
        if self.subconscious is None:
            return FALLBACK_EMOTION

        # 尝试获取主 provider 的 AsyncOpenAI 作为回退
        fallback_client = None
        fallback_model = ""

        if not self.plugin_config.is_subconscious_available():
            try:
                provider = self._get_main_provider(context)
                if provider is not None:
                    fallback_client = provider.client  # type: ignore[assignment]
                    fallback_model = getattr(provider, "model_name", "")
                    logger.debug(
                        f"使用主 provider 回退: model={fallback_model}"
                    )
            except Exception as exc:
                logger.warning(f"无法获取主 provider 回退: {exc}")

        return await self.subconscious.fetch_emotion(
            user_text=user_text,
            sub_prompt=sub_prompt,
            fallback_client=fallback_client,
            fallback_model=fallback_model,
        )

    def _get_main_provider(self, context: Context) -> Optional[Any]:
        """从 context 中提取 AstrBot 主 provider 实例。

        封装了版本兼容处理：尝试多种可能的 API 路径。
        """
        # 路径 1：context.get_using_provider()
        if hasattr(context, "get_using_provider"):
            return context.get_using_provider()

        # 路径 2：context.provider
        if hasattr(context, "provider"):
            return context.provider

        # 路径 3：缓存引用
        if self._main_provider is not None:
            return self._main_provider

        logger.debug("无法获取主 provider 引用，潜意识回退不可用")
        return None

    # ==================================================================
    # temperature 覆写工具
    # ==================================================================

    @staticmethod
    def _set_temperature(req: ProviderRequest, value: float) -> None:
        """安全地覆写 ProviderRequest 的 temperature。

        兼容不同 AstrBot 版本中 temperature 字段的存放位置。

        Args:
            req: ProviderRequest 实例。
            value: 目标 temperature 值。
        """
        # 优先：直接属性
        if hasattr(req, "temperature"):
            req.temperature = value  # type: ignore[attr-defined]
            return

        # 回退：model_kwargs 字典
        if hasattr(req, "model_kwargs") and isinstance(req.model_kwargs, dict):  # type: ignore[attr-defined]
            req.model_kwargs["temperature"] = value  # type: ignore[attr-defined]
            return

        logger.debug(f"无法覆写 temperature={value}：未找到兼容字段")

    # ==================================================================
    # 指令处理：/dp
    # ==================================================================

    @filter.command("dp")
    async def cmd_dp(self, event: MessageEvent) -> None:
        """处理 /dp 系列指令。

        Usage:
            /dp list       — 列出所有人格
            /dp use <name> — 切换激活人格
            /dp status     — 查看当前状态
        """
        raw_text: str = getattr(event, "message_text", "") or ""
        parts: list[str] = raw_text.strip().split(maxsplit=2)

        sub_cmd: str = parts[1].lower() if len(parts) > 1 else ""
        arg: str = parts[2] if len(parts) > 2 else ""

        if sub_cmd == "list":
            await self._cmd_list(event)
        elif sub_cmd == "use":
            await self._cmd_use(event, arg)
        elif sub_cmd == "status":
            await self._cmd_status(event)
        else:
            await event.reply(
                "🎭 **双重人格 指令帮助**\n\n"
                "• `/dp list` — 列出所有人格\n"
                "• `/dp use <名称>` — 切换激活人格\n"
                "• `/dp status` — 查看当前状态"
            )

    async def _cmd_list(self, event: MessageEvent) -> None:
        """列出所有人格及其激活状态。"""
        if not self.plugin_config.personas:
            await event.reply("📋 当前未配置任何人格。请在 WebUI 或配置文件中添加。")
            return

        lines: list[str] = ["📋 **人格列表**\n"]
        for p in self.plugin_config.personas:
            active_mark = (
                " ✅ 当前激活"
                if p.name == self.plugin_config.active_persona_name
                else ""
            )
            lines.append(
                f"• **{p.name}**{active_mark}\n"
                f"  潜意识设定: {p.subconscious_prompt[:40]}{'...' if len(p.subconscious_prompt) > 40 else '(空)'}\n"
                f"  主意识设定: {p.consciousness_prompt[:40]}{'...' if len(p.consciousness_prompt) > 40 else '(空)'}"
            )
        await event.reply("\n".join(lines))

    async def _cmd_use(self, event: MessageEvent, name: str) -> None:
        """切换激活人格。"""
        if not name:
            await event.reply("⚠️ 请指定人格名称。用法: `/dp use <名称>`")
            return

        # 查找匹配的人格
        for p in self.plugin_config.personas:
            if p.name == name:
                self.plugin_config.active_persona_name = name
                await event.reply(f"✅ 已激活人格: **{name}**")
                logger.info(f"人格切换: → {name}")
                return

        await event.reply(
            f"❌ 未找到人格 `{name}`。\n"
            f"请使用 `/dp list` 查看可用人格。"
        )

    async def _cmd_status(self, event: MessageEvent) -> None:
        """查看当前插件状态。"""
        active: Optional[PersonaItem] = self.plugin_config.get_active_persona()
        sub_ready: bool = self.plugin_config.is_subconscious_available()
        temp: TemperatureSettings = self.plugin_config.temperature_settings

        await event.reply(
            "🎭 **双重人格 状态**\n\n"
            f"• 激活人格: **{active.name if active else '(无)'}**\n"
            f"• 独立潜意识 API: {'✅ 已配置' if sub_ready else '⚠️ 将回退到主 provider'}\n"
            f"• 人格模式温度: `{temp.persona_mode_temp}`\n"
            f"• 代码模式温度: `{temp.code_mode_temp}`\n"
            f"• 代码触发正则: `{self.plugin_config.code_trigger_regex}`"
        )

    # ==================================================================
    # 生命周期
    # ==================================================================

    async def __aexit__(self, *args: Any) -> None:
        """插件卸载时清理资源。"""
        if self.subconscious is not None:
            await self.subconscious.shutdown()
        logger.info("双重人格插件已卸载")
