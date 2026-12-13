"""页面进入自动同步测试（2026-12-02 需求）。

需求：
- 每次进入仪表盘：后台同步一次路由器状态；
- 每次进入节点管理：后台刷新一次节点列表与运行状态；
- 设置页不触发自动同步；
- 未连接 / FancySS 环境不可用 / 已有远程操作 / 批量测速进行中时静默跳过
  （由启动序列、操作回调或测速轮询负责写回最新状态）；
- 截图模式可关闭自动同步，保证画面稳定。

测试通过以假替身替换 MainWindow._on_refresh 统计触发次数，全程不触网。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.state import AppState, ConnectionState  # noqa: E402
from core.fancyss_adapter import FancyssEnv  # noqa: E402
from services.connection_service import ConnectionService  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_window(
    qapp,
    monkeypatch,
    connected: bool = True,
    env: FancyssEnv | None = None,
) -> tuple[MainWindow, AppState, list[int]]:
    """构造主窗口并截获 _on_refresh 调用次数（替代真实后台刷新）。"""
    config = AppConfig()
    state = AppState(config)
    service = ConnectionService(config)
    win = MainWindow(state, service)
    calls: list[int] = []
    monkeypatch.setattr(win, "_on_refresh", lambda: calls.append(1))
    if connected:
        state.set_connection_state(ConnectionState.CONNECTED)
    if env is not None:
        state.set_env(env)
    return win, state, calls


def _supported_env() -> FancyssEnv:
    return FancyssEnv(
        version="3.5.30",
        schema="2",
        product="TUF-BE3600",
        arch="aarch64",
        supported=True,
    )


class TestPageEntryRefresh:
    def test_enter_nodes_refreshes_once(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win.sidebar.select("nodes")
            assert win.stack.currentWidget() is win.nodes_page
            assert calls == [1], "进入节点管理应刷新一次"
        finally:
            win.close()

    def test_enter_dashboard_syncs_once(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win.sidebar.select("nodes")
            calls.clear()  # 忽略进入节点页的刷新
            win.sidebar.select("dashboard")
            assert win.stack.currentWidget() is win.dashboard_page
            assert calls == [1], "进入仪表盘应同步一次"
        finally:
            win.close()

    def test_dashboard_switch_node_button_triggers_nodes_refresh(self, qapp, monkeypatch):
        """仪表盘「切换节点」跳转节点页时同样刷新。"""
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win.dashboard_page.switchNodeRequested.emit()
            assert win.stack.currentWidget() is win.nodes_page
            assert calls == [1]
        finally:
            win.close()

    def test_settings_entry_does_not_refresh(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win.sidebar.select("settings")
            assert win.stack.currentWidget() is win.settings_page
            assert calls == [], "设置页不应触发自动同步"
        finally:
            win.close()


class TestPageEntryRefreshSkips:
    def test_not_connected_skips_silently(self, qapp, monkeypatch):
        win, _state, calls = _make_window(
            qapp, monkeypatch, connected=False, env=_supported_env()
        )
        try:
            win.sidebar.select("nodes")
            assert calls == [], "未连接时应静默跳过（不弹提示）"
        finally:
            win.close()

    def test_env_missing_or_unsupported_skips(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=None)
        try:
            win.sidebar.select("nodes")
            assert calls == [], "环境未检测时应静默跳过"
        finally:
            win.close()

        unsupported = FancyssEnv(version="2.0", supported=False, error="版本不兼容")
        win, _state, calls = _make_window(qapp, monkeypatch, env=unsupported)
        try:
            win.sidebar.select("nodes")
            assert calls == [], "环境不可用时远程操作已禁用，应静默跳过"
        finally:
            win.close()

    def test_remote_busy_skips(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win._remote_busy = True
            win.sidebar.select("nodes")
            assert calls == [], "远程操作进行中不应重复发起刷新"
        finally:
            win.close()

    def test_speed_test_running_skips(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win._speed_test_running = True
            win.sidebar.select("nodes")
            assert calls == [], "批量测速进行中不应与轮询并发刷新"
        finally:
            win._speed_test_running = False  # 避免 closeEvent 弹出测速确认框
            win.close()

    def test_entry_sync_can_be_disabled_for_screenshots(self, qapp, monkeypatch):
        win, _state, calls = _make_window(qapp, monkeypatch, env=_supported_env())
        try:
            win._entry_sync_enabled = False
            win.sidebar.select("nodes")
            assert calls == [], "截图模式关闭后不应触发自动同步"
        finally:
            win.close()