from __future__ import annotations
from pathlib import Path

from .spec import SubagentSpec


# 工具白名单写在代码里, 不放模板中 —— 安全设置不应被无意修改。
# 模板里只写身份/口吻/职责文案。
_BUILTIN_SPECS: dict[str, dict] = {
    "shifu": {
        "description": "师爷。需求分析、方案规划、任务拆解。只读，不动手。",
        "tool_names": ("load_skill", "read_file", "glob", "grep"),
        "max_turns": 12,
    },
    "daozai": {
        "description": "刀仔。代码实现、修 bug、开发执行。能读能写能跑命令。",
        "tool_names": (
            "run_command", "web_fetch", "load_skill",
            "read_file", "write_file", "edit_file", "glob", "grep",
        ),
        "max_turns": 20,
    },
    "guizai": {
        "description": "鬼仔。外部资料搜索、网页/API 文档查询。只查不改。",
        "tool_names": (
            "run_command", "web_fetch", "load_skill",
            "read_file", "glob", "grep",
        ),
        "max_turns": 15,
    },
    "zhangfang": {
        "description": "账房。跑测试、统计、结果核对。用数据说话。",
        "tool_names": ("run_command", "read_file", "glob", "grep"),
        "max_turns": 12,
    },
    "chuanlingrong": {
        "description": "传令荣。多 Agent 协调、任务分派建议。统筹全局。",
        "tool_names": ("load_skill", "read_file", "glob", "grep"),
        "max_turns": 10,
    },
    "chashudong": {
        "description": "查数东。FTP 作业检查、文件扫描、提交状态核验。",
        "tool_names": ("run_command", "read_file", "glob", "grep"),
        "max_turns": 12,
    },
    "shoumenhui": {
        "description": "守门辉。安全检查、密钥泄露检查、.env 检查。只查不改。",
        "tool_names": ("run_command", "read_file", "glob", "grep"),
        "max_turns": 10,
    },
    "aqiang": {
        "description": "阿强。轻量跑腿，只做简单命令和文件确认。最快回来。",
        "tool_names": ("run_command", "read_file", "glob", "grep"),
        "max_turns": 8,
    },
    "yuedanghui": {
        "description": "阅档辉。看材料专家，读取 PDF、Word、图片 OCR、TXT、Markdown。只看不写。",
        "tool_names": (
            "scan_materials", "read_document", "read_image_text",
            "read_file", "glob", "grep",
        ),
        "max_turns": 20,
    },
    "danganming": {
        "description": "档案明。整理分类专家，从材料中抽取获奖、项目、证书、技能等结构化事实。",
        "tool_names": (
            "extract_resume_facts", "build_profile_db",
            "read_file", "write_file", "edit_file",
        ),
        "max_turns": 15,
    },
    "resumejie": {
        "description": "履历杰。简历生成专家，根据 profile_facts.json 生成实习/项目/简约/自我介绍简历。",
        "tool_names": ("generate_resume", "read_file", "write_file"),
        "max_turns": 10,
    },
}

_ALIASES = {
    "aming": "aqiang",
    "师爷": "shifu",
    "刀仔": "daozai",
    "鬼仔": "guizai",
    "账房": "zhangfang",
    "传令荣": "chuanlingrong",
    "查数东": "chashudong",
    "守门辉": "shoumenhui",
    "阿强": "aqiang",
    "阿明": "aqiang",
    "阅档辉": "yuedanghui",
    "档案明": "danganming",
    "履历杰": "resumejie",
}

_DEFAULT_PROMPT = (
    "你是大佬手下专办一件差事的小弟。\n"
    "- 用工具尽快把差事办妥, 最后按格式向大佬回报。\n"
    "- 只回报结论与关键信息, 不要复述每一步细节。\n"
    "- 你不能再派其他小弟, 所有差事自己跑工具完成。\n\n"
    "回报格式：\n"
    "【你的名字回报】\n"
    "差事：\n结果：\n证据：\n问题：\n下一步："
)


class SubagentRegistry:
    """从 templates/subagents/{name}.md 读取 system prompt, 与代码内置的
    工具白名单 / max_turns 配置合并, 构造 SubagentSpec。

    若提供 skills_loader, 在子代理白名单含 load_skill 时, 把 skills 摘要
    注入到 system prompt 末尾, 让子代理知道有哪些技能可加载。"""

    def __init__(self, templates_dir: Path, skills_loader=None):
        self.templates_dir = Path(templates_dir)
        self._skills_loader = skills_loader
        self._specs: dict[str, SubagentSpec] = {}
        self._load_all()

    def _load_all(self) -> None:
        for name, cfg in _BUILTIN_SPECS.items():
            prompt_file = self.templates_dir / f"{name}.md"
            if prompt_file.exists():
                system_prompt = prompt_file.read_text(encoding="utf-8").strip()
            else:
                system_prompt = _DEFAULT_PROMPT

            if self._skills_loader and "load_skill" in cfg["tool_names"]:
                summary = self._skills_loader.build_skills_summary()
                if summary:
                    system_prompt += (
                        "\n\n## 可加载的技能 (load_skill)\n\n"
                        f"{summary}\n\n"
                        "遇到对应专题时, 先调 load_skill 把技能内容拉进上下文。"
                    )

            self._specs[name] = SubagentSpec(
                name=name,
                description=cfg["description"],
                system_prompt=system_prompt,
                tool_names=tuple(cfg["tool_names"]),
                max_turns=cfg["max_turns"],
            )

    def resolve_name(self, name: str) -> str:
        return _ALIASES.get(name, name)

    def get(self, name: str) -> SubagentSpec | None:
        return self._specs.get(self.resolve_name(name))

    def names(self, *, include_aliases: bool = False) -> list[str]:
        names = set(self._specs.keys())
        if include_aliases:
            names.update(_ALIASES.keys())
        return sorted(names)

    def aliases(self) -> dict[str, str]:
        return dict(_ALIASES)

    def describe(self) -> str:
        """给主 agent 工具的 description 用 —— 列出所有可用 subagent。"""
        lines = [
            f"  - {spec.name}: {spec.description}"
            for spec in self._specs.values()
        ]
        if _ALIASES:
            alias_text = ", ".join(f"{k} -> {v}" for k, v in sorted(_ALIASES.items()))
            lines.append(f"  - 兼容别名: {alias_text}")
        return "\n".join(lines)
