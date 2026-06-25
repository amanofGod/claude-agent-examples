"""CLI input layer with paste detection and condensed display.

Uses prompt_toolkit for bracketed paste support.
Multi-line pastes show as: › [Pasted text #N +X lines]
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Sensitive key patterns for masking
_SENSITIVE_PATTERNS = re.compile(
    r'(password|passwd|secret|token|api_key|apikey|credential|auth)',
    re.IGNORECASE,
)


@dataclass
class UserInput:
    """Structured user input from CLI."""
    raw_text: str            # Full input content
    display_text: str        # What to show in history/terminal
    is_paste: bool = False   # Whether this was a multi-line paste
    paste_id: str | None = None
    line_count: int = 1
    saved_path: str | None = None  # Path where paste was saved

    def contains_sensitive(self) -> bool:
        """Check if input likely contains sensitive data."""
        for line in self.raw_text.splitlines():
            if "=" in line:
                key = line.split("=", 1)[0].strip().upper()
                if _SENSITIVE_PATTERNS.search(key):
                    return True
        return False


class CliInput:
    """CLI input handler with paste detection."""

    def __init__(self, prompt_str: str = "You > ", save_dir: str | Path = "data/pastes"):
        self._prompt_str = prompt_str
        self._save_dir = Path(save_dir)
        self._paste_counter = 0
        self._session = None

    def _get_session(self):
        """Lazy-init prompt_toolkit session."""
        if self._session is None:
            try:
                from prompt_toolkit import PromptSession
                from prompt_toolkit.patch_stdout import patch_stdout

                self._session = PromptSession(
                    multiline=False,
                )
                # patch_stdout ensures prompt_toolkit plays nice with
                # background threads and logger output
                self._patch = patch_stdout()
                self._patch.__enter__()
            except ImportError:
                self._session = "fallback"
        return self._session

    def prompt(self) -> UserInput:
        """Read user input, detect paste, return structured UserInput."""
        session = self._get_session()

        if session == "fallback":
            return self._fallback_prompt()

        try:
            raw = session.prompt(self._prompt_str)
        except KeyboardInterrupt:
            raise
        except EOFError:
            raise
        except Exception:
            return self._fallback_prompt()

        return self._process_input(raw)

    def _fallback_prompt(self) -> UserInput:
        """Fallback to plain input() if prompt_toolkit unavailable."""
        try:
            raw = input(self._prompt_str)
        except KeyboardInterrupt:
            raise
        except EOFError:
            raise
        return self._process_input(raw)

    def _process_input(self, raw: str) -> UserInput:
        """Process raw input into UserInput with paste detection."""
        line_count = raw.count("\n") + 1
        is_paste = line_count > 1

        if is_paste:
            self._paste_counter += 1
            paste_id = f"paste_{self._paste_counter:06d}"
            display = f"› [Pasted text #{self._paste_counter} +{line_count - 1} lines]"

            # Save paste to file
            saved_path = self._save_paste(paste_id, raw)

            return UserInput(
                raw_text=raw,
                display_text=display,
                is_paste=True,
                paste_id=paste_id,
                line_count=line_count,
                saved_path=str(saved_path) if saved_path else None,
            )
        else:
            return UserInput(
                raw_text=raw,
                display_text=raw,
                is_paste=False,
                line_count=1,
            )

    def _save_paste(self, paste_id: str, content: str) -> Path | None:
        """Save paste content to file."""
        try:
            self._save_dir.mkdir(parents=True, exist_ok=True)
            path = self._save_dir / f"{paste_id}.txt"
            path.write_text(content, encoding="utf-8")
            return path
        except OSError as e:
            logger.warning("Failed to save paste: %s", e)
            return None

    def close(self) -> None:
        """Clean up prompt_toolkit session."""
        if self._session and self._session != "fallback":
            try:
                self._patch.__exit__(None, None, None)
            except Exception:
                pass


def is_env_paste(text: str) -> bool:
    """Check if pasted text is entirely KEY=VALUE lines."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return False
    return all(re.match(r'^[A-Z][A-Z0-9_]*=.+$', line) for line in lines)
