"""MainWindow 装配冒烟测试：真实构造主窗口，覆盖 __init__ 全部信号接线。

回归背景：密码持久化改造中 _on_test_connection 被误删，但既有测试用
MainWindow.__new__ 绕过 __init__、视觉预览脚本只构建 SettingsPage，装配
路径均未覆盖。本测试构造即执行全部 connect(self._on_*) 接线，方法缺失
会在构造时立即失败。

无事件循环（不 exec()）：启动定时器（120ms 后的连接序列）不会触发，
全程无 SSH/网络操作，安全可重复。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.state import AppState  # noqa: E402
from services.connection_service import ConnectionService  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_window(qapp) -> MainWindow:
    config = AppConfig()  # 默认：password 认证，不触网
    state = AppState(config)
    service = ConnectionService(config)
    return MainWindow(state, service)


class TestMainWindowAssembly:
    def test_constructs_and_wires_all_signals(self, qapp):
        """__init__ 全路径装配（含全部信号 connect），方法缺失即刻暴露。"""
        win = _make_window(qapp)
        try:
            # 构造已覆盖 connect(...)；此处再抽验记住密码初始状态
            assert win.settings_page.remember_password() is True
            assert win._session_password == ""
        finally:
            win.close()


class TestTestConnectionPasswordPolicy:
    """设置页「测试连接」的密码校验策略（AC014 修订版交互语义）。"""

    def test_missing_password_blocks(self, qapp, monkeypatch):
        """密码认证：无输入且无会话密码 → 校验拦截，不启动连接任务。"""
        win = _make_window(qapp)
        try:
            win.settings_page.set_auth_method("password", notify=False)
            win._session_password = ""
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(k))
            win._on_test_connection()
            assert started == [], "无任何密码时应被校验拦截"
        finally:
            win.close()

    def test_session_password_allows_without_input(self, qapp, monkeypatch):
        """密码认证：输入为空但会话密码可用（如 DPAPI 凭据加载）→ 放行。"""
        win = _make_window(qapp)
        try:
            win.settings_page.set_auth_method("password", notify=False)
            win._session_password = "stored-by-dpapi"
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(k))
            win._on_test_connection()
            assert started, "会话密码可用时应放行到连接任务"
        finally:
            win.close()


class TestToggleSwitchThumbAnimation:
    """ToggleSwitch.thumbX 必须是 Qt Property（QPropertyAnimation 依赖）。"""

    def test_thumb_x_is_qt_property(self, qapp):
        from PySide6.QtCore import Property

        from ui.components.widgets import ToggleSwitch

        toggle = ToggleSwitch()
        # Qt Property 会注册进元对象系统：metaObject 能找到 thumbX
        meta = toggle.metaObject()
        index = meta.indexOfProperty("thumbX")
        assert index >= 0, "thumbX 须以 Qt Property 注册，否则动画报 non-existing property"
        prop = meta.property(index)
        assert prop.isReadable() and prop.isWritable()
        assert isinstance(ToggleSwitch.thumbX, Property)
        # 动画目标属性可正常读写
        toggle.thumbX = 12.5
        assert toggle.thumbX == 12.5
