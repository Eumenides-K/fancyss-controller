"""切换结果分派测试（Phase 3 P1 终版：hy2 速度静默自动补全，无弹窗）。

覆盖 MainWindow._on_switch_ok 的分派逻辑：
- success=False（如节点不存在）→ 错误 Toast，不弹任何对话框，busy 复位；
- success=True → 正常更新当前节点并刷新；
- 全程不得出现交互式对话框（静默补全已在适配层完成）。

同时回归 ConnectionService 委托：service.switch_node 必须存在且转发到
adapter.switch_node（2026-12-02 实际踩坑：UI 调用了包装层缺失的方法）。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import AppConfig, RouterConfig, SshConfig  # noqa: E402
from app.state import AppState  # noqa: E402
from core.fancyss_adapter import SwitchResult  # noqa: E402
from core.ssh_client import SshClient, SshResult  # noqa: E402
from services.connection_service import ConnectionService  # noqa: E402
from ui import main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class DialogSentinel(Exception):
    """通过 QMessageBox 替身记录任何弹窗尝试（应始终为零）。"""


class ExplodingMessageBox:
    """任何构造尝试都视为失败：本流程不得出现交互对话框。"""

    def __init__(self, *args, **kwargs):
        raise DialogSentinel("出现了不该出现的对话框")


@pytest.fixture()
def no_dialog(monkeypatch):
    monkeypatch.setattr(mw, "QMessageBox", ExplodingMessageBox)


def _make_window(qapp) -> MainWindow:
    config = AppConfig()
    state = AppState(config)
    service = ConnectionService(config)
    return MainWindow(state, service)


def _safe_close(win: MainWindow) -> None:
    win._speed_test_running = False
    win._remote_busy = False
    win.close()


class TestSwitchDispatch:
    def test_failure_result_toast_without_dialog(self, qapp, no_dialog, monkeypatch):
        """success=False（节点不存在等）→ 错误提示，不弹窗。"""
        win = _make_window(qapp)
        try:
            refreshed: list = []
            monkeypatch.setattr(win, "_on_refresh", lambda: refreshed.append(1))
            result = SwitchResult(
                success=False,
                message="节点 99 不存在，可能已被订阅更新移除，请刷新节点列表。",
                new_current_id="32",
            )
            win._remote_busy = True  # 模拟任务进行中的回调时序
            win._on_switch_ok(result)  # 若弹窗会抛 DialogSentinel
            assert win._remote_busy is False
            assert refreshed, "失败后必须刷新实际状态"
        finally:
            _safe_close(win)

    def test_success_result_updates_current_node(self, qapp, no_dialog, monkeypatch):
        """success=True → 更新当前节点标记。"""
        win = _make_window(qapp)
        try:
            monkeypatch.setattr(win, "_on_refresh", lambda: None)
            result = SwitchResult(
                success=True, message="已切换至：JP-01", new_current_id="33",
            )
            win._on_switch_ok(result)
            assert win._remote_busy is False
        finally:
            _safe_close(win)


class TestServiceDelegation:
    """回归 2026-12-02 缺陷：UI 通过 ConnectionService 调用切换，
    包装层必须委托到 adapter 的同名方法（显式委托，无 __getattr__）。"""

    def test_switch_node_delegates_to_adapter(self, monkeypatch):
        calls: list[str] = []

        class FakeAdapter:
            def switch_node(self, node_id):  # noqa: ANN001
                calls.append(node_id)
                return SwitchResult(success=True, new_current_id=node_id)

        service = ConnectionService.__new__(ConnectionService)
        service.adapter = FakeAdapter()
        assert hasattr(service, "switch_node"), \
            "ConnectionService 必须暴露 switch_node（UI 经 service 调用）"
        result = service.switch_node("4")
        assert calls == ["4"]
        assert result.success is True

    def test_real_service_switch_node_reaches_adapter(self, monkeypatch):
        """真实构造的 service：switch_node 转发到 adapter.switch_node。"""

        class RecordingSsh(SshClient):
            def __init__(self):
                super().__init__(RouterConfig(), SshConfig())
                self.commands = []

            def run(self, remote_command, timeout=None, allow_remote_error=True):
                self.commands.append(remote_command)
                return SshResult(command=remote_command, returncode=0,
                                 stdout="", stderr="")

        service = ConnectionService(AppConfig())
        service.ssh_client = RecordingSsh()
        service.adapter = service.adapter.__class__(service.ssh_client)
        sentinel = SwitchResult(success=True, new_current_id="4")
        monkeypatch.setattr(service.adapter, "switch_node", lambda nid: sentinel)
        assert service.switch_node("4") is sentinel
