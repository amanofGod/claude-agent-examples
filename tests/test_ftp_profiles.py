"""Tests for agent.ftp_profiles — FtpProfileManager."""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from agent.ftp_profiles import FtpProfileManager, _mask_password


# ── Helpers ───────────────────────────────────────────────────────


@pytest.fixture
def pm(tmp_path):
    """Create a FtpProfileManager with a temp config file."""
    config_path = tmp_path / "profiles.json"
    return FtpProfileManager(config_path=config_path)


def _setup_full_profile(pm: FtpProfileManager):
    """Set up a complete server → account → course chain."""
    pm.add_server("school-ftp", "172.16.3.242", 21, "gbk")
    pm.add_account("upload_2728", "school-ftp", "upload_2728", password_env="FTP_PASSWORD")
    pm.add_course(
        "cloud-2728",
        subject="云服务企业解决方案2班",
        account="upload_2728",
        base_path="/云服务企业解决方案2班",
        aliases=["云服务", "云企业", "2班"],
        student_keywords=["郭润炜", "2340231121"],
        expected_assignments=["第1周", "第2周", "第3周"],
    )


# ── _mask_password ────────────────────────────────────────────────


class TestMaskPassword:
    def test_masks_password_field(self):
        text = '{"password": "secret123", "host": "ftp.test"}'
        result = _mask_password(text)
        assert "secret123" not in result
        assert "***" in result

    def test_masks_password_in_json(self):
        text = 'password=upload_2728'
        result = _mask_password(text)
        assert "upload_2728" not in result or "password" not in result.split("=")[0]


# ── Persistence ───────────────────────────────────────────────────


class TestPersistence:
    def test_save_and_load(self, pm):
        pm.add_server("test-srv", "ftp.test", 21, "utf-8")
        # Create new manager from same file
        pm2 = FtpProfileManager(config_path=pm.config_path)
        assert pm2.get_server("test-srv") is not None
        assert pm2.get_server("test-srv")["host"] == "ftp.test"

    def test_load_missing_file(self, tmp_path):
        pm = FtpProfileManager(config_path=tmp_path / "nonexistent.json")
        assert pm.servers == {}

    def test_load_corrupt_file(self, tmp_path):
        bad_file = tmp_path / "bad.json"
        bad_file.write_text("not json!!!", encoding="utf-8")
        pm = FtpProfileManager(config_path=bad_file)
        assert pm.servers == {}


# ── Server CRUD ───────────────────────────────────────────────────


class TestServerCRUD:
    def test_add_and_get(self, pm):
        pm.add_server("srv1", "ftp.test", 21, "gbk")
        srv = pm.get_server("srv1")
        assert srv["host"] == "ftp.test"
        assert srv["port"] == 21
        assert srv["encoding"] == "gbk"

    def test_delete(self, pm):
        pm.add_server("srv1", "ftp.test")
        assert pm.delete_server("srv1") == "已删除服务器 'srv1'"
        assert pm.get_server("srv1") is None

    def test_delete_nonexistent(self, pm):
        assert "不存在" in pm.delete_server("nope")

    def test_delete_with_account_reference(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1")
        result = pm.delete_server("srv1")
        assert "Error" in result
        assert "acc1" in result

    def test_list_empty(self, pm):
        assert "暂无" in pm.list_servers()

    def test_list(self, pm):
        pm.add_server("srv1", "ftp.test")
        result = pm.list_servers()
        assert "srv1" in result
        assert "ftp.test" in result


# ── Account CRUD ──────────────────────────────────────────────────


class TestAccountCRUD:
    def test_add_with_password_env(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1", password_env="MY_PWD")
        acc = pm.get_account("acc1")
        assert acc["password_env"] == "MY_PWD"
        assert "password" not in acc

    def test_add_with_password(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1", password="secret")
        acc = pm.get_account("acc1")
        assert acc["password"] == "secret"

    def test_add_server_not_found(self, pm):
        result = pm.add_account("acc1", "nonexistent", "user1")
        assert "Error" in result

    def test_delete(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1")
        assert pm.delete_account("acc1") == "已删除账号 'acc1'"

    def test_delete_with_course_reference(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1")
        pm.add_course("crs1", subject="Test", account="acc1", base_path="/test")
        result = pm.delete_account("acc1")
        assert "Error" in result
        assert "crs1" in result

    def test_list_empty(self, pm):
        assert "暂无" in pm.list_accounts()


# ── Password Resolution ───────────────────────────────────────────


class TestPasswordResolution:
    def test_password_env_takes_priority(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1", password="stored", password_env="TEST_FTP_PWD")
        with patch.dict(os.environ, {"TEST_FTP_PWD": "from_env"}):
            assert pm.resolve_password(pm.get_account("acc1")) == "from_env"

    def test_fallback_to_stored_password(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1", password="stored", password_env="NONEXISTENT_KEY")
        with patch.dict(os.environ, {}, clear=True):
            assert pm.resolve_password(pm.get_account("acc1")) == "stored"

    def test_no_password(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1")
        assert pm.resolve_password(pm.get_account("acc1")) == ""


# ── Course CRUD ───────────────────────────────────────────────────


class TestCourseCRUD:
    def test_add_and_get(self, pm):
        _setup_full_profile(pm)
        crs = pm.get_course("cloud-2728")
        assert crs["subject"] == "云服务企业解决方案2班"
        assert crs["base_path"] == "/云服务企业解决方案2班"
        assert "云服务" in crs["aliases"]

    def test_add_account_not_found(self, pm):
        result = pm.add_course("crs1", subject="Test", account="nonexistent", base_path="/test")
        assert "Error" in result

    def test_delete(self, pm):
        _setup_full_profile(pm)
        assert pm.delete_course("cloud-2728") == "已删除课程 'cloud-2728'"
        assert pm.get_course("cloud-2728") is None

    def test_list_empty(self, pm):
        assert "暂无" in pm.list_courses()

    def test_show(self, pm):
        _setup_full_profile(pm)
        result = pm.show_course("cloud-2728")
        assert "云服务企业解决方案2班" in result
        assert "/云服务企业解决方案2班" in result
        assert "upload_2728" in result

    def test_show_by_alias(self, pm):
        _setup_full_profile(pm)
        result = pm.show_course("云服务")
        assert "云服务企业解决方案2班" in result


# ── resolve_course ────────────────────────────────────────────────


class TestResolveCourse:
    def test_exact_key(self, pm):
        _setup_full_profile(pm)
        crs = pm.resolve_course("cloud-2728")
        assert crs is not None

    def test_by_subject(self, pm):
        _setup_full_profile(pm)
        crs = pm.resolve_course("云服务企业解决方案2班")
        assert crs is not None

    def test_by_alias(self, pm):
        _setup_full_profile(pm)
        crs = pm.resolve_course("云服务")
        assert crs is not None

    def test_by_substring(self, pm):
        _setup_full_profile(pm)
        crs = pm.resolve_course("云企业")
        assert crs is not None

    def test_not_found(self, pm):
        _setup_full_profile(pm)
        assert pm.resolve_course("不存在的课") is None


# ── resolve_connection ────────────────────────────────────────────


class TestResolveConnection:
    def test_full_chain(self, pm):
        _setup_full_profile(pm)
        with patch.dict(os.environ, {"FTP_PASSWORD": "test_pwd"}):
            result = pm.resolve_connection("云服务")
        assert isinstance(result, dict)
        assert result["host"] == "172.16.3.242"
        assert result["port"] == 21
        assert result["encoding"] == "gbk"
        assert result["user"] == "upload_2728"
        assert result["password"] == "test_pwd"
        assert result["base_path"] == "/云服务企业解决方案2班"

    def test_course_not_found(self, pm):
        result = pm.resolve_connection("不存在")
        assert isinstance(result, str)
        assert "Error" in result

    def test_no_password(self, pm):
        _setup_full_profile(pm)
        with patch.dict(os.environ, {}, clear=True):
            result = pm.resolve_connection("cloud-2728")
        assert isinstance(result, str)
        assert "密码" in result


# ── expected_assignments ──────────────────────────────────────────


class TestExpectedAssignments:
    def test_stored(self, pm):
        _setup_full_profile(pm)
        crs = pm.get_course("cloud-2728")
        assert len(crs["expected_assignments"]) == 3
        assert "第1周" in crs["expected_assignments"]

    def test_empty_by_default(self, pm):
        pm.add_server("srv1", "ftp.test")
        pm.add_account("acc1", "srv1", "user1")
        pm.add_course("crs1", subject="Test", account="acc1", base_path="/test")
        crs = pm.get_course("crs1")
        assert crs["expected_assignments"] == []
