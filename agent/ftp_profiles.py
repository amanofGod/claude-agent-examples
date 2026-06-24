"""FTP profile manager — three-layer config: Server / Account / Course."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_CONFIG_DIR = Path.home() / ".config" / "claude-agent"
_DEFAULT_CONFIG_FILE = _DEFAULT_CONFIG_DIR / "ftp_profiles.json"

_PASSWORD_MASK = "***"


def _mask_password(text: str) -> str:
    """Mask any password-like values in text."""
    import re
    return re.sub(
        r'(password["\s:=]+)\S+',
        r'\1' + _PASSWORD_MASK,
        text,
        flags=re.IGNORECASE,
    )


class FtpProfileManager:
    """Manage FTP server, account, and course profiles."""

    def __init__(self, config_path: Path | None = None):
        self.config_path = config_path or _DEFAULT_CONFIG_FILE
        self._data: dict[str, Any] = {"servers": {}, "accounts": {}, "courses": {}}
        self.load()

    # ── Persistence ────────────────────────────────────────────────

    def load(self) -> None:
        if self.config_path.exists():
            try:
                raw = self.config_path.read_text(encoding="utf-8")
                data = json.loads(raw)
                if isinstance(data, dict):
                    self._data = {
                        "servers": data.get("servers", {}),
                        "accounts": data.get("accounts", {}),
                        "courses": data.get("courses", {}),
                    }
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load FTP profiles from %s: %s", self.config_path, e)

    def save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ── Server CRUD ────────────────────────────────────────────────

    @property
    def servers(self) -> dict[str, dict]:
        return self._data["servers"]

    def get_server(self, name: str) -> dict | None:
        return self._data["servers"].get(name)

    def add_server(self, name: str, host: str, port: int = 21, encoding: str = "utf-8") -> str:
        self._data["servers"][name] = {
            "host": host,
            "port": port,
            "encoding": encoding,
        }
        self.save()
        return f"已保存服务器配置 '{name}' ({host}:{port})"

    def delete_server(self, name: str) -> str:
        if name not in self._data["servers"]:
            return f"Error: 服务器 '{name}' 不存在"
        # Check if any account references this server
        for acc_name, acc in self._data["accounts"].items():
            if acc.get("server") == name:
                return f"Error: 账号 '{acc_name}' 仍引用此服务器，请先删除账号"
        del self._data["servers"][name]
        self.save()
        return f"已删除服务器 '{name}'"

    def list_servers(self) -> str:
        if not self._data["servers"]:
            return "暂无服务器配置"
        lines = ["服务器列表:"]
        for name, srv in self._data["servers"].items():
            lines.append(f"  - {name}: {srv['host']}:{srv['port']} (编码: {srv.get('encoding', 'utf-8')})")
        return "\n".join(lines)

    # ── Account CRUD ───────────────────────────────────────────────

    @property
    def accounts(self) -> dict[str, dict]:
        return self._data["accounts"]

    def get_account(self, name: str) -> dict | None:
        return self._data["accounts"].get(name)

    def add_account(
        self,
        name: str,
        server: str,
        username: str,
        password: str | None = None,
        password_env: str | None = None,
    ) -> str:
        if server not in self._data["servers"]:
            return f"Error: 服务器 '{server}' 不存在，请先添加服务器配置"
        acc: dict[str, Any] = {
            "server": server,
            "username": username,
        }
        if password_env:
            acc["password_env"] = password_env
        if password:
            acc["password"] = password
        self._data["accounts"][name] = acc
        self.save()
        return f"已保存账号 '{name}' (用户: {username}, 服务器: {server})"

    def delete_account(self, name: str) -> str:
        if name not in self._data["accounts"]:
            return f"Error: 账号 '{name}' 不存在"
        # Check if any course references this account
        for crs_name, crs in self._data["courses"].items():
            if crs.get("account") == name:
                return f"Error: 课程 '{crs_name}' 仍引用此账号，请先删除课程"
        del self._data["accounts"][name]
        self.save()
        return f"已删除账号 '{name}'"

    def list_accounts(self) -> str:
        if not self._data["accounts"]:
            return "暂无账号配置"
        lines = ["账号列表:"]
        for name, acc in self._data["accounts"].items():
            pwd_info = "密码: (env)" if acc.get("password_env") else "密码: (已存储)"
            lines.append(f"  - {name}: {acc['username']} @ {acc['server']}  {pwd_info}")
        return "\n".join(lines)

    def resolve_password(self, account: dict) -> str:
        """Resolve password from account config. password_env takes priority."""
        env_key = account.get("password_env")
        if env_key:
            pwd = os.environ.get(env_key, "")
            if pwd:
                return pwd
        return account.get("password", "")

    # ── Course CRUD ────────────────────────────────────────────────

    @property
    def courses(self) -> dict[str, dict]:
        return self._data["courses"]

    def get_course(self, name: str) -> dict | None:
        return self._data["courses"].get(name)

    def resolve_course(self, query: str) -> dict | None:
        """Find a course by name, subject, or alias (case-insensitive)."""
        q = query.strip().lower()
        # Exact key match
        if query in self._data["courses"]:
            return self._data["courses"][query]
        # Match by subject or aliases
        for name, crs in self._data["courses"].items():
            if crs.get("subject", "").lower() == q:
                return crs
            aliases = crs.get("aliases", [])
            if any(a.lower() == q for a in aliases):
                return crs
        # Fuzzy: substring match on subject and aliases
        for name, crs in self._data["courses"].items():
            if q in crs.get("subject", "").lower():
                return crs
            if any(q in a.lower() for a in crs.get("aliases", [])):
                return crs
        return None

    def add_course(
        self,
        name: str,
        subject: str,
        account: str,
        base_path: str,
        aliases: list[str] | None = None,
        student_keywords: list[str] | None = None,
        expected_assignments: list[str] | None = None,
        confirm_before_scan: bool = True,
    ) -> str:
        if account not in self._data["accounts"]:
            return f"Error: 账号 '{account}' 不存在，请先添加账号配置"
        self._data["courses"][name] = {
            "subject": subject,
            "aliases": aliases or [],
            "account": account,
            "base_path": base_path,
            "student_keywords": student_keywords or [],
            "expected_assignments": expected_assignments or [],
            "confirm_before_scan": confirm_before_scan,
        }
        self.save()
        return f"已保存课程 '{name}' (科目: {subject}, 路径: {base_path})"

    def delete_course(self, name: str) -> str:
        if name not in self._data["courses"]:
            return f"Error: 课程 '{name}' 不存在"
        del self._data["courses"][name]
        self.save()
        return f"已删除课程 '{name}'"

    def list_courses(self) -> str:
        if not self._data["courses"]:
            return "暂无课程配置"
        lines = ["课程列表:"]
        for name, crs in self._data["courses"].items():
            aliases = ", ".join(crs.get("aliases", [])) or "(无)"
            expected = len(crs.get("expected_assignments", []))
            lines.append(
                f"  - {name}: {crs['subject']}  "
                f"路径: {crs['base_path']}  "
                f"别名: {aliases}  "
                f"预期作业: {expected} 项"
            )
        return "\n".join(lines)

    def show_course(self, name: str) -> str:
        """Show detailed course info (with password masked)."""
        crs = self.get_course(name)
        if not crs:
            # Try resolve
            crs = self.resolve_course(name)
        if not crs:
            return f"Error: 课程 '{name}' 不存在"

        acc = self.get_account(crs.get("account", ""))
        srv_name = acc.get("server", "") if acc else ""
        srv = self.get_server(srv_name)

        lines = [
            f"课程: {crs.get('subject', name)}",
            f"配置名: {name}",
            f"FTP 路径: {crs.get('base_path', '')}",
            f"服务器: {srv_name} ({srv.get('host', '?')}:{srv.get('port', '?')})" if srv else f"服务器: {srv_name}",
            f"账号: {crs.get('account', '')} ({acc.get('username', '?') if acc else '?'})",
            f"编码: {srv.get('encoding', 'utf-8') if srv else '?'}",
            f"别名: {', '.join(crs.get('aliases', [])) or '(无)'}",
            f"学生关键词: {', '.join(crs.get('student_keywords', [])) or '(无)'}",
            f"扫描前确认: {'是' if crs.get('confirm_before_scan', True) else '否'}",
        ]

        expected = crs.get("expected_assignments", [])
        if expected:
            lines.append(f"预期作业 ({len(expected)} 项): {', '.join(expected)}")
        else:
            lines.append("预期作业: 未设置（无法判断是否交齐）")

        return "\n".join(lines)

    def resolve_connection(self, course_name: str) -> dict[str, Any] | str:
        """Resolve a course name into FTP connection config.

        Returns dict with host, port, encoding, user, password, base_path,
        or an error string.
        """
        crs = self.resolve_course(course_name)
        if not crs:
            return f"Error: 未找到匹配 '{course_name}' 的课程配置"

        acc_name = crs.get("account", "")
        acc = self.get_account(acc_name)
        if not acc:
            return f"Error: 账号 '{acc_name}' 不存在"

        srv_name = acc.get("server", "")
        srv = self.get_server(srv_name)
        if not srv:
            return f"Error: 服务器 '{srv_name}' 不存在"

        password = self.resolve_password(acc)
        if not password:
            return f"Error: 账号 '{acc_name}' 的密码未配置（.env 中无 {acc.get('password_env', '?')}）"

        return {
            "host": srv["host"],
            "port": srv.get("port", 21),
            "encoding": srv.get("encoding", "utf-8"),
            "user": acc["username"],
            "password": password,
            "base_path": crs.get("base_path", "/"),
            "timeout": int(os.environ.get("FTP_TIMEOUT", "30")),
        }
