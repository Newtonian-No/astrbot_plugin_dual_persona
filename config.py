"""
config.py — Pydantic v2 配置模型与 AstrBotConfig 适配层

本模块定义插件所有配置项的强类型模型，并提供从 AstrBot 原生配置
（dict / AstrBotConfig）到结构化对象的转换方法。

设计原则：
    1. 所有人格 Prompt 默认为空字符串，强制用户自行填写。
    2. 列表类型字段（personas）使用 `default_factory=list` 避免可变默认值陷阱。
    3. `from_raw()` 类方法负责容错反序列化，缺失字段回退到安全默认值。
    4. 提供便捷方法 `get_active_persona()` 和 `is_subconscious_available()`。
"""

from __future__ import annotations

import re
from typing import Any, Optional, Self

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


class PersonaItem(BaseModel):
    """单个人格的定义。

    Attributes:
        name: 人格标识符，如 "小助手"、"毒舌兄"。与 active_persona_name 匹配。
        subconscious_prompt: 发送给潜意识 LLM 的系统提示词。
        consciousness_prompt: 融合情绪短语后注入主 LLM 的系统提示词。
                              支持占位符 {name} 和 {emotion}。
    """

    name: str = Field(
        default="",
        description="人格标识符，用于 active_persona_name 匹配",
    )
    subconscious_prompt: str = Field(
        default="",
        description="潜意识 System Prompt（发给潜意识 LLM 以提取情绪）",
    )
    consciousness_prompt: str = Field(
        default="",
        description="主意识 System Prompt（注入主 LLM）。支持 {name} 和 {emotion} 占位符",
    )

    def is_valid(self) -> bool:
        """该人格是否已填写足够信息可用。"""
        return bool(self.name.strip() and self.consciousness_prompt.strip())


class SubconsciousAPIConfig(BaseModel):
    """潜意识独立 API 的连接参数。

    若三项全部为空/默认值，插件将跳过独立潜意识调用，
    改用 AstrBot 主 provider 进行潜意识提取。

    Attributes:
        base_url: API 端点，例如 "https://api.openai.com/v1"
        api_key: API 密钥
        model_name: 模型名称，例如 "gpt-3.5-turbo"
    """

    base_url: str = Field(default="", description="API Base URL")
    api_key: str = Field(default="", description="API Key")
    model_name: str = Field(default="", description="模型名称")

    def is_fully_configured(self) -> bool:
        """检查三项是否都已填写。"""
        return bool(self.base_url.strip() and self.api_key.strip() and self.model_name.strip())


class TemperatureSettings(BaseModel):
    """温度参数设置，控制 LLM 输出的随机性。

    Attributes:
        persona_mode_temp: 非代码意图下的 temperature（默认 0.8）。
        code_mode_temp: 代码意图下的 temperature（默认 0.2）。
    """

    persona_mode_temp: float = Field(default=0.8, ge=0.0, le=2.0)
    code_mode_temp: float = Field(default=0.2, ge=0.0, le=2.0)


class PluginConfig(BaseModel):
    """插件顶层配置模型，聚合所有子配置。

    对应 _conf_schema_.json 中定义的全部字段。
    """

    active_persona_name: str = Field(
        default="",
        description="当前激活的人格名称，需匹配 personas 列表中某个 name",
    )
    personas: list[PersonaItem] = Field(
        default_factory=list,
        description="用户自定义的多人格列表",
    )
    code_expert_prompt: str = Field(
        default="",
        description="代码意图触发时注入的 System Prompt",
    )
    code_trigger_regex: str = Field(
        default=r"class |def |报错|Error|Traceback|调试|debug|帮我写|帮我改|代码",
        description="用于嗅探代码意图的正则表达式",
    )
    subconscious_api_config: SubconsciousAPIConfig = Field(
        default_factory=SubconsciousAPIConfig,
        description="潜意识独立 API 的连接配置",
    )
    temperature_settings: TemperatureSettings = Field(
        default_factory=TemperatureSettings,
        description="温度参数设置",
    )

    # ------------------------------------------------------------------
    # 适配层：从 AstrBot 原生 dict 反序列化
    # ------------------------------------------------------------------

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "PluginConfig":
        """从 AstrBotConfig（本质是 dict）安全地构造 PluginConfig。

        对于缺失/类型错误的字段，回退到模型默认值，并通过 logger 告警。
        这确保了 WebUI 表单与运行时校验之间的兼容性。

        Args:
            raw: AstrBotConfig 转换后的原始字典（键名与 _conf_schema_.json 一致）。

        Returns:
            校验后的 PluginConfig 实例。
        """
        import logging

        logger = logging.getLogger("astrbot_dual_persona.config")

        # ---- 1. 顶层简单字段 ----
        safe: dict[str, Any] = {}
        safe["active_persona_name"] = str(raw.get("active_persona_name", ""))
        safe["code_expert_prompt"] = str(raw.get("code_expert_prompt", ""))
        safe["code_trigger_regex"] = str(
            raw.get("code_trigger_regex", cls.model_fields["code_trigger_regex"].default)
        )

        # ---- 2. personas 列表 ----
        raw_personas: Any = raw.get("personas", [])
        if not isinstance(raw_personas, list):
            logger.warning("personas 配置不是列表类型，回退为空列表")
            raw_personas = []
        parsed_personas: list[PersonaItem] = []
        for idx, item in enumerate(raw_personas):
            if not isinstance(item, dict):
                logger.warning(f"personas[{idx}] 不是对象，跳过")
                continue
            try:
                parsed_personas.append(PersonaItem(**item))
            except Exception as exc:
                logger.warning(f"personas[{idx}] 校验失败: {exc}，使用部分字段")
                # 尝试只提取有效字段
                parsed_personas.append(
                    PersonaItem(
                        name=str(item.get("name", "")),
                        subconscious_prompt=str(item.get("subconscious_prompt", "")),
                        consciousness_prompt=str(item.get("consciousness_prompt", "")),
                    )
                )
        safe["personas"] = parsed_personas

        # ---- 3. subconscious_api_config ----
        raw_api: Any = raw.get("subconscious_api_config")
        if isinstance(raw_api, dict):
            safe["subconscious_api_config"] = SubconsciousAPIConfig(
                base_url=str(raw_api.get("base_url", "")),
                api_key=str(raw_api.get("api_key", "")),
                model_name=str(raw_api.get("model_name", "")),
            )
        else:
            safe["subconscious_api_config"] = SubconsciousAPIConfig()

        # ---- 4. temperature_settings ----
        raw_temp: Any = raw.get("temperature_settings")
        if isinstance(raw_temp, dict):
            safe["temperature_settings"] = TemperatureSettings(
                persona_mode_temp=float(raw_temp.get("persona_mode_temp", 0.8)),
                code_mode_temp=float(raw_temp.get("code_mode_temp", 0.2)),
            )
        else:
            safe["temperature_settings"] = TemperatureSettings()

        # ---- 最终校验 ----
        try:
            return cls(**safe)
        except Exception as exc:
            logger.error(f"PluginConfig 构造失败，使用全默认配置: {exc}")
            return cls()

    # ------------------------------------------------------------------
    # 便捷方法
    # ------------------------------------------------------------------

    def get_active_persona(self) -> Optional[PersonaItem]:
        """根据 active_persona_name 查找当前激活的人格。

        Returns:
            匹配的 PersonaItem，若未找到或名称为空则返回 None。
        """
        if not self.active_persona_name.strip():
            return None
        for p in self.personas:
            if p.name == self.active_persona_name:
                return p
        return None

    def is_subconscious_available(self) -> bool:
        """检查独立潜意识 API 是否已完整配置。

        Returns:
            True 表示可以使用独立端点；False 表示应回退到主 provider。
        """
        return self.subconscious_api_config.is_fully_configured()

    def get_code_trigger_pattern(self) -> Optional[re.Pattern[str]]:
        """获取编译后的代码意图正则对象。

        Returns:
            编译后的 Pattern，若正则为空则返回 None。
        """
        raw = self.code_trigger_regex.strip()
        if not raw:
            return None
        try:
            return re.compile(raw)
        except re.error:
            import logging
            logging.getLogger("astrbot_dual_persona.config").warning(
                f"code_trigger_regex 不是合法正则: {raw!r}"
            )
            return None
