# Claude Agent Examples — 自研 AI Agent 框架

一个基于 LLM 的全功能 Agent 框架，支持工具调用、三层记忆、子代理派遣和团队协作。通过"大内总管"角色扮演展示了 Agent 的完整能力栈。

## 架构

```
┌─────────────────────────────────────────────────────┐
│                    AgentLoop                         │
│  REPL 主循环：读输入 → 调 runner → 打印回复           │
├─────────────────────────────────────────────────────┤
│                                                     │
│  ┌───────────┐   ┌──────────┐   ┌──────────────┐   │
│  │ Context   │   │ Runner   │   │ Compactor    │   │
│  │ Builder   │   │          │   │              │   │
│  │           │   │ LLM 调用  │   │ 历史压缩     │   │
│  │ 系统提示词 │   │ 工具分发  │   │ 记忆更新     │   │
│  │ 技能注入   │   │ 并发执行  │   │ 每日摘要     │   │
│  └───────────┘   └────┬─────┘   └──────────────┘   │
│                       │                             │
│         ┌─────────────┼─────────────┐               │
│         ▼             ▼             ▼               │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐          │
│  │  Tools   │  │  Memory  │  │  Skills  │          │
│  │          │  │          │  │          │          │
│  │ shell    │  │ raw 日志  │  │ 按需加载  │          │
│  │ 文件读写  │  │ 每日摘要  │  │ YAML+MD  │          │
│  │ 搜索     │  │ 长期记忆  │  │          │          │
│  │ 任务规划  │  │ 用户偏好  │  │          │          │
│  │ 子代理   │  │          │  │          │          │
│  │ 团队协作  │  │          │  │          │          │
│  └──────────┘  └──────────┘  └──────────┘          │
│                                                     │
├─────────────────────────────────────────────────────┤
│              LLM Adapter (OpenAI 兼容)               │
│  Anthropic 风格接口 → OpenAI Chat Completions API    │
└─────────────────────────────────────────────────────┘
```

## 核心特性

### 1. 三层记忆系统

| 层级 | 存储 | 说明 |
|------|------|------|
| 原始层 | `history.jsonl` | 追加写完整对话日志 |
| 中期层 | `{YYYY-MM-DD}.md` | 按日历日的情景摘要，压缩时自动生成 |
| 长期层 | `MEMORY.md` | 常驻 system prompt，压缩时由 LLM 更新 |

当 token 使用超过 context window 的 70% 时，自动触发压缩：最老的对话交给 LLM 总结，写入每日摘要和长期记忆，只保留最近 10 轮。

### 2. 工具系统

- **自动参数校验**：JSON Schema 定义 → 自动类型转换（string→int、string→bool）→ 校验
- **并发执行**：read-only 工具（read_file、grep、glob）自动并行；write 工具串行
- **错误恢复**：工具异常不崩溃，返回错误提示让 LLM 自行调整策略

| 工具 | 说明 |
|------|------|
| `run_command` | 执行 shell 命令（带超时和 exit code 检查） |
| `read_file` / `write_file` / `edit_file` | 文件读写编辑，edit 支持缩进/引号差异容忍 |
| `glob` / `grep` | 文件搜索和内容搜索 |
| `web_fetch` | 抓取网页内容 |
| `update_todos` | 任务规划 todolist |
| `load_skill` | 按需加载技能包 |

### 3. 子代理派遣

5 种内置子代理，按职责划分工具白名单和最大轮数：

| 类型 | 职司 | 可用工具 | 最大轮数 |
|------|------|----------|----------|
| `xiaohuangmen` | 通传跑腿 | shell, read, glob, grep | 8 |
| `sili_suitang` | 文书阅读 | skill, read, glob, grep | 12 |
| `dongchang_tanshi` | 网络查访 | shell, web, skill, read, glob, grep | 15 |
| `shangbao_dianbu` | 核验盘点 | shell, read, glob, grep | 12 |
| `neiguan_yingzao` | 营造读写 | 全部工具 | 20 |

子代理有独立上下文，不能递归派遣（反递归机制），只回传最终总结。

### 4. Agent Team 团队协作

持久化队友系统，每个队友有独立线程、inbox 和状态管理：

- `spawn_teammate` — 召入/唤回队友
- `send_message` / `read_inbox` — 消息通信
- `broadcast` — 广播消息
- 文件级 JSONL inbox，进程重启后队友状态自动标记为 offline

### 5. LLM 适配层

`llm_adapter.py` 实现了 Adapter 模式：用 Anthropic 风格的接口封装 OpenAI 兼容 API。上层代码（Runner、Compactor）完全不感知底层 SDK 差异，切换模型只需改环境变量。

## 快速开始

```bash
# 1. 克隆项目
git clone https://github.com/TheSyart/claude-agent-examples.git
cd claude-agent-examples

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置环境变量
cp .env.example .env
# 编辑 .env，填入 API Key 和 Base URL

# 4. 运行
python agent.py
```

`.env` 配置示例：

```env
MIMO_API_KEY=your_api_key_here
base=https://your-api-endpoint/v1
MIMO_model_name=your-model-name
```

## 项目结构

```
├── agent.py                  # 入口
├── agent/                    # 核心框架
│   ├── loop.py               # 主循环，组装所有依赖
│   ├── runner.py             # LLM 调用 + 工具执行循环
│   ├── llm_adapter.py        # OpenAI 兼容适配层
│   ├── memory.py             # 三层记忆存储
│   ├── compactor.py          # 历史压缩 + 记忆更新
│   ├── context.py            # 系统提示词构建
│   ├── skills.py             # 技能包加载
│   ├── team.py               # 团队协作（消息总线 + 队友管理）
│   ├── telemetry.py          # Token 用量追踪
│   ├── tools/                # 工具实现
│   │   ├── base.py           # 抽象基类 + 参数校验
│   │   ├── schema.py         # JSON Schema DSL
│   │   ├── registry.py       # 工具注册/调度
│   │   ├── shell.py          # shell 命令执行
│   │   ├── filesystem.py     # 文件读写编辑
│   │   ├── search.py         # glob/grep 搜索
│   │   ├── web.py            # 网页抓取
│   │   ├── todo.py           # 任务规划
│   │   ├── dispatch.py       # 子代理派遣
│   │   └── team.py           # 团队工具
│   └── subagents/            # 子代理系统
│       ├── spec.py           # 子代理规格定义
│       └── registry.py       # 子代理注册表
├── templates/                # Jinja2 模板
│   ├── SOUL.md               # 角色定义
│   ├── USER.md               # 用户偏好
│   └── agent/                # 系统提示词模板
├── skills/                   # 技能包（YAML + Markdown）
├── tests/                    # 单元测试（111 个）
└── requirements.txt
```

## 技术栈

- **Python 3.10+**（使用 `from __future__ import annotations`）
- **OpenAI Python SDK** — LLM 调用
- **Jinja2** — 系统提示词模板渲染
- **PyYAML** — 技能包 frontmatter 解析
- **python-dotenv** — 环境变量管理
- **pytest** — 单元测试

## 测试

```bash
python -m pytest tests/ -v
```

111 个测试，覆盖核心模块：格式转换、参数校验、文件工具、记忆读写、压缩流程、Agent Runner。全部离线运行，不需要真实 API。

## 设计亮点

- **Adapter 模式**：LLM SDK 无感切换，上层代码零改动
- **并发安全**：工具级 `concurrency_safe` 属性，read-only 自动并行
- **反递归**：子代理工具白名单排除 `dispatch_subagent`，杜绝无限递归
- **延迟加载**：模板文件首次使用时才读取，import 不会因文件缺失崩溃
- **原子操作**：消息 inbox 用文件锁保护读写，compaction 失败不丢失历史

## 工程规范

- **结构化日志**：全局使用 `logging` 模块替代 `print()`，支持级别控制和输出重定向
- **类型标注**：核心依赖（`CompatClient`、`MemoryStore`、`Compactor`、`TokenTracker`）全部标注，用 `TYPE_CHECKING` 避免循环导入
- **运行时容错**：LLM 调用、工具执行、compaction 全链路 try/except，单点失败不崩溃 REPL
- **依赖精简**：核心 5 个依赖（`openai`、`jinja2`、`pyyaml`、`python-dotenv`、`httpx`），可选 `PyMuPDF`（PDF）、`python-docx`（Word）、`rapidocr-onnxruntime`（OCR）
- **初始化拆分**：`AgentLoop.__init__` 拆分为 `_setup_tools()`、`_setup_team()`、`_setup_subagents()`、`_run_startup_compaction()` 四个职责单一的方法

## 子代理班底

用户是"大佬"，子代理按分工命名和派活：

| 小弟 | 专长 | 权限 |
|------|------|------|
| 师爷 | 需求分析、方案规划 | 只读 |
| 刀仔 | 代码实现、修 bug | 读写+执行 |
| 鬼仔 | 外部资料搜索、API 文档 | 只读+网页 |
| 账房 | 测试、统计、核对 | 只读+执行 |
| 传令荣 | 多 Agent 协调 | 只读 |
| 查数东 | FTP 作业检查 | 只读+执行 |
| 守门辉 | 安全检查、密钥泄露排查 | 只读+执行 |
| 阿强/阿明 | 轻量跑腿 | 只读+执行 |
| 阅档辉 | 材料读取（PDF/Word/图片 OCR） | 只读 |
| 档案明 | 简历事实抽取与整理 | 读写 |
| 履历杰 | 简历生成（4 种风格） | 读写 |

## Material-to-Resume Multi-Agent Workflow

用户提供本地材料路径后，系统通过多 Agent 协作读取 PDF、Word、图片，抽取简历事实，核验证据，并生成简历草稿。

流程：传令荣（调度）→ 阅档辉（读材料）→ 档案明（抽事实）→ 账房（核验证据）→ 履历杰（写简历）

- 支持 PDF / Word / TXT / Markdown / 图片 OCR
- 每条简历事实带 `source_file` 和 `evidence`，不凭空编造
- 默认本地轻量 OCR（RapidOCR），不需要外部 API key
- 生成 `profile_facts.json` 结构化档案 + 多风格简历

## Structured Agent Result Protocol

所有子代理返回统一结构化结果，避免 LLM 编造：

- `user_visible_markdown`：程序生成的纯文本回报，runner 直接输出，不经过 LLM 改写
- `facts` / `actions` / `artifacts`：结构化数据，供后续 Agent 和程序使用
- `debug JSON`：原始扫描/读取数据，保存到 `data/debug/`，不展示给用户

工具返回 JSON 含 `user_visible_markdown` 时，runner 自动检测并直接输出，跳过 LLM。所有子代理共用同一套协议。
