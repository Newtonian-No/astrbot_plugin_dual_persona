"""
prompts_template.py — 意图识别器与 System Prompt 组装器

本模块负责两件事：
    1. 意图嗅探 (Router)：判断用户消息是否属于代码意图，并剥离 /c 前缀。
    2. 提示词组装：根据人格配置和潜意识情绪短语构建最终 System Prompt。

所有逻辑为纯函数，不依赖外部 IO，便于测试与复用。
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

# ---------------------------------------------------------------------------
# 默认常量
# ---------------------------------------------------------------------------

# 默认代码触发正则（与 _conf_schema_.json 保持一致）
DEFAULT_CODE_TRIGGER_REGEX: str = (
    r"class |def |报错|Error|Traceback|调试|debug|帮我写|帮我改|代码"
)

# 代码意图显式前缀
CODE_PREFIX: str = "/c "

# 潜意识回退情绪短语
FALLBACK_EMOTION: str = "[平静]"


# ---------------------------------------------------------------------------
# 意图嗅探 (Router)
# ---------------------------------------------------------------------------


def is_code_intent(
    user_text: str,
    code_pattern: Optional[re.Pattern[str]] = None,
) -> Tuple[bool, str]:
    """检测用户消息是否为代码意图，同时返回清洗后的文本。

    触发条件（满足任一即视为代码意图）：
        1. 消息以 "/c " 开头 —— 剥离该前缀后返回纯文本。
        2. 消息匹配用户自定义的 code_pattern 正则。

    Args:
        user_text: 原始用户消息。
        code_pattern: 用户配置的代码触发正则（已编译），None 表示不启用正则匹配。

    Returns:
        (is_code, cleaned_text)
            - is_code: True 表示应走代码专家路径。
            - cleaned_text: 剥离了 /c 前缀的纯文本（若无前缀则为原文本）。
    """
    text = user_text.strip()

    # 显式 /c 前缀
    if text.startswith(CODE_PREFIX):
        return True, text[len(CODE_PREFIX):].strip()

    # 正则匹配
    if code_pattern is not None:
        if code_pattern.search(text):
            return True, text

    return False, text


# ---------------------------------------------------------------------------
# System Prompt 组装
# ---------------------------------------------------------------------------


def build_code_system_prompt(
    code_expert_prompt: str,
    user_text: str,
) -> str:
    """构建代码专家模式的 System Prompt。

    将用户的代码专家人格 Prompt 作为 System Prompt 直接注入，
    不做其他修饰或占位符替换。

    Args:
        code_expert_prompt: 用户在配置中填写的代码专家 Prompt。
        user_text: 用户原始消息（已剥离 /c 前缀），预留用于未来扩展。

    Returns:
        最终注入的 System Prompt 字符串。
    """
    # 简单直接：用户写什么就用什么
    return code_expert_prompt.strip()


def build_persona_system_prompt(
    consciousness_prompt: str,
    emotion: str,
    persona_name: str = "",
) -> str:
    """构建主意识模式的 System Prompt。

    将潜意识返回的情绪短语融合进用户配置的主意识 Prompt 模板。
    支持的占位符：
        - {name}: 被替换为 persona_name
        - {emotion}: 被替换为 emotion（情绪短语，如 "[极度好奇]"）

    若 consciousness_prompt 本身为空，则仅返回情绪标注行。

    Args:
        consciousness_prompt: 用户配置的主意识 Prompt 模板。
        emotion: 潜意识 API 返回的情绪短语，已包含方括号格式。
        persona_name: 当前激活人格的名称。

    Returns:
        最终注入主 LLM 的 System Prompt 字符串。
    """
    template = consciousness_prompt.strip()

    # 直接替换占位符
    result = template.replace("{name}", persona_name).replace("{emotion}", emotion)

    return result


def make_emotion_line(emotion: str) -> str:
    """生成情绪标注行。

    用于在需要时单独添加一行情绪提示。

    Args:
        emotion: 情绪短语，如 "[极度好奇]"。

    Returns:
        格式化后的情绪标注行。
    """
    return f"【当前内部状态】：{emotion}"
