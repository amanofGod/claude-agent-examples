"""Tests for boss persona — default subagent system."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from agent.context import ContextBuilder
from agent.skills import SkillsLoader
from agent.subagents.registry import SubagentRegistry


@pytest.fixture
def templates_dir():
    return Path(__file__).parent.parent / "templates"


@pytest.fixture
def skills_loader(templates_dir):
    return SkillsLoader(templates_dir / "skills")


_IMPERIAL_TERMS = ["皇上", "小太监", "大内总管", "李公公", "圣上", "奉天承运皇帝诏曰"]
_BOSS_TERMS = ["大佬", "小弟"]


class TestBossPersona:
    """Default persona should be boss style, no imperial terms."""

    def test_prompt_no_imperial_terms(self, templates_dir, skills_loader):
        ctx = ContextBuilder(templates_dir, skills_loader)
        prompt = ctx.build_system_prompt()
        for term in _IMPERIAL_TERMS:
            assert term not in prompt, f"Prompt should not contain '{term}'"

    def test_prompt_has_boss_terms(self, templates_dir, skills_loader):
        ctx = ContextBuilder(templates_dir, skills_loader)
        prompt = ctx.build_system_prompt()
        for term in _BOSS_TERMS:
            assert term in prompt, f"Prompt should contain '{term}'"

    def test_prompt_has_subagent_names(self, templates_dir, skills_loader):
        ctx = ContextBuilder(templates_dir, skills_loader)
        prompt = ctx.build_system_prompt()
        assert "师爷" in prompt
        assert "刀仔" in prompt
        assert "鬼仔" in prompt
        assert "账房" in prompt
        assert "查数东" in prompt
        assert "守门辉" in prompt

    def test_subagents_are_boss_style(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        assert reg.get("shifu") is not None
        assert reg.get("daozai") is not None
        assert reg.get("guizai") is not None
        assert reg.get("zhangfang") is not None
        assert reg.get("chuanlingrong") is not None
        assert reg.get("chashudong") is not None
        assert reg.get("shoumenhui") is not None
        assert reg.get("aqiang") is not None

    def test_no_imperial_subagents(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        for name in ["xiaohuangmen", "sili_suitang", "dongchang_tanshi",
                     "shangbao_dianbu", "neiguan_yingzao"]:
            assert reg.get(name) is None, f"Imperial subagent '{name}' should not exist"

    def test_alias_resolution(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        assert reg.get("师爷").name == "shifu"
        assert reg.get("刀仔").name == "daozai"
        assert reg.get("阿明").name == "aqiang"

    def test_subagent_count(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        assert len(reg.names()) == 11

    def test_subagent_prompt_has_boss_terms(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        shifu = reg.get("shifu")
        assert "师爷" in shifu.system_prompt
        assert "大佬" in shifu.system_prompt

    def test_daozai_has_write_tools(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        daozai = reg.get("daozai")
        assert "write_file" in daozai.tool_names
        assert "edit_file" in daozai.tool_names

    def test_aqiang_limited_tools(self, templates_dir, skills_loader):
        reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
        aqiang = reg.get("aqiang")
        assert "write_file" not in aqiang.tool_names
        assert "edit_file" not in aqiang.tool_names
        assert "web_fetch" not in aqiang.tool_names
