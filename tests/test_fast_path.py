"""Tests for agent.fast_path — FTP fast path router."""
from __future__ import annotations

import pytest

from agent.fast_path import (
    FtpScanParams,
    parse_full_params,
    resolve_named_config,
    is_short_ftp_query,
    is_student_id_input,
    is_cancel,
    _clean_path,
    _extract_host,
    _extract_user_pass,
    _extract_dir,
)


# ── Chinese path cleaner ─────────────────────────────────────────


class TestCleanPath:
    def test_remove_space_between_chinese(self):
        assert _clean_path("管 理平台") == "管理平台"

    def test_multiple_spaces(self):
        assert _clean_path("管 理 平 台") == "管理平台"

    def test_english_unchanged(self):
        assert _clean_path("New York") == "New York"

    def test_mixed(self):
        assert _clean_path("/2026OPENSTACK管 理平台/一班") == "/2026OPENSTACK管理平台/一班"


# ── Host extraction ──────────────────────────────────────────────


class TestExtractHost:
    def test_bare_ip(self):
        assert _extract_host("host172.16.3.242") == "172.16.3.242"

    def test_host_prefix(self):
        assert _extract_host("host 172.16.3.242") == "172.16.3.242"

    def test_chinese_prefix(self):
        assert _extract_host("主机 172.16.3.242") == "172.16.3.242"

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

    def test_no_user(self):
        user, pwd = _extract_user_pass("帮我查一下作业")
        assert user == ""
        assert pwd == ""


# ── Directory extraction ─────────────────────────────────────────


class TestExtractDir:
    def test_path_keyword(self):
        assert _extract_dir("路径是/2026OPENSTACK管理平台/一班") == "/2026OPENSTACK管理平台/一班"

    def test_no_dir(self):
        assert _extract_dir("没有路径信息") == ""


# ── FtpScanParams ────────────────────────────────────────────────


class TestFtpScanParams:
    def test_not_complete(self):
        p = FtpScanParams(host="172.16.3.242", username="u", password="p")
        assert p.is_complete() is False
        assert "路径" in p.missing()
        assert "学号或姓名" in p.missing()

    def test_complete(self):
        p = FtpScanParams(
            host="172.16.3.242", username="u", password="p",
            base_dir="/test", submitter_keyword="123",
        )
        assert p.is_complete() is True
        assert p.missing() == []


# ── Full params parsing ─────────────────────────────────────────


class TestParseFullParams:
    def test_full_input(self):
        text = "帮我查一下我的作业交了没 host172.16.3.242 用户名密码都是upload_2160 路径是/2026OPENSTACK管理平台/一班 学号2340231121"
        params = parse_full_params(text)
        assert params is not None
        assert params.host == "172.16.3.242"
        assert params.username == "upload_2160"
        assert params.password == "upload_2160"
        assert params.base_dir == "/2026OPENSTACK管理平台/一班"
        assert params.submitter_keyword == "2340231121"

    def test_not_ftp_request(self):
        assert parse_full_params("今天吃什么") is None

    def test_no_user_returns_none(self):
        # host alone without user/password is not enough
        text = "FTP host172.16.3.242 查作业"
        params = parse_full_params(text)
        assert params is None  # need host + user/password

    def test_host_and_user_but_no_student(self):
        text = "查作业 host172.16.3.242 用户名upload_2160 密码upload_2160 路径/test"
        params = parse_full_params(text)
        assert params is not None
        assert params.is_complete() is False
        assert "学号或姓名" in params.missing()


# ── Short query detection ────────────────────────────────────────


class TestIsShortFtpQuery:
    def test_yes(self):
        assert is_short_ftp_query("帮我查一下我作业交了没") is True
        assert is_short_ftp_query("查作业") is True
        assert is_short_ftp_query("作业交齐了吗") is True

    def test_no(self):
        assert is_short_ftp_query("今天天气怎么样") is False


# ── Student ID detection ─────────────────────────────────────────


class TestIsStudentIdInput:
    def test_number(self):
        assert is_student_id_input("2340231121") is True

    def test_name(self):
        assert is_student_id_input("郭润炜") is True

    def test_cancel(self):
        assert is_student_id_input("取消") is False

    def test_sentence(self):
        assert is_student_id_input("帮我查作业") is False


# ── Cancel detection ─────────────────────────────────────────────


class TestIsCancel:
    def test_cancel(self):
        assert is_cancel("取消") is True
        assert is_cancel("算了") is True

    def test_not_cancel(self):
        assert is_cancel("2340231121") is False
