"""首次使用引导卡测试：仪表盘引导卡显示/隐藏与 MainWindow 接线。

覆盖：
- DashboardPage.set_guide_visible / set_guide_note（含按钮与信号）；
- MainWindow._update_guide：字段任一为空 → 显示；连接成功 → 隐藏；
  连接中/尚未发起 → 不闪现；密码认证需「记住密码」开启；密钥认证连接失败提示。
MainWindow 绕过 __init__ 注入依赖（同 test_main_window_password_store 模式）；
页面构造需要 QApplication。
"""

import sys
from pathlib import Path

import pytest

from app.config import AppConfig
from app.state import AppState, ConnectionState
from services.connection_service import ConnectionService
from ui.main_window import MainWindow

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.dashboard_page import DashboardPage  # noqa: E402

from utils import credentials as cred  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def cred_file(tmp_path: Path, monkeypatch):
    """凭据文件重定向到 tmp_path，隔离开发态真实凭据。"""
    path = tmp_path / "credentials.dat"
    monkeypatch.setattr("ui.main_window.credentials_path", lambda: path)
    return path


class _FakeDashboard:
    """DashboardPage 替身：记录引导卡调用。"""

    def __init__(self) -> None:
        self.visible_calls: list[bool] = []
        self.notes: list[str] = []

    def set_guide_visible(self, visible: bool) -> None:
        self.visible_calls.append(visible)

    def set_guide_note(self, note: str) -> None:
        self.notes.append(note)


class TestDashboardGuideCard:
    def _page(self, qapp) -> DashboardPage:
        return DashboardPage()

    def test_hidden_by_default(self, qapp):
        page = self._page(qapp)
        assert page._guide_card.isHidden()

    def test_toggle_visible(self, qapp):
        page = self._page(qapp)
        page.set_guide_visible(True)
        assert not page._guide_card.isHidden()
        page.set_guide_visible(False)
        assert page._guide_card.isHidden()

    def test_note_shown_only_when_nonempty(self, qapp):
        page = self._page(qapp)
        page.set_guide_note("首次运行：已创建默认配置文件 …")
        assert page.guide_note.text() == "首次运行：已创建默认配置文件 …"
        assert not page.guide_note.isHidden()

        page.set_guide_note("")
        assert page.guide_note.isHidden()

    def test_goto_settings_signal_emitted(self, qapp):
        page = self._page(qapp)
        received = []
        page.guideGotoSettings.connect(lambda: received.append(True))
        page.guide_button.click()
        assert received == [True]


class TestMainWindowGuide:
    """展示条件（按指定规则）：字段任一为空 → 显示；连接成功 → 隐藏；
    连接中/尚未发起 → 不闪现；密码认证需记住密码开启，密钥认证需连接失败提示。"""

    def _window(self, config: AppConfig, qapp) -> MainWindow:
        win = MainWindow.__new__(MainWindow)
        win.state = AppState(config)
        win.service = ConnectionService(config)
        win.dashboard_page = _FakeDashboard()
        win._session_password = ""
        win._first_run_note = "首次运行：已创建默认配置文件 …"
        return win

    @staticmethod
    def _password_config(remember: bool = False, host: str = "192.168.50.1") -> AppConfig:
        config = AppConfig()
        config.ssh.auth_method = "password"
        config.ssh.remember_password = remember
        config.router.host = host
        return config

    @staticmethod
    def _key_config(host: str = "192.168.50.1") -> AppConfig:
        config = AppConfig()
        config.ssh.auth_method = "key"
        config.router.host = host
        return config

    # --- 密码认证 ---
    def test_shows_when_remember_off(self, cred_file, qapp):
        """密码认证 + 字段完整 + 未记住密码（连接失败后）→ 显示。"""
        win = self._window(self._password_config(remember=False), qapp)
        win.state.set_connection_state(ConnectionState.FAILED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]
        assert win.dashboard_page.notes == ["首次运行：已创建默认配置文件 …"]

    def test_hidden_after_connect_with_remember_off(self, cred_file, qapp):
        """首次登录场景：填入密码连接成功后（记住密码关闭）→ 引导卡隐藏。"""
        win = self._window(self._password_config(remember=False), qapp)
        win.state.set_connection_state(ConnectionState.CONNECTING)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]  # 连接中不闪现
        win.state.set_connection_state(ConnectionState.FAILED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False, True]
        win.state.set_connection_state(ConnectionState.CONNECTED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False, True, False]

    def test_hidden_when_remember_on(self, cred_file, qapp):
        """密码认证 + 记住密码开启 → 隐藏（配置完成）。"""
        win = self._window(self._password_config(remember=True), qapp)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]

    def test_shows_when_field_missing_with_remember_on(self, cred_file, qapp):
        """记住密码已开启但 IP 为空 → 字段缺失优先，仍显示。"""
        win = self._window(self._password_config(remember=True, host=""), qapp)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    def test_shows_when_username_missing(self, cred_file, qapp):
        win = self._window(self._password_config(remember=True), qapp)
        win.state.config.router.username = ""
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    def test_hidden_when_connected_with_remember_on(self, cred_file, qapp):
        win = self._window(self._password_config(remember=True), qapp)
        win.state.set_connection_state(ConnectionState.CONNECTED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]

    def test_shows_when_password_auth_failed_remember_off(self, cred_file, qapp):
        """密码认证 + 记住密码关闭 + 连接失败 → 显示（记住密码未开启需引导）。"""
        win = self._window(self._password_config(remember=False), qapp)
        win.state.set_connection_state(ConnectionState.FAILED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    # --- 密钥认证 ---
    def test_shows_when_cannot_connect(self, cred_file, qapp):
        """密钥认证 + 字段完整但连接失败 → 显示（无法连接需提示）。"""
        win = self._window(self._key_config(), qapp)
        win.state.set_connection_state(ConnectionState.FAILED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    def test_shows_when_timeout(self, cred_file, qapp):
        win = self._window(self._key_config(), qapp)
        win.state.set_connection_state(ConnectionState.TIMEOUT)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    def test_hidden_while_connecting(self, cred_file, qapp):
        """回归：密钥认证已配置好、重启连接中 → 不闪现提示。"""
        win = self._window(self._key_config(), qapp)
        win.state.set_connection_state(ConnectionState.CONNECTING)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]

    def test_hidden_before_startup_attempt(self, cred_file, qapp):
        win = self._window(self._key_config(), qapp)
        win.state.set_connection_state(ConnectionState.DISCONNECTED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]

    def test_hidden_when_connected_key_auth(self, cred_file, qapp):
        win = self._window(self._key_config(), qapp)
        win.state.set_connection_state(ConnectionState.CONNECTED)
        win._update_guide()
        assert win.dashboard_page.visible_calls == [False]

    def test_key_shows_when_port_missing(self, cred_file, qapp):
        win = self._window(self._key_config(), qapp)
        win.state.config.router.port = 0
        win._update_guide()
        assert win.dashboard_page.visible_calls == [True]

    def test_note_only_with_card(self, cred_file, qapp):
        """卡片隐藏时不再重放首运行备注。"""
        win = self._window(self._password_config(remember=True), qapp)
        win._update_guide()
        assert win.dashboard_page.notes == []
