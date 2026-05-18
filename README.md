# 🎭 AstrBot 双重人格插件 (Dual Persona)

> **双层意识流人格插件：潜意识提取情感 → 主意识表达。支持代码专家模式自动路由与多人格热切换。**

[![AstrBot](https://img.shields.io/badge/AstrBot-V3-blue)](https://github.com/Soulter/AstrBot)
[![Python](https://img.shields.io/badge/Python-3.10%2B-green)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-yellow)](LICENSE)

---

## 目录

- [核心概念](#核心概念)
- [架构流程](#架构流程)
- [安装](#安装)
- [配置](#配置)
- [人格配置示例](#人格配置示例)
- [指令](#指令)
- [常见问题](#常见问题)
- [开发](#开发)

---

## 核心概念

本插件在用户消息抵达 AstrBot 主 LLM **之前**，通过双层意识流重构系统提示词（System Prompt），让 LLM 表现出截然不同的"人格"风格：

```
用户消息 → [意图嗅探] → 代码路径? → 代码专家 Prompt
                      ↘ 非代码? → [潜意识提取情绪] → [融合主意识 Prompt] → 主 LLM
```

- **潜意识 (Subconscious)**：通过一次快速、低 token 的独立 LLM 调用，从用户消息中提取"情绪短语"（如 `[极度好奇]`、`[略感烦躁]`），不阻塞主流程。
- **主意识 (Main Consciousness)**：将情绪短语注入预设的人格 Prompt，决定最终回复的语气与风格。
- **代码专家路由**：自动识别编程相关问题（或手动 `/c` 前缀），直接注入低温度、事实导向的代码专家 Prompt。

---

## 架构流程

```mermaid
flowchart TD
    A[用户消息] --> B{意图嗅探}
    B -- "/c 前缀 或\n匹配 code_trigger_regex" --> C[代码专家分支]
    B -- 普通消息 --> D[人格分支]

    C --> C1[清空原 System Prompt]
    C1 --> C2[注入 code_expert_prompt]
    C2 --> C3[temperature ← code_mode_temp]
    C3 --> Z[放行给主 LLM]

    D --> D1[查找 active_persona]
    D1 --> D2[潜意识 API 调用]
    D2 -- 成功 --> D3[获取情绪短语 e.g. 极度好奇]
    D2 -- 超时/异常 --> D3b[回退为 平静]
    D3 --> D4[融合主意识 Prompt]
    D3b --> D4
    D4 --> D5[temperature ← persona_mode_temp]
    D5 --> Z
```

---

## 安装

### 方式一：AstrBot 插件市场（推荐）

在 AstrBot WebUI → 插件管理 → 搜索 `astrbot_plugin_dual_persona` → 一键安装。

### 方式二：手动安装

```bash
# 进入 AstrBot 插件目录
cd AstrBot/data/plugins/

# 克隆本仓库
git clone https://github.com/Newtonian-No/astrbot_plugin_dual_persona.git

# 重启 AstrBot
```

### 依赖

插件依赖已内置在 AstrBot 运行时中，无需额外安装。独立开发时：

```bash
pip install -r requirements.txt
```

---

## 配置

所有配置项均可通过 **AstrBot WebUI** 可视化修改，也支持直接编辑配置文件。

### 配置项一览

| 配置键 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `active_persona_name` | `string` | `""` | 当前激活的人格名称，需匹配 `personas` 中的 `name` |
| `personas` | `list[object]` | `[]` | 人格列表，每项含 `name`、`subconscious_prompt`、`consciousness_prompt` |
| `code_expert_prompt` | `string` | `""` | 代码意图触发时注入的 System Prompt |
| `code_trigger_regex` | `string` | 见下方 | 用于嗅探代码意图的正则表达式 |
| `subconscious_api_config` | `object` | `{}` | 独立潜意识 API 的 `base_url`、`api_key`、`model_name` |
| `temperature_settings` | `object` | `0.8 / 0.2` | `persona_mode_temp`（人格模式）和 `code_mode_temp`（代码模式） |

**默认 `code_trigger_regex`：**

```
class |def |报错|Error|Traceback|调试|debug|帮我写|帮我改|代码
```

### 潜意识 API 回退规则

| 独立 API 配置状态 | 行为 |
|-------------------|------|
| 三项均已填写 | 使用独立端点发起潜意识调用 |
| 任一为空 | 自动回退到 AstrBot 主 provider（共享主 LLM 账户） |
| 三项全部为空 | 跳过潜意识调用，情绪回退为 `[平静]` |

---

## 人格配置示例

> ⚠️ **所有人格 Prompt 默认为空**，请在 WebUI 中自行填写完整。以下为参考示例。

假设你配置了两个人格：

### 人格 1：温柔助手

- **name**: `温柔助手`
- **subconscious_prompt**:
  ```
  你是一个情感探测模块。请分析用户消息中隐含的情绪，用简短的中文短语描述，严格以 [xxx] 格式输出。例如：[开心]、[焦虑]、[好奇]。只输出方括号内容，不要有任何额外文字。
  ```
- **consciousness_prompt**:
  ```
  你是 {name}，一个温柔、耐心、善解人意的 AI 助手。{emotion}
  规则：
  1. 始终以温和的语气回复，即使面对批评也要保持同理心。
  2. 多用"呢""吧""哦"等语气词。
  3. 积极肯定用户的感受。
  ```

### 人格 2：毒舌兄

- **name**: `毒舌兄`
- **subconscious_prompt**: 同上
- **consciousness_prompt**:
  ```
  你是 {name}，一个嘴毒心软的 AI。{emotion}
  规则：
  1. 吐槽用户的问题，但最后给出有用的答案。
  2. 使用犀利、毒舌但不带人身攻击的语气。
  3. 每句话都要有"灵魂暴击"。
  ```

### WebUI 填写后效果

在 WebUI 表单中：
- `active_persona_name` → `温柔助手`
- `personas` → 添加两项，依次填写上述内容
- 保存后使用 `/dp use 毒舌兄` 即可热切换

---

## 指令

插件提供 `/dp` 指令组，用于运行时调试与切换：

| 指令 | 说明 |
|------|------|
| `/dp list` | 列出所有人格及其激活状态，附带 Prompt 预览 |
| `/dp use <名称>` | 切换到指定人格，例如 `/dp use 毒舌兄` |
| `/dp status` | 查看当前插件状态（激活人格、API 状态、温度参数） |

---

## 常见问题

### Q: 潜意识调用会增加多少延迟？

A: 独立 API 请求超时设为 **5 秒**，实际大多数端点响应在 1 秒内。即使超时，也会回退到 `[平静]` 不阻塞主流程。如果担心延迟，建议将独立 API 配置为快速模型（如 `gpt-3.5-turbo`），并将所有 API 部署在同一机房以减少网络开销。

### Q: 没有独立 API 怎么办？

A: 将 `subconscious_api_config` 全部留空，插件会自动使用 AstrBot 主 provider 做潜意识调用。此时只需在主 prompt 中额外消耗约 10-20 token（情绪短语提取）。

### Q: 如何触发代码专家模式？

A: 两种方式：
1. 消息以 `/c ` 开头，如 `/c 帮我写一个 Python 排序函数`——系统会剥离前缀后注入代码专家 Prompt。
2. 消息匹配 `code_trigger_regex`（默认匹配 `def `、`报错`、`帮我写` 等关键词）。

### Q: 所有 Prompt 都是空的，会发生什么？

A: 插件会优雅降级——没有任何副作用，请求按原始方式放行。这确保了"开箱即安全"。

---

## 项目结构

```
astrbot_plugin_dual_persona/
├── main.py                   # 插件入口 & 事件拦截 & 指令处理
├── config.py                 # Pydantic v2 配置模型 & 适配层
├── subconscious_api.py       # 潜意识独立异步 LLM 调用
├── prompts_template.py       # 意图嗅探 & System Prompt 组装
├── _conf_schema_.json        # AstrBot WebUI 可视化表单 Schema
├── metadata.yaml             # 插件元数据
├── requirements.txt          # Python 依赖声明
├── LICENSE                   # MIT 许可证
├── .gitignore                # Git 忽略规则
└── README.md                 # 本文件
```

## 开发

```bash
# 克隆仓库
git clone https://github.com/Newtonian-No/astrbot_plugin_dual_persona.git
cd astrbot_plugin_dual_persona

# 创建虚拟环境（可选）
python -m venv .venv && source .venv/bin/activate

# 安装依赖
pip install -r requirements.txt

# 静态检查
python -m py_compile config.py prompts_template.py subconscious_api.py main.py
```

欢迎提交 Issue 和 Pull Request！

---

## 许可证

[MIT License](LICENSE)
