"""utils/elevation.py 单测：提权判定、逃生阀、重启参数与退出分支（全部 mock，不弹真实 UAC）。"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

import utils.elevation as elev


class TestShouldElevate:
    def test_truth_table(self):
        assert elev.should_elevate(no_elevate=False, admin=False) is True
        assert elev.should_elevate(no_elevate=False, admin=True) is False
        assert elev.should_elevate(no_elevate=True, admin=False) is False
        assert elev.should_elevate(no_elevate=True, admin=True) is False


class TestNoElevateEnv:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1", True),
            ("true", True),
            ("TRUE", True),
            (" yes ", True),
            ("On", True),
            ("0", False),
            ("", False),
            ("no", False),
            ("false", False),
        ],
    )
    def test_values(self, monkeypatch, raw, expected):
        monkeypatch.setenv(elev.ESCAPE_ENV_VAR, raw)
        assert elev.no_elevate_requested() is expected

    def test_unset(self, monkeypatch):
        monkeypatch.delenv(elev.ESCAPE_ENV_VAR, raising=False)
        assert elev.no_elevate_requested() is False


class FakeShellExecute:
    """记录 ShellExecuteW 调用并返回可注入的返回码。"""

    def __init__(self, return_code: int = 42):
        self.return_code = return_code
        self.calls: list[tuple] = []

    def ShellExecuteW(self, hwnd, verb, file, params, dir_, show):
        self.calls.append((hwnd, verb, file, params, dir_, show))
        return self.return_code


class TestRelaunchAsAdmin:
    def test_windows_success_passes_verbatim(self, monkeypatch):
        fake = FakeShellExecute(return_code=42)
        monkeypatch.setattr(elev.sys, "platform", "win32")
        monkeypatch.setattr(elev.ctypes, "windll", SimpleNamespace(shell32=fake), raising=False)

        argv = ["C:\\app\\FancySS-Controller.exe", "--screenshot", "D:\\shots"]
        assert elev.relaunch_as_admin(argv) is True
        assert len(fake.calls) == 1
        _hwnd, verb, file, params, _dir, show = fake.calls[0]
        assert verb == "runas"
        assert file == "C:\\app\\FancySS-Controller.exe"
        assert params == "--screenshot D:\\shots"  # 无空格参数 list2cmdline 不加引号
        assert show == elev._SW_SHOWNORMAL
        assert _dir is None

    def test_windows_failure_below_threshold(self, monkeypatch):
        fake = FakeShellExecute(return_code=5)  # 常规错误码（含用户取消 UAC 的 49）
        monkeypatch.setattr(elev.sys, "platform", "win32")
        monkeypatch.setattr(elev.ctypes, "windll", SimpleNamespace(shell32=fake), raising=False)
        assert elev.relaunch_as_admin(["exe", "arg"]) is False

    def test_non_windows_returns_false(self, monkeypatch):
        monkeypatch.setattr(elev.sys, "platform", "darwin")
        assert elev.relaunch_as_admin(["exe"]) is False

    def test_ctypes_error_returns_false(self, monkeypatch):
        class Exploding:
            @property
            def shell32(self):
                raise OSError("no windll")

        monkeypatch.setattr(elev.sys, "platform", "win32")
        monkeypatch.setattr(elev.ctypes, "windll", Exploding(), raising=False)
        assert elev.relaunch_as_admin(["exe"]) is False


class TestEnsureAdminOrExit:
    def test_already_admin_noop(self, monkeypatch):
        monkeypatch.setattr(elev, "is_admin", lambda: True)
        monkeypatch.setattr(elev, "relaunch_as_admin", lambda argv: pytest.fail("不应重启"))
        elev.ensure_admin_or_exit(["exe"])  # 不抛 SystemExit 即通过

    def test_escape_valve_noop(self, monkeypatch):
        monkeypatch.setattr(elev, "is_admin", lambda: False)
        monkeypatch.setattr(elev, "relaunch_as_admin", lambda argv: pytest.fail("不应重启"))
        monkeypatch.setenv(elev.ESCAPE_ENV_VAR, "1")
        elev.ensure_admin_or_exit(["exe"])

    def test_success_exits_zero(self, monkeypatch):
        monkeypatch.setattr(elev, "is_admin", lambda: False)
        monkeypatch.setattr(elev, "relaunch_as_admin", lambda argv: True)
        with pytest.raises(SystemExit) as excinfo:
            elev.ensure_admin_or_exit(["exe", "--screenshot", "dir"])
        assert excinfo.value.code == 0

    def test_failure_exits_one_with_message(self, monkeypatch, capsys):
        monkeypatch.setattr(elev, "is_admin", lambda: False)
        monkeypatch.setattr(elev, "relaunch_as_admin", lambda argv: False)
        with pytest.raises(SystemExit) as excinfo:
            elev.ensure_admin_or_exit(["exe"])
        assert excinfo.value.code == 1
        assert "管理员" in capsys.readouterr().err


class TestIsAdmin:
    def test_non_windows_true(self, monkeypatch):
        monkeypatch.setattr(elev.sys, "platform", "darwin")
        assert elev.is_admin() is True

    @pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 平台可验证真实 API 调用")
    def test_windows_uses_shell32(self, monkeypatch):
        calls = {"n": 0}

        class FakeWindll:
            class shell32:
                @staticmethod
                def IsUserAnAdmin():
                    calls["n"] += 1
                    return True

        monkeypatch.setattr(elev.ctypes, "windll", FakeWindll(), raising=False)
        assert elev.is_admin() is True
        assert calls["n"] == 1
