"""开机自启模块与编排测试（utils/autostart.py，application.autostart 落地）。

分三层（对应 test_credentials / test_credentials_platform_guard / 
test_main_window_password_store 的既有模式）：
1. 命令构建与状态机：Windows 主进程内 monkeypatch 底层注册表三函数
   （_write_run_value / _delete_run_value / _read_run_value），绝不碰真实注册表；
2. 平台守卫：干净子进程伪造 sys.platform 后从零 import 整条链，
   结果以 JSON 回传（与 credentials 守卫测试同机制，不用 reload 防类对象错位）；
3. MainWindow 编排：_sync_autostart 照密码持久化测试绕过 __init__ 注入，
   monkeypatch 打在 ui.main_window 的导入名上。

真实注册表的端到端写入/读回/清除由实机验证脚本覆盖（不入测试套件，
避免测试环境写 HKCU）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import utils.autostart as autostart

PROJECT_ROOT = Path(__file__).resolve().parents[1]

pytest.importorskip("PySide6")

from ui.main_window import MainWindow  # noqa: E402
from utils.autostart import APP_RUN_NAME, AutostartError  # noqa: E402


# ---------------------------------------------------------------------------
# 1. 启动命令构建（frozen / dev 两种形态）
# ---------------------------------------------------------------------------

class TestStartupCommand:
    def test_frozen_registers_quoted_exe_path(self, monkeypatch, tmp_path):
        """打包形态：注册值就是带引号的 exe 完整路径（含空格也安全）。"""
        exe = tmp_path / "FancySS Controller.exe"
        exe.write_bytes(b"")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(exe))
        assert autostart._startup_command() == f'"{exe}"'

    def test_dev_command_uses_python_and_main(self, monkeypatch, tmp_path):
        """开发形态（无 pythonw）："<python>" "<项目根>/main.py"。"""
        python = tmp_path / "python.exe"
        python.write_bytes(b"")
        monkeypatch.delattr(sys, "frozen", raising=False)  # 防御真实环境存在 frozen 属性
        monkeypatch.setattr(sys, "executable", str(python))
        assert autostart._startup_command() == f'"{python}" "{PROJECT_ROOT / "main.py"}"'

    def test_dev_command_prefers_pythonw(self, monkeypatch, tmp_path):
        """开发形态（pythonw 同目录存在）：优先无控制台窗口的 pythonw。"""
        (tmp_path / "python.exe").write_bytes(b"")
        pythonw = tmp_path / "pythonw.exe"
        pythonw.write_bytes(b"")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
        assert autostart._startup_command() == f'"{pythonw}" "{PROJECT_ROOT / "main.py"}"'


# ---------------------------------------------------------------------------
# 2. 状态机（enable / disable / 查询；底层注册表全部打桩）
# ---------------------------------------------------------------------------

class TestEnableDisableQuery:
    def test_enable_writes_run_value(self, monkeypatch):
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(autostart, "_write_run_value", lambda n, c: calls.append((n, c)))
        autostart.enable_autostart()
        assert len(calls) == 1
        name, command = calls[0]
        assert name == APP_RUN_NAME
        assert command.startswith('"') and command.endswith('"')  # 带引号防空格路径

    def test_enable_wraps_registry_error(self, monkeypatch):
        def fail(*args, **kwargs):
            raise PermissionError("拒绝访问")

        monkeypatch.setattr(autostart, "_write_run_value", fail)
        with pytest.raises(AutostartError, match="注册表写入失败"):
            autostart.enable_autostart()

    def test_disable_deletes_run_value(self, monkeypatch):
        calls: list[str] = []
        monkeypatch.setattr(autostart, "_delete_run_value", lambda n: calls.append(n))
        autostart.disable_autostart()
        assert calls == [APP_RUN_NAME]

    def test_disable_missing_value_is_silent_noop(self, monkeypatch):
        def missing(*args, **kwargs):
            raise FileNotFoundError("value not found")

        monkeypatch.setattr(autostart, "_delete_run_value", missing)
        autostart.disable_autostart()  # 幂等：未注册时静默成功

    def test_disable_wraps_registry_error(self, monkeypatch):
        def fail(*args, **kwargs):
            raise OSError("注册表损坏")

        monkeypatch.setattr(autostart, "_delete_run_value", fail)
        with pytest.raises(AutostartError, match="注册表删除失败"):
            autostart.disable_autostart()

    def test_is_enabled_by_value_presence(self, monkeypatch):
        monkeypatch.setattr(autostart, "_read_run_value", lambda n: '"C:\\app\\app.exe"')
        assert autostart.is_autostart_enabled() is True
        monkeypatch.setattr(autostart, "_read_run_value", lambda n: None)
        assert autostart.is_autostart_enabled() is False
        # 注：读注册表异常的降级（OSError → 按 None 处理）在 _read_run_value
        # 真实实现的 winreg 层完成，打桩无法覆盖，由实机端到端验证兜底。

    def test_unsupported_platform_behavior(self, monkeypatch):
        """平台旗标关闭（等价非 Windows）：enable 抛错、disable 静默、查询 False。"""
        monkeypatch.setattr(autostart, "AUTOSTART_SUPPORTED", False)
        monkeypatch.setattr(autostart, "_write_run_value", lambda *a: pytest.fail("不应触达注册表"))
        monkeypatch.setattr(autostart, "_delete_run_value", lambda *a: pytest.fail("不应触达注册表"))
        monkeypatch.setattr(autostart, "_read_run_value", lambda *a: pytest.fail("不应触达注册表"))
        with pytest.raises(AutostartError, match="暂不支持开机自启"):
            autostart.enable_autostart()
        autostart.disable_autostart()  # 静默成功
        assert autostart.is_autostart_enabled() is False  # 平台守卫下底层从未被调用


# ---------------------------------------------------------------------------
# 3. 平台守卫探针（干净子进程伪造非 Windows 平台，防 import 链回归）
# ---------------------------------------------------------------------------

_PROBE = r"""
import json, sys

sys.platform = "darwin"  # noqa: E401 伪造非 Windows（须先于业务模块 import）

import utils.autostart as a  # 守卫失效时（顶层 import winreg）这里直接崩
result = {"importable": True, "supported": a.AUTOSTART_SUPPORTED}

try:
    a.enable_autostart()
    result["enable_error"] = ""
except a.AutostartError as e:
    result["enable_error"] = str(e)

try:
    a.disable_autostart()
    result["disable_silent"] = True
except Exception:
    result["disable_silent"] = False

result["is_enabled_false"] = a.is_autostart_enabled() is False

import ui.main_window  # noqa: F401  整条 import 链不崩（macOS 打包硬前提）
result["main_window_importable"] = True

print(json.dumps(result))
"""


def _run_probe() -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=120,
        env={"PYTHONIOENCODING": "utf-8", **__import__("os").environ},
    )
    assert proc.returncode == 0, (
        f"子进程在伪造非 Windows 平台时崩溃（平台守卫失效）：\n"
        f"returncode={proc.returncode}\n{proc.stderr[-3000:]}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestNonWindowsGuard:
    def test_guard_behavior_on_darwin(self):
        """非 Windows：模块可导入、旗标关闭、enable 抛错、disable 静默、查询 False。"""
        result = _run_probe()
        assert result["importable"] is True
        assert result["supported"] is False
        assert "暂不支持开机自启" in result["enable_error"]
        assert result["disable_silent"] is True
        assert result["is_enabled_false"] is True

    def test_main_window_import_chain_survives(self):
        """非 Windows：ui.main_window 整条 import 链（含 autostart）不崩。"""
        result = _run_probe()
        assert result["main_window_importable"] is True


class TestPlatformFlagConsistency:
    def test_flag_matches_actual_platform(self):
        """主进程自洽断言：Windows=True / 非 Windows=False（不 reload，零污染）。"""
        assert autostart.AUTOSTART_SUPPORTED is (sys.platform == "win32")


# ---------------------------------------------------------------------------
# 4. MainWindow 编排（_sync_autostart；绕过 __init__，同密码持久化测试模式）
# ---------------------------------------------------------------------------

def _window() -> MainWindow:
    return MainWindow.__new__(MainWindow)


class TestSyncAutostart:
    def test_enabled_calls_enable_and_returns_empty(self, monkeypatch):
        calls: list[str] = []
        monkeypatch.setattr("ui.main_window.enable_autostart", lambda: calls.append("enable"))
        monkeypatch.setattr("ui.main_window.disable_autostart", lambda: calls.append("disable"))
        assert _window()._sync_autostart(True) == ""
        assert calls == ["enable"]

    def test_disabled_calls_disable_and_returns_empty(self, monkeypatch):
        calls: list[str] = []
        monkeypatch.setattr("ui.main_window.enable_autostart", lambda: calls.append("enable"))
        monkeypatch.setattr("ui.main_window.disable_autostart", lambda: calls.append("disable"))
        assert _window()._sync_autostart(False) == ""
        assert calls == ["disable"]

    def test_failure_degrades_to_notice_not_raise(self, monkeypatch):
        """注册表操作失败：降级为提示文案（不抛异常、不阻断保存流程）。"""

        def fail():
            raise AutostartError("当前平台暂不支持开机自启")

        monkeypatch.setattr("ui.main_window.enable_autostart", fail)
        notice = _window()._sync_autostart(True)
        assert "开机自启设置失败" in notice
        assert "暂不支持开机自启" in notice
