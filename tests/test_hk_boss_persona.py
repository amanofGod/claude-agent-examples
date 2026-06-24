"""Tests for HK Boss Mode persona switching."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from agent.context import ContextBuilder, _resolve_persona_dir
from agent.skills import SkillsLoader
from agent.subagents.registry import SubagentRegistry, _get_active_specs


@pytest.fixture
def templates_dir():
    return Path(__file__).parent.parent / "templates"


@pytest.fixture
def skills_loader(templates_dir):
    return SkillsLoader(templates_dir / "skills")


# ── Default persona (no env var) ──────────────────────────────────


class TestDefaultPersona:
    def test_resolve_persona_dir_returns_none(self, templates_dir):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("AGENT_PERSONA", None)
            assert _resolve_persona_dir(templates_dir) is None

    def test_default_specs_are_imperial(self, templates_dir):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("AGENT_PERSONA", None)
            specs, aliases = _get_active_specs()
            assert "xiaohuangmen" in specs
            assert "sili_suitang" in specs
            assert "dongchang_tanshi" in specs
            assert "shangbao_dianbu" in specs
            assert "neiguan_yingzao" in specs

    def test_default_prompt_has_no_hk_boss(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("AGENT_PERSONA", None)
            ctx = ContextBuilder(templates_dir, skills_loader)
            prompt = ctx.build_system_prompt()
            assert "大佬" not in prompt
            assert "师爷" not in prompt
            assert "李公公" in prompt or "大内" in prompt

    def test_default_subagents_are_imperial(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("AGENT_PERSONA", None)
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            assert reg.get("xiaohuangmen") is not None
            assert reg.get("shifu") is None


# ── HK Boss persona ──────────────────────────────────────────────


_IMPERIAL_TERMS = ["皇上", "小太监", "大内总管", "李公公", "圣上", "奉天承运皇帝诏曰"]
_HK_BOSS_TERMS = ["大佬", "小弟", "班底"]


class TestHKBossPersona:
    def test_resolve_persona_dir_returns_hk_boss(self, templates_dir):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            result = _resolve_persona_dir(templates_dir)
            assert result is not None
            assert result.name == "hk_boss"

    def test_resolve_persona_dir_unknown_persona(self, templates_dir):
        with patch.dict(os.environ, {"AGENT_PERSONA": "nonexistent"}):
            assert _resolve_persona_dir(templates_dir) is None

    def test_hk_boss_specs(self, templates_dir):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            specs, aliases = _get_active_specs()
            assert "shifu" in specs
            assert "daozai" in specs
            assert "guizai" in specs
            assert "zhangfang" in specs
            assert "chuanlingrong" in specs
            assert "chashudong" in specs
            assert "shoumenhui" in specs
            assert "aqiang" in specs
            assert "xiaohuangmen" not in specs

    def test_hk_boss_aliases(self, templates_dir):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            specs, aliases = _get_active_specs()
            assert aliases.get("aming") == "aqiang"
            assert aliases.get("师爷") == "shifu"
            assert aliases.get("刀仔") == "daozai"
            assert aliases.get("查数东") == "chashudong"

    def test_hk_boss_prompt_no_imperial_terms(self, templates_dir, skills_loader):
        """HK Boss prompt must NOT contain any imperial court terminology."""
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            ctx = ContextBuilder(templates_dir, skills_loader)
            prompt = ctx.build_system_prompt()
            for term in _IMPERIAL_TERMS:
                assert term not in prompt, f"HK Boss prompt should not contain '{term}'"

    def test_hk_boss_prompt_has_hk_terms(self, templates_dir, skills_loader):
        """HK Boss prompt MUST contain HK boss terminology."""
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            ctx = ContextBuilder(templates_dir, skills_loader)
            prompt = ctx.build_system_prompt()
            for term in _HK_BOSS_TERMS:
                assert term in prompt, f"HK Boss prompt should contain '{term}'"

    def test_hk_boss_subagents(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            assert reg.get("shifu") is not None
            assert reg.get("daozai") is not None
            assert reg.get("guizai") is not None
            assert reg.get("zhangfang") is not None
            assert reg.get("chuanlingrong") is not None
            assert reg.get("chashudong") is not None
            assert reg.get("shoumenhui") is not None
            assert reg.get("aqiang") is not None
            assert reg.get("xiaohuangmen") is None

    def test_hk_boss_alias_resolution(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            assert reg.get("师爷") is not None
            assert reg.get("师爷").name == "shifu"
            assert reg.get("阿明") is not None
            assert reg.get("阿明").name == "aqiang"

    def test_hk_boss_prompt_contains_subagent_names(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            ctx = ContextBuilder(templates_dir, skills_loader)
            prompt = ctx.build_system_prompt()
            assert "师爷" in prompt
            assert "刀仔" in prompt
            assert "查数东" in prompt

    def test_hk_boss_subagent_prompt_content(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            shifu = reg.get("shifu")
            assert "师爷" in shifu.system_prompt
            assert "大佬" in shifu.system_prompt

    def test_hk_boss_daozai_has_write_tools(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            daozai = reg.get("daozai")
            assert "write_file" in daozai.tool_names
            assert "edit_file" in daozai.tool_names

    def test_hk_boss_aqiang_limited_tools(self, templates_dir, skills_loader):
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            aqiang = reg.get("aqiang")
            assert "write_file" not in aqiang.tool_names
            assert "edit_file" not in aqiang.tool_names
            assert "web_fetch" not in aqiang.tool_names

    def test_hk_boss_subagent_registry_no_imperial(self, templates_dir, skills_loader):
        """HK Boss registry should NOT load any imperial subagents."""
        with patch.dict(os.environ, {"AGENT_PERSONA": "hk_boss"}):
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            for name in ["xiaohuangmen", "sili_suitang", "dongchang_tanshi",
                         "shangbao_dianbu", "neiguan_yingzao"]:
                assert reg.get(name) is None, f"Imperial subagent '{name}' should not exist in HK Boss mode"


# ── Existing tests not affected ───────────────────────────────────


class TestExistingTestsNotAffected:
    def test_import_ok(self):
        import agent
        assert hasattr(agent, "AgentLoop")

    def test_default_subagent_count(self, templates_dir, skills_loader):
        """Default mode should still have exactly 5 subagents."""
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("AGENT_PERSONA", None)
            reg = SubagentRegistry(templates_dir / "subagents", skills_loader)
            assert len(reg.names()) == 5
