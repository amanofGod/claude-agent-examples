"""Tests for agent.fast_path — FTP fast path router."""
from __future__ import annotations

import pytest

from agent.fast_path import (
    PendingFtpTask,
    parse_ftp_request,
    fill_student_keyword,
    is_cancel_command,
    is_ftp_scan_request,
    _clean_chinese_path,
    _extract_host,
    _extract_user_pass,
    _extract_dir,
    _is_student_id_input,
)


# ── Chinese path cleaner ─────────────────────────────────────────


class TestCleanChinesePath:
    def test_remove_space_between_chinese(self):
        assert _clean_chinese_path("管 理平台") == "管理平台"

    def test_multiple_spaces(self):
        assert _clean_chinese_path("管 理 平 台") == "管理平台"

    def test_english_unchanged(self):
        assert _clean_chinese_path("New York") == "New York"

    def test_mixed(self):
        assert _clean_chinese_path("/2026OPENSTACK管 理平台/一班") == "/2026OPENSTACK管理平台/一班"

    def test_no_spaces(self):
        assert _clean_chinese_path("管理平台") == "管理平台"


# ── Host extraction ──────────────────────────────────────────────


class TestExtractHost:
    def test_bare_ip(self):
        assert _extract_host("host172.16.3.242") == "172.16.3.242"

    def test_host_prefix(self):
        assert _extract_host("host 172.16.3.242") == "172.16.3.242"

    def test_chinese_prefix(self):
        assert _extract_host("主机 172.16.3.242") == "172.16.3.242"

    def test_ftp_address(self):
        assert _extract_host("FTP地址是172.16.3.242") == "172.16.3.242"

    def test_no_host(self):
        assert _extract_host("没有IP地址") == ""


# ── User/password extraction ─────────────────────────────────────


class TestExtractUserPass:
    def test_same_password(self):
        user, pwd = _extract_user_pass("用户名密码都是upload_2160")
        assert user == "upload_2160"
        assert pwd == "upload_2160"

    def test_separate(self):
        user, pwd = _extract_user_pass("用户名是admin 密码是secret")
        assert user == "admin"
        assert pwd == "secret"

    def test_account_password(self):
        user, pwd = _extract_user_pass("账号 upload_2160 密码 upload_2160")
        assert user == "upload_2160"
        assert pwd == "upload_2160"

    def test_no_user(self):
        user, pwd = _extract_user_pass("帮我查一下作业")
        assert user == ""
        assert pwd == ""


# ── Directory extraction ─────────────────────────────────────────


class TestExtractDir:
    def test_path_keyword(self):
        assert _extract_dir("路径是/2026OPENSTACK管理平台/一班") == "/2026OPENSTACK管理平台/一班"

    def test_path_with_space(self):
        # _extract_dir captures raw path; _clean_chinese_path is called separately
        raw = _extract_dir("路径是这个/2026OPENSTACK管 理平台/一班")
        assert raw.startswith("/2026OPENSTACK")
        cleaned = _clean_chinese_path(raw)
        assert "管理" in cleaned

    def test_dir_keyword(self):
        assert _extract_dir("目录 /some/path") == "/some/path"

    def test_no_dir(self):
        assert _extract_dir("没有路径信息") == ""


# ── Student ID detection ─────────────────────────────────────────


class TestIsStudentIdInput:
    def test_pure_number(self):
        assert _is_student_id_input("2340231121") is True

    def test_chinese_name(self):
        assert _is_student_id_input("郭润炜") is True

    def test_number_and_name(self):
        assert _is_student_id_input("2340231121 郭润炜") is True

    def test_sentence(self):
        assert _is_student_id_input("帮我查一下作业交了没") is False

    def test_cancel(self):
        assert _is_student_id_input("取消") is False


# ── FTP intent detection ─────────────────────────────────────────


class TestIsFtpScanRequest:
    def test_full_request(self):
        text = "帮我查一下我的作业交了没 host172.16.3.242 用户名密码都是upload_2160 路径是/2026OPENSTACK管理平台/一班"
        assert is_ftp_scan_request(text) is True

    def test_ftp_keyword_with_ip(self):
        assert is_ftp_scan_request("FTP 172.16.3.242 查作业") is True

    def test_not_ftp_request(self):
        assert is_ftp_scan_request("今天天气怎么样") is False

    def test_keyword_only(self):
        # keyword alone without fields should not trigger
        assert is_ftp_scan_request("帮我查作业") is False


# ── Full parsing ─────────────────────────────────────────────────


class TestParseFtpRequest:
    def test_full_input(self):
        text = "帮我查一下我的作业交了没 host172.16.3.242 用户名密码都是upload_2160 路径是/2026OPENSTACK管理平台/一班"
        task = parse_ftp_request(text)
        assert task is not None
        assert task.host == "172.16.3.242"
        assert task.username == "upload_2160"
        assert task.password == "upload_2160"
        assert task.base_dir == "/2026OPENSTACK管理平台/一班"
        assert task.submitter_keyword == ""

    def test_chinese_path_cleaned(self):
        text = "FTP查作业 host172.16.3.242 用户名密码都是upload_2160 路径是/2026OPENSTACK管 理平台/一班"
        task = parse_ftp_request(text)
        assert task is not None
        assert "管 理" not in task.base_dir
        assert "管理" in task.base_dir

    def test_not_ftp_request(self):
        assert parse_ftp_request("今天吃什么") is None

    def test_incomplete(self):
        # Only host, no user/pass
        text = "FTP host172.16.3.242 查作业"
        task = parse_ftp_request(text)
        assert task is None  # not enough info


# ── Pending task ─────────────────────────────────────────────────


class TestPendingFtpTask:
    def test_not_complete(self):
        task = PendingFtpTask(host="172.16.3.242", username="u", password="p")
        assert task.is_complete() is False
        assert "base_dir" in task.missing_fields()
        assert "学号或姓名" in task.missing_fields()

    def test_complete(self):
        task = PendingFtpTask(
            host="172.16.3.242", username="u", password="p",
            base_dir="/test", submitter_keyword="123",
        )
        assert task.is_complete() is True
        assert task.missing_fields() == []

    def test_debug_dict_masks_password(self):
        task = PendingFtpTask(password="secret123")
        d = task.to_debug_dict()
        assert d["password"] == "******"
        assert "secret123" not in str(d)


# ── Cancel command ───────────────────────────────────────────────


class TestCancelCommand:
    def test_cancel(self):
        assert is_cancel_command("取消") is True
        assert is_cancel_command("算了") is True
        assert is_cancel_command("不查了") is True

    def test_not_cancel(self):
        assert is_cancel_command("2340231121") is False
        assert is_cancel_command("帮我查作业") is False


# ── Fill student keyword ─────────────────────────────────────────


class TestFillStudentKeyword:
    def test_fill(self):
        task = PendingFtpTask(host="1.2.3.4", username="u", password="p", base_dir="/t")
        filled = fill_student_keyword(task, "2340231121")
        assert filled.submitter_keyword == "2340231121"
        assert filled.is_complete() is True
