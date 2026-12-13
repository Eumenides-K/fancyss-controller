"""MainWindow 密码持久化编排测试（AC014 修订版：「记住密码」）。

覆盖两个编排方法（不构造完整主窗口，绕过 __init__ 注入依赖）：
- _sync_stored_password：按开关写入/保留/清除 DPAPI 凭据（纯逻辑 + 文件效果）；
- _load_stored_password：启动加载凭据并注入 service / 设置页提示。

需要 QApplication（SettingsPage 为 QWidget）；凭据文件重定向到 tmp_path。
"""

import sys
from pathlib import Path
from unittest import mock

import pytest

from app.config import AppConfig
from app.state import AppState
from services.connection_service import ConnectionService
from ui.main_window import MainWindow

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from utils import credentials as cred  # noqa: E402
from utils.paths import credentials_path  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI 仅 Windows 可用"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_password_config(remember: bool) -> AppConfig:
    config = AppConfig()
    config.ssh.auth_method = "password"
    config.ssh.remember_password = remember
    return config


@pytest.fixture()
def cred_file(tmp_path: Path, monkeypatch):
    """凭据文件重定向到 tmp_path，隔离开发态真实凭据。"""
    path = tmp_path / "credentials.dat"
    monkeypatch.setattr("ui.main_window.credentials_path", lambda: path)
    return path


class _FakeSettingsPage:
    """SettingsPage 替身：仅记录 set_remembered_password 调用。"""

    def __init__(self) -> None:
        self.remembered_calls: list[bool] = []

    def set_remembered_password(self, remembered: bool) -> None:
        self.remembered_calls.append(remembered)


class TestSyncStoredPassword:
    def _window(self) -> MainWindow:
        win = MainWindow.__new__(MainWindow)
        return win

    def test_remember_with_new_password_saves(self, cred_file):
        win = self._window()
        config = _make_password_config(remember=True)
        notice = win._sync_stored_password(config, entered_password="pw-new")
        assert "已加密保存" in notice
        # 存储目标跟随配置的 router.host，不依赖默认值
        assert cred.load_stored_password(cred_file, config.router.host, config.router.username) == "pw-new"

    def test_remember_without_input_keeps_existing(self, cred_file):
        win = self._window()
        cred.save_stored_password(cred_file, "192.168.5.2", "admin", "existing")
        config = _make_password_config(remember=True)
        notice = win._sync_stored_password(config, entered_password="")
        assert notice == ""  # 不产生提示
        assert cred.load_stored_password(cred_file, "192.168.5.2", "admin") == "existing"

    def test_remember_off_clears_existing(self, cred_file):
        win = self._window()
        cred.save_stored_password(cred_file, "192.168.5.2", "admin", "old")
        config = _make_password_config(remember=False)
        win._sync_stored_password(config, entered_password="whatever")
        assert not cred.stored_password_exists(cred_file)

    def test_key_auth_clears_existing(self, cred_file):
        win = self._window()
        cred.save_stored_password(cred_file, "192.168.5.2", "admin", "old")
        config = AppConfig()
        config.ssh.auth_method = "key"
        config.ssh.remember_password = False
        win._sync_stored_password(config, entered_password="")
        assert not cred.stored_password_exists(cred_file)

    def test_noop_when_nothing_to_clear(self, cred_file):
        win = self._window()
        config = _make_password_config(remember=False)
        notice = win._sync_stored_password(config, entered_password="")
        assert notice == ""
        assert not cred.stored_password_exists(cred_file)

    def test_save_failure_degrades_to_notice(self, cred_file, monkeypatch):
        win = self._window()
        config = _make_password_config(remember=True)

        def fail(*args, **kwargs):
            raise cred.CredentialError("DPAPI 不可用")

        monkeypatch.setattr("ui.main_window.save_stored_password", fail)
        notice = win._sync_stored_password(config, entered_password="pw")
        assert "失败" in notice  # 降级为提示，不抛异常
        assert not cred.stored_password_exists(cred_file)


class TestLoadStoredPassword:
    def _window(self, config: AppConfig) -> MainWindow:
        win = MainWindow.__new__(MainWindow)
        win.state = AppState(config)
        win.service = ConnectionService(config)
        win.settings_page = _FakeSettingsPage()
        win._session_password = ""
        return win

    def test_loads_when_enabled(self, cred_file, qapp):
        config = _make_password_config(remember=True)
        cred.save_stored_password(
            cred_file, config.router.host, config.router.username, "stored-pw"
        )
        win = self._window(config)
        win._load_stored_password()
        assert win._session_password == "stored-pw"
        assert win.service.has_password is True
        assert win.settings_page.remembered_calls == [True]

    def test_skips_when_disabled(self, cred_file, qapp):
        config = _make_password_config(remember=False)
        cred.save_stored_password(
            cred_file, config.router.host, config.router.username, "stored-pw"
        )
        win = self._window(config)
        win._load_stored_password()
        assert win._session_password == ""
        assert win.service.has_password is False

    def test_skips_when_key_auth(self, cred_file, qapp):
        config = AppConfig()
        config.ssh.auth_method = "key"
        config.ssh.remember_password = True  # 开关残留为 true 也无效
        cred.save_stored_password(
            cred_file, config.router.host, config.router.username, "stored-pw"
        )
        win = self._window(config)
        win._load_stored_password()
        assert win._session_password == ""

    def test_no_file_leaves_empty(self, cred_file, qapp):
        config = _make_password_config(remember=True)
        win = self._window(config)
        win._load_stored_password()
        assert win._session_password == ""
        assert win.settings_page.remembered_calls == [False]

    def test_undecryptable_file_degrades(self, cred_file, qapp):
        """目标不匹配（host 改变）→ 视为失效，静默降级。"""
        config = _make_password_config(remember=True)
        config.router.host = "10.9.9.9"
        cred.save_stored_password(cred_file, "192.168.5.2", "admin", "stored-pw")
        win = self._window(config)
        win._load_stored_password()
        assert win._session_password == ""
        assert win.service.has_password is False

    def test_crash_in_loader_is_contained(self, cred_file, qapp, monkeypatch):
        """loader 抛非预期异常时兜底捕获，不阻断启动。"""
        config = _make_password_config(remember=True)

        def boom(*args, **kwargs):
            raise RuntimeError("unexpected")

        monkeypatch.setattr("ui.main_window.load_stored_password", boom)
        win = self._window(config)
        win._load_stored_password()  # 不应抛出
        assert win._session_password == ""

    def test_save_then_reload_roundtrip(self, cred_file, qapp):
        """端到端链路：保存设置落盘 → 模拟重启加载，密码一致。"""
        config = _make_password_config(remember=True)
        # 第一次运行：保存设置（用户输入新密码）
        saver = MainWindow.__new__(MainWindow)
        saver._sync_stored_password(config, entered_password="router-P@ss")
        assert cred.stored_password_exists(cred_file)

        # 模拟重启：新窗口从凭据文件加载
        reloader = self._window(_make_password_config(remember=True))
        reloader._load_stored_password()
        assert reloader._session_password == "router-P@ss"
        assert reloader.service.has_password is True
        assert reloader.settings_page.remembered_calls == [True]

        # 关闭记住密码保存 → 凭据清除 → 再次重启不再自动填入
        off_config = _make_password_config(remember=False)
        saver._sync_stored_password(off_config, entered_password="")
        assert not cred.stored_password_exists(cred_file)
        again = self._window(_make_password_config(remember=True))
        again._load_stored_password()
        assert again._session_password == ""
