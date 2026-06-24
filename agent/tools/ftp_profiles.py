"""FTP profile management tool — CRUD for server/account/course configs."""
from __future__ import annotations

import json
import logging
from typing import Any

from .base import Tool
from .schema import StringSchema, tool_parameters_schema

logger = logging.getLogger(__name__)


class ManageFtpProfilesTool(Tool):
    name = "manage_ftp_profiles"
    description = (
        "管理 FTP 课程配置。支持的操作：\n"
        "- list: 列出所有服务器/账号/课程配置\n"
        "- add_server: 添加服务器配置\n"
        "- add_account: 添加账号配置\n"
        "- add_course: 添加课程配置\n"
        "- show: 查看某个课程的详细配置\n"
        "- delete: 删除指定配置\n"
        "- resolve: 通过课程名/别名查找课程配置\n"
        "密码在输出中自动脱敏。"
    )

    def __init__(self, profile_manager):
        self._pm = profile_manager

    @property
    def parameters(self) -> dict:
        return tool_parameters_schema(
            action=StringSchema(
                "操作类型",
                enum=["list", "add_server", "add_account", "add_course", "show", "delete", "resolve"],
            ),
            target=StringSchema(
                "操作对象类型（list/delete/show 时使用）",
                enum=["servers", "accounts", "courses"],
                nullable=True,
            ),
            name=StringSchema("配置名称（add/show/delete/resolve 时使用）", nullable=True),
            data=StringSchema(
                "JSON 格式的配置数据（add_server/add_account/add_course 时使用）。"
                "add_server: {host, port?, encoding?}。"
                "add_account: {server, username, password?, password_env?}。"
                "add_course: {subject, account, base_path, aliases?, student_keywords?, expected_assignments?, confirm_before_scan?}。",
                nullable=True,
            ),
        )

    def execute(
        self,
        action: str,
        target: str | None = None,
        name: str | None = None,
        data: str | None = None,
        **kwargs: Any,
    ) -> str:
        try:
            return self._dispatch(action, target, name, data)
        except Exception as e:
            return f"Error: {e}"

    def _dispatch(self, action: str, target: str | None, name: str | None, data: str | None) -> str:
        if action == "list":
            return self._handle_list(target)
        elif action == "add_server":
            return self._handle_add_server(name, data)
        elif action == "add_account":
            return self._handle_add_account(name, data)
        elif action == "add_course":
            return self._handle_add_course(name, data)
        elif action == "show":
            return self._handle_show(name)
        elif action == "delete":
            return self._handle_delete(target, name)
        elif action == "resolve":
            return self._handle_resolve(name)
        else:
            return f"Error: 未知操作 '{action}'"

    def _handle_list(self, target: str | None) -> str:
        if target == "servers":
            return self._pm.list_servers()
        elif target == "accounts":
            return self._pm.list_accounts()
        elif target == "courses":
            return self._pm.list_courses()
        else:
            # List all
            parts = [
                self._pm.list_servers(),
                "",
                self._pm.list_accounts(),
                "",
                self._pm.list_courses(),
            ]
            return "\n".join(parts)

    def _handle_add_server(self, name: str | None, data: str | None) -> str:
        if not name:
            return "Error: 缺少服务器名称 (name)"
        if not data:
            return "Error: 缺少服务器配置数据 (data)"
        d = json.loads(data)
        return self._pm.add_server(
            name=name,
            host=d["host"],
            port=d.get("port", 21),
            encoding=d.get("encoding", "utf-8"),
        )

    def _handle_add_account(self, name: str | None, data: str | None) -> str:
        if not name:
            return "Error: 缺少账号名称 (name)"
        if not data:
            return "Error: 缺少账号配置数据 (data)"
        d = json.loads(data)
        return self._pm.add_account(
            name=name,
            server=d["server"],
            username=d["username"],
            password=d.get("password"),
            password_env=d.get("password_env"),
        )

    def _handle_add_course(self, name: str | None, data: str | None) -> str:
        if not name:
            return "Error: 缺少课程名称 (name)"
        if not data:
            return "Error: 缺少课程配置数据 (data)"
        d = json.loads(data)
        return self._pm.add_course(
            name=name,
            subject=d["subject"],
            account=d["account"],
            base_path=d["base_path"],
            aliases=d.get("aliases"),
            student_keywords=d.get("student_keywords"),
            expected_assignments=d.get("expected_assignments"),
            confirm_before_scan=d.get("confirm_before_scan", True),
        )

    def _handle_show(self, name: str | None) -> str:
        if not name:
            return "Error: 缺少配置名称 (name)"
        return self._pm.show_course(name)

    def _handle_delete(self, target: str | None, name: str | None) -> str:
        if not target:
            return "Error: 缺少操作对象类型 (target: servers/accounts/courses)"
        if not name:
            return "Error: 缺少配置名称 (name)"
        if target == "servers":
            return self._pm.delete_server(name)
        elif target == "accounts":
            return self._pm.delete_account(name)
        elif target == "courses":
            return self._pm.delete_course(name)
        else:
            return f"Error: 未知对象类型 '{target}'"

    def _handle_resolve(self, name: str | None) -> str:
        if not name:
            return "Error: 缺少查询关键词 (name)"
        crs = self._pm.resolve_course(name)
        if not crs:
            return f"未找到匹配 '{name}' 的课程配置"
        # Find the key for this course
        for k, v in self._pm.courses.items():
            if v is crs:
                return self._pm.show_course(k)
        return self._pm.show_course(name)
