"""Environment configuration handler — parse, validate, save KEY=VALUE pairs."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# Keys that contain sensitive values
_SENSITIVE_KEYS = {"password", "secret", "token", "key", "credential"}

# Pattern: KEY=VALUE (KEY is uppercase letters/digits/underscore)
_ENV_PATTERN = re.compile(r'^([A-Z][A-Z0-9_]*)=(.+)$')


def is_env_line(line: str) -> bool:
    """Check if a line looks like KEY=VALUE assignment."""
    return bool(_ENV_PATTERN.match(line.strip()))


def parse_env_line(line: str) -> tuple[str, str] | None:
    """Parse a single KEY=VALUE line. Returns (key, value) or None."""
    m = _ENV_PATTERN.match(line.strip())
    if m:
        return m.group(1), m.group(2)
    return None


def is_sensitive_key(key: str) -> bool:
    """Check if a key likely contains sensitive data."""
    key_lower = key.lower()
    return any(s in key_lower for s in _SENSITIVE_KEYS)


def mask_value(key: str, value: str) -> str:
    """Mask sensitive values for display."""
    if is_sensitive_key(key):
        return "******"
    return value


def format_env_pairs(pairs: dict[str, str]) -> str:
    """Format env pairs for display (with password masking)."""
    lines = []
    for k, v in pairs.items():
        lines.append(f"  {k} = {mask_value(k, v)}")
    return "\n".join(lines)


def load_env_file(path: Path) -> dict[str, str]:
    """Load existing .env file into a dict."""
    if not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parsed = parse_env_line(line)
        if parsed:
            result[parsed[0]] = parsed[1]
    return result


def save_env_file(path: Path, pairs: dict[str, str], merge: bool = True) -> int:
    """Save pairs to .env file.

    Args:
        path: Path to .env file
        pairs: Key-value pairs to save
        merge: If True, merge with existing file. If False, overwrite.

    Returns:
        Number of keys written/updated.
    """
    existing = {}
    if merge and path.exists():
        existing = load_env_file(path)

    existing.update(pairs)

    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for k, v in existing.items():
        lines.append(f"{k}={v}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(pairs)


def extract_ftp_profile_hint(pairs: dict[str, str]) -> dict | None:
    """Extract FTP profile info from env pairs if enough fields are present.

    Returns a dict suitable for save_ftp_profile, or None.
    """
    # Look for patterns like FTP_*_HOST, FTP_*_USER, FTP_*_PASSWORD
    # or FTP_HOST, FTP_USER, FTP_PASSWORD
    groups: dict[str, dict[str, str]] = {}

    for key, val in pairs.items():
        if not key.startswith("FTP_"):
            continue
        # Try to extract group name: FTP_OPENSTACK_HOST → OPENSTACK
        parts = key.split("_")
        if len(parts) >= 3:
            # FTP_OPENSTACK_HOST → group=OPENSTACK, field=HOST
            group = "_".join(parts[1:-1])
            field = parts[-1]
        elif len(parts) == 2:
            # FTP_HOST → group="", field=HOST
            group = ""
            field = parts[1]
        else:
            continue

        if group not in groups:
            groups[group] = {}
        groups[group][field] = val

    # Find the group with the most fields
    best_group = ""
    best_count = 0
    for group, fields in groups.items():
        count = len(fields)
        if count > best_count:
            best_count = count
            best_group = group

    if best_count < 2:
        return None

    fields = groups[best_group]
    host = fields.get("HOST", "")
    user = fields.get("USER", "")
    password = fields.get("PASSWORD", "")

    if not host:
        return None

    return {
        "host": host,
        "port": int(fields.get("PORT", "21")),
        "username": user,
        "password": password,
        "base_dir": fields.get("BASE_DIR", "/"),
        "encoding": fields.get("ENCODING", "utf-8"),
        "group_name": best_group,
    }
