"""Fast path router — bypass LLM for obvious FTP assignment scan requests."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class PendingFtpTask:
    """Incomplete FTP scan request waiting for submitter_keyword."""
    host: str = ""
    port: int = 21
    username: str = ""
    password: str = ""
    base_dir: str = ""
    encoding: str = "gbk"
    submitter_keyword: str = ""

    def is_complete(self) -> bool:
        return bool(self.host and self.username and self.password
                    and self.base_dir and self.submitter_keyword)

    def missing_fields(self) -> list[str]:
        missing = []
        if not self.host:
            missing.append("host")
        if not self.username:
            missing.append("username")
        if not self.password:
            missing.append("password")
        if not self.base_dir:
            missing.append("base_dir")
        if not self.submitter_keyword:
            missing.append("学号或姓名")
        return missing

    def to_debug_dict(self) -> dict:
        """Return dict safe for debug output (password masked)."""
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": "******" if self.password else "",
            "base_dir": self.base_dir,
            "encoding": self.encoding,
            "submitter_keyword": self.submitter_keyword,
        }


# ── Chinese path cleaner ─────────────────────────────────────────

def _clean_chinese_path(path: str) -> str:
    """Remove abnormal spaces between Chinese characters.

    '管 理平台' → '管理平台'
    but 'New York' stays unchanged.
    """
    # Match: Chinese char + space + Chinese char → remove space
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', path)
    # Repeat to handle consecutive cases like "管 理 平 台"
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', cleaned)
    return cleaned


# ── Parameter extraction ─────────────────────────────────────────

_IP_PATTERN = re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})')

# Patterns for extracting FTP parameters from natural language
_HOST_PATTERNS = [
    re.compile(r'(?:host|主机|地址|FTP地址是?|服务器)[\s:：]*' + _IP_PATTERN.pattern, re.IGNORECASE),
    re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'),  # bare IP
]

_USER_PATTERNS = [
    re.compile(r'(?:用户名|账号|user(?:name)?)[\s是:：]*(\S+)', re.IGNORECASE),
]

_PASS_PATTERNS = [
    re.compile(r'(?:密码|password)[\s是:：]*(\S+)', re.IGNORECASE),
]

_USERPASS_SAME_PATTERNS = [
    re.compile(r'(?:用户名)?密码?都是?[\s:：]*(\S+)', re.IGNORECASE),
    re.compile(r'账号密码都是?[\s:：]*(\S+)', re.IGNORECASE),
]

_DIR_PATTERNS = [
    re.compile(r'(?:路径是这个|路径是|目录是)\s*(/\S+.*?)$', re.IGNORECASE),
    re.compile(r'(?:路径|目录|base_dir|basepath)[\s是:：这个]*(/\S+.*?)$', re.IGNORECASE),
]

# Patterns for detecting "this is a student ID" input
_STUDENT_ID_PATTERNS = [
    re.compile(r'^\d{8,12}$'),  # pure number, 8-12 digits
    re.compile(r'^[一-鿿]{2,4}$'),  # 2-4 Chinese chars (name)
    re.compile(r'^\d{8,12}\s+[一-鿿]{2,4}$'),  # "2340231121 郭润炜"
    re.compile(r'^[一-鿿]{2,4}\s+\d{8,12}$'),  # "郭润炜 2340231121"
]


def _extract_host(text: str) -> str:
    for pat in _HOST_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1)
    return ""


def _extract_user_pass(text: str) -> tuple[str, str]:
    """Extract username and password. Returns (user, password)."""
    # Check "用户名密码都是 X" pattern first
    for pat in _USERPASS_SAME_PATTERNS:
        m = pat.search(text)
        if m:
            val = m.group(1)
            return val, val

    user = ""
    password = ""

    for pat in _USER_PATTERNS:
        m = pat.search(text)
        if m:
            user = m.group(1)
            break

    for pat in _PASS_PATTERNS:
        m = pat.search(text)
        if m:
            password = m.group(1)
            break

    return user, password


def _extract_dir(text: str) -> str:
    for pat in _DIR_PATTERNS:
        m = pat.search(text)
        if m:
            path = m.group(1).strip()
            # Clean trailing punctuation
            path = path.rstrip("，。,.、；;")
            # Clean Chinese spaces
            path = _clean_chinese_path(path)
            return path
    return ""


def _is_student_id_input(text: str) -> bool:
    """Check if input looks like a student ID or name (for pending task)."""
    text = text.strip()
    # Exclude cancel commands
    if is_cancel_command(text):
        return False
    return any(pat.match(text) for pat in _STUDENT_ID_PATTERNS)


# ── FTP intent detection ─────────────────────────────────────────

_FTP_KEYWORDS = [
    "查作业", "作业交了", "提交情况", "ftp", "FTP",
    "交了没", "交齐", "作业情况", "提交了没",
]

_FTP_FIELD_INDICATORS = [
    "host", "主机", "地址", "用户名", "账号", "user",
    "密码", "password", "路径", "目录", "base_dir",
]


def is_ftp_scan_request(text: str) -> bool:
    """Detect if user input is an FTP assignment scan request with explicit params."""
    text_lower = text.lower()

    # Has FTP-related keyword
    has_keyword = any(kw in text_lower for kw in _FTP_KEYWORDS)

    # Has at least 2 FTP field indicators
    field_count = sum(1 for fi in _FTP_FIELD_INDICATORS if fi in text_lower)

    # Has an IP address
    has_ip = bool(_IP_PATTERN.search(text))

    # Decision: keyword + (fields >= 2 or IP)
    if has_keyword and (field_count >= 2 or has_ip):
        return True

    # Also match: has IP + has user/password patterns (even without keyword)
    if has_ip and field_count >= 2:
        return True

    return False


# ── Short FTP query detection (no explicit params) ────────────────

_SHORT_FTP_KEYWORDS = [
    "查作业", "作业交了", "作业交齐", "提交情况",
    "交了没", "交齐了吗", "作业情况", "提交了没",
    "查上次", "openstack作业", "查一下作业",
]


def is_short_ftp_query(text: str) -> bool:
    """Detect short FTP query without explicit host/path params.

    These should trigger profile lookup, not LLM call.
    """
    text_lower = text.lower().strip()
    return any(kw in text_lower for kw in _SHORT_FTP_KEYWORDS)


# ── Confirmation detection ────────────────────────────────────────

_CONFIRM_KEYWORDS = {"是", "对", "嗯", "好", "确认", "按这个查", "直接查", "查", "ok", "yes"}
_CANCEL_KEYWORDS = {"取消", "算了", "不查了", "cancel", "不用了", "不是", "换一个"}


def is_confirm_command(text: str) -> bool:
    text = text.strip().lower()
    return text in _CONFIRM_KEYWORDS


def is_cancel_command(text: str) -> bool:
    """Check if user wants to cancel the pending task."""
    text = text.strip().lower()
    return text in _CANCEL_KEYWORDS


# ── Profile management (multi-profile) ─────────────────────────────

import os as _os


def _get_profile_path() -> Path:
    """Get profile file path. Overridable via AGENT_FTP_PROFILE_PATH env var."""
    custom = _os.environ.get("AGENT_FTP_PROFILE_PATH", "")
    if custom:
        return Path(custom)
    return Path.home() / ".config" / "claude-agent" / "ftp_profiles.json"


def _load_profiles_db() -> dict:
    """Load the multi-profile database."""
    path = _get_profile_path()
    if not path.exists():
        return {"version": 1, "last_used_profile": "", "profiles": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "profiles" in data:
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"version": 1, "last_used_profile": "", "profiles": []}


def _save_profiles_db(db: dict) -> None:
    """Save the multi-profile database."""
    path = _get_profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


def _derive_profile_name(base_dir: str) -> str:
    """Derive a short profile name from base_dir path."""
    parts = [p for p in base_dir.strip("/").split("/") if p]
    if len(parts) >= 2:
        return f"{parts[-2]}_{parts[-1]}"
    return parts[-1] if parts else "default"


def save_ftp_profile(
    host: str,
    port: int,
    username: str,
    base_dir: str,
    encoding: str,
    submitter_keyword: str,
    summary: dict | None = None,
    password_rule: str | None = None,
) -> None:
    """Save or update an FTP profile (no plaintext password).

    If profile_name already exists, update it. Otherwise append.
    """
    from datetime import datetime

    profile_name = _derive_profile_name(base_dir)
    db = _load_profiles_db()

    # Find existing profile by name
    existing_idx = None
    for i, p in enumerate(db["profiles"]):
        if p.get("profile_name") == profile_name:
            existing_idx = i
            break

    profile = {
        "type": "ftp_assignment_profile",
        "profile_name": profile_name,
        "host": host,
        "port": port,
        "username": username,
        "base_dir": base_dir,
        "encoding": encoding,
        "last_submitter_keyword": submitter_keyword,
        "last_success_at": datetime.now().isoformat(timespec="seconds"),
    }
    if password_rule:
        profile["password_rule"] = password_rule
    if summary:
        profile["last_summary"] = summary

    if existing_idx is not None:
        db["profiles"][existing_idx] = profile
    else:
        db["profiles"].append(profile)

    db["last_used_profile"] = profile_name
    _save_profiles_db(db)
    logger.info("Saved FTP profile: %s", profile_name)


def load_ftp_profile(name: str | None = None) -> dict | None:
    """Load a profile by name, or the last used one."""
    db = _load_profiles_db()
    profiles = db.get("profiles", [])
    if not profiles:
        return None

    if name:
        # Find by exact name or substring
        for p in profiles:
            if p.get("profile_name") == name:
                return p
        for p in profiles:
            if name.lower() in p.get("profile_name", "").lower():
                return p
        return None

    # Load last_used_profile
    last = db.get("last_used_profile", "")
    if last:
        for p in profiles:
            if p.get("profile_name") == last:
                return p

    # Fallback to first profile
    return profiles[0] if profiles else None


def list_ftp_profiles() -> list[dict]:
    """List all saved profiles."""
    db = _load_profiles_db()
    return db.get("profiles", [])


def delete_ftp_profile(name: str) -> str:
    """Delete a profile by name."""
    db = _load_profiles_db()
    before = len(db["profiles"])
    db["profiles"] = [p for p in db["profiles"] if p.get("profile_name") != name]
    if len(db["profiles"]) == before:
        return f"Error: profile '{name}' not found"
    if db.get("last_used_profile") == name:
        db["last_used_profile"] = ""
    _save_profiles_db(db)
    return f"Deleted profile '{name}'"


def resolve_password(profile: dict) -> tuple[str, str]:
    """Resolve password for a profile. Returns (password, status).

    Priority:
    1. Profile-name env: FTP_{NAME}_PASSWORD (exact or substring match)
    2. Username env: FTP_PASSWORD_{USERNAME}
    3. Generic FTP_PASSWORD (only if FTP_USER matches)
    4. password_rule == "same_as_username"
    5. Missing
    """
    username = profile.get("username", "")
    profile_name = profile.get("profile_name", "")

    # 1. Profile-name-based env: look for FTP_*_PASSWORD where * matches profile name
    #    e.g. profile "2026OPENSTACK管理平台_一班" → matches FTP_OPENSTACK_PASSWORD
    if profile_name:
        # Exact match
        env_key = f"FTP_{profile_name.upper().replace('-', '_').replace(' ', '_')}_PASSWORD"
        pwd = _os.environ.get(env_key, "")
        if pwd:
            return pwd, f"env:{env_key}"

        # Substring match: find env vars like FTP_OPENSTACK_PASSWORD
        # where OPENSTACK appears in profile_name
        profile_upper = profile_name.upper()
        for key, val in _os.environ.items():
            if key.startswith("FTP_") and key.endswith("_PASSWORD") and val:
                # Extract the middle part: FTP_OPENSTACK_PASSWORD → OPENSTACK
                middle = key[4:-9]  # Remove FTP_ prefix and _PASSWORD suffix
                if middle and middle in profile_upper:
                    return val, f"env:{key}"

    # 2. Username-based env: FTP_PASSWORD_UPLOAD_2160
    if username:
        pwd = _os.environ.get(f"FTP_PASSWORD_{username.upper()}", "")
        if pwd:
            return pwd, f"env:FTP_PASSWORD_{username.upper()}"

    # 3. Generic FTP_PASSWORD (only if FTP_USER matches this profile's username)
    pwd = _os.environ.get("FTP_PASSWORD", "")
    if pwd and username:
        env_user = _os.environ.get("FTP_USER", "")
        if env_user == username:
            return pwd, "env:FTP_PASSWORD"

    # 4. password_rule fallback
    if profile.get("password_rule") == "same_as_username":
        return profile.get("username", ""), "rule_same_as_username"

    return "", "missing"


def get_password_display(profile: dict) -> str:
    """Get human-readable password status for display to user."""
    _, status = resolve_password(profile)
    if status.startswith("env:"):
        return f"已从 .env 读取 ({status[4:]})"
    if status == "rule_same_as_username":
        return "按规则使用账号同密码"
    return "未保存，需要你补充"


# ── Main parsing function ────────────────────────────────────────


def parse_ftp_request(text: str) -> PendingFtpTask | None:
    """Try to extract FTP parameters from user input.

    Returns PendingFtpTask if this looks like an FTP request, None otherwise.
    """
    if not is_ftp_scan_request(text):
        return None

    host = _extract_host(text)
    username, password = _extract_user_pass(text)
    base_dir = _extract_dir(text)

    task = PendingFtpTask(
        host=host,
        username=username,
        password=password,
        base_dir=base_dir,
    )

    # Only return if we got at least host + (user or password)
    if task.host and (task.username or task.password):
        return task

    return None


def fill_student_keyword(pending: PendingFtpTask, text: str) -> PendingFtpTask:
    """Fill submitter_keyword from a short user input (student ID/name)."""
    pending.submitter_keyword = text.strip()
    return pending


def is_cancel_command(text: str) -> bool:
    """Check if user wants to cancel the pending task."""
    text = text.strip().lower()
    return text in ("取消", "算了", "不查了", "cancel", "取消查询", "不用了")
