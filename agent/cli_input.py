"""CLI input layer — simple, reliable, Ctrl+C works."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class UserInput:
    raw_text: str
    display_text: str
    is_paste: bool = False
    paste_id: str | None = None
    line_count: int = 1
    saved_path: str | None = None


class CliInput:
    def __init__(self, prompt_str: str = "You > ", save_dir: str | Path = "data/pastes"):
        self._prompt_str = prompt_str
        self._save_dir = Path(save_dir)
        self._paste_counter = 0

    def prompt(self) -> UserInput:
        raw = input(self._prompt_str)
        line_count = raw.count("\n") + 1
        is_paste = line_count > 1

        if is_paste:
            self._paste_counter += 1
            paste_id = f"paste_{self._paste_counter:06d}"
            display = f"› [Pasted text #{self._paste_counter} +{line_count - 1} lines]"
            try:
                self._save_dir.mkdir(parents=True, exist_ok=True)
                (self._save_dir / f"{paste_id}.txt").write_text(raw, encoding="utf-8")
                saved = str(self._save_dir / f"{paste_id}.txt")
            except OSError:
                saved = None
            return UserInput(raw_text=raw, display_text=display, is_paste=True,
                           paste_id=paste_id, line_count=line_count, saved_path=saved)
        else:
            return UserInput(raw_text=raw, display_text=raw, is_paste=False, line_count=1)

    def close(self) -> None:
        pass


def is_env_paste(text: str) -> bool:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return False
    return all(re.match(r'^[A-Z][A-Z0-9_]*=.+$', line) for line in lines)
