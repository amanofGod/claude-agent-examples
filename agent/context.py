from __future__ import annotations
import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .skills import SkillsLoader

if TYPE_CHECKING:
    from .memory import MemoryStore


def _resolve_persona_dir(docs_dir: Path) -> Path | None:
    """Return the persona directory if AGENT_PERSONA is set and exists."""
    persona = os.environ.get("AGENT_PERSONA", "").strip()
    if not persona:
        return None
    persona_dir = docs_dir / "personas" / persona
    return persona_dir if persona_dir.is_dir() else None


class ContextBuilder:
    _BOOTSTRAP_FILES = ["SOUL.md", "USER.md"]

    def __init__(
        self,
        docs_dir: Path,
        skills_loader: SkillsLoader,
        memory: MemoryStore | None = None,
    ):
        self.docs_dir = docs_dir
        self.skills = skills_loader
        self.memory = memory
        self.persona_dir = _resolve_persona_dir(docs_dir)
        self._env = Environment(
            loader=FileSystemLoader(docs_dir / "agent"),
            autoescape=select_autoescape(enabled_extensions=("html",)),
        )

    def render_template(self, name: str, **kwargs) -> str:
        # If persona has this template, use it; otherwise fall back to default
        if self.persona_dir:
            persona_file = self.persona_dir / name
            if persona_file.exists():
                try:
                    content = persona_file.read_text(encoding="utf-8")
                    return self._env.from_string(content).render(**kwargs)
                except Exception:
                    return ""
        try:
            template = self._env.get_template(name)
            return template.render(**kwargs)
        except Exception:
            return ""

    def build_system_prompt(self) -> str:
        parts = []

        # Load bootstrap files: persona overrides take priority over defaults
        bootstrap_parts = []
        for name in self._BOOTSTRAP_FILES:
            # Check persona directory first
            if self.persona_dir:
                persona_file = self.persona_dir / name
                if persona_file.exists():
                    bootstrap_parts.append(persona_file.read_text(encoding="utf-8").strip())
                    continue
            # Fall back to default
            default_file = self.docs_dir / name
            if default_file.exists():
                bootstrap_parts.append(default_file.read_text(encoding="utf-8").strip())

        bootstrap = "\n\n".join(bootstrap_parts)
        if bootstrap:
            parts.append(bootstrap)

        identity = self.render_template("identity.md", workspace=str(self.docs_dir.parent))
        if identity:
            parts.append(identity)

        if self.memory:
            memory = self.memory.read_memory().strip()
            if memory:
                parts.append(f"# Long-term Memory\n\n{memory}")

        always_skills = self.skills.get_always_skills()
        if always_skills:
            always_content = self.skills.load_skills_for_context(always_skills)
            if always_content:
                parts.append(f"# Active Skills\n\n{always_content}")

        skills_summary = self.skills.build_skills_summary(exclude=set(always_skills))
        if skills_summary:
            parts.append(
                self.render_template("skills_section.md", skills_summary=skills_summary)
            )

        return "\n\n---\n\n".join(parts)