"""仪表盘日志流式显示测试（2026-12-12 需求：开关代理后日志刷新 + 流式追加）。

覆盖：
- 增量追加：基线 +2 行 → 视图只多 2 行（旧行不丢失、无变化不重绘）；
- 「仅 ERROR」过滤下追加仍生效；
- 日志截断/轮转（路由器重启清空 /tmp）→ 整段重建，不残留旧行；
- 滚动跟随：上翻阅读期间新行到达不抢滚动条；到达底部恢复跟随；
- 清空视图后条目缓存同步清空；
- MainWindow：代理开关成功后立即拉取一次日志任务；轮询前置条件守卫（无连接 /
  非仪表盘页 / 在飞任务不重复发起）。

全程离屏渲染，无 SSH/网络操作。
"""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.state import AppState, ConnectionState  # noqa: E402
from core.fancyss_adapter import FancyssEnv, FancyssStatus  # noqa: E402
from models.node import ProxyState  # noqa: E402
from services.connection_service import ConnectionService  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def page(qapp):
    from ui.pages.dashboard_page import DashboardPage

    widget = DashboardPage()
    yield widget
    widget.deleteLater()


def _entry(i: int) -> str:
    return f"【20261201 10:00:{i:02d}】: line {i}"


class TestIncrementalAppend:
    def test_appends_only_new_lines(self, page):
        """基线 3 行后追加 2 行：视图 5 行，且旧行内容保留。"""
        page._apply_log_text("\n".join(_entry(i) for i in range(3)), True)
        page.append_log_text("\n".join(_entry(i) for i in range(5)))
        lines = page.log_view.toPlainText().splitlines()
        assert len(lines) == 5
        assert "line 0" in lines[0]
        assert "line 4" in lines[-1]
        assert page._log_text.endswith("line 4")

    def test_no_change_does_not_rerender(self, page):
        """轮询到相同文本：不重绘（_log_text 不变即视为无变化）。"""
        page._apply_log_text(_entry(1), True)
        before = page.log_view.toPlainText()
        counter = _CallCounter(page, "_render_log")
        try:
            page.append_log_text(_entry(1))
            assert page.log_view.toPlainText() == before
            assert counter.n == 0
        finally:
            counter.restore()

    def test_empty_new_text_ignored(self, page):
        page._apply_log_text(_entry(1), True)
        page.append_log_text("")
        assert page.log_view.toPlainText() != ""

    def test_append_works_with_error_filter(self, page):
        page._apply_log_text(
            "【20261201 10:00:01】: 正常信息\n【20261201 10:00:02】: 错误：失败",
            True,
        )
        page.log_filter.set_items([("全部", "all"), ("仅 ERROR", "error")], current="error")
        page.append_log_text(
            "【20261201 10:00:01】: 正常信息\n【20261201 10:00:02】: 错误：失败\n"
            "【20261201 10:00:03】: 失败：切换超时"
        )
        text = page.log_view.toPlainText()
        assert "[ERROR]" in text
        assert "切换超时" in text
        assert "正常信息" not in text

    def test_default_filter_keeps_all_appended(self, page):
        page._apply_log_text(_entry(1), True)
        page.append_log_text("\n".join(_entry(i) for i in (1, 2, 3)))
        text = page.log_view.toPlainText()
        assert "line 1" in text and "line 2" in text and "line 3" in text


class TestTruncationRebuild:
    def test_rotated_log_rebuilds_without_stale_lines(self, page):
        """路由器重启清空 /tmp：新文本更短且非前缀 → 整段重建，旧行不残留。"""
        page._apply_log_text("\n".join(_entry(i) for i in range(10)), True)
        rotated = _entry(100) + "\n" + _entry(101)
        page.append_log_text(rotated)
        text = page.log_view.toPlainText()
        assert "line 100" in text and "line 101" in text
        assert "line 0" not in text
        assert page._log_text == rotated

    def test_first_read_after_clear(self, page):
        """清空视图后首次进入流式：基线为空时任意非空文本直接整段展示。"""
        page._clear_log_view()
        page.append_log_text(_entry(7))
        assert "line 7" in page.log_view.toPlainText()


class TestScrollFollow:
    @staticmethod
    def _bar(page):
        return page.log_view.verticalScrollBar()

    def test_scroll_up_disables_follow(self, page):
        """valueChanged 到非底部：跟随标志关闭。"""
        bar = self._bar(page)
        bar.setRange(0, 100)  # 离屏无布局：直接设定范围模拟定形后的滚动条
        page._update_log_scroll_follow(50)
        assert page._log_scroll_follow is False

    def test_scroll_to_bottom_enables_follow(self, page):
        bar = self._bar(page)
        bar.setRange(0, 100)
        page._update_log_scroll_follow(100)
        assert page._log_scroll_follow is True

    def test_no_scroll_when_not_following(self, page):
        """不跟随时置底调用不改变滚动位置（用户上翻阅读不被打断）。"""
        bar = self._bar(page)
        bar.setRange(0, 100)
        bar.setValue(50)
        page._log_scroll_follow = False
        page._scroll_log_to_bottom()
        assert bar.value() == 50

    def test_scrolls_to_bottom_when_following(self, page):
        bar = self._bar(page)
        bar.setRange(0, 100)
        bar.setValue(0)
        page._log_scroll_follow = True
        page._scroll_log_to_bottom()
        assert bar.value() == 100


class TestClearView:
    def test_clear_empties_entries_cache(self, page):
        page._apply_log_text(_entry(1), True)
        assert page._log_entries
        page._clear_log_view()
        assert page._log_entries == []
        assert "暂无日志" in page.log_view.toPlainText()


class _CallCounter:
    """替换对象方法为计数包装，restore() 还原。"""

    def __init__(self, obj, attr: str) -> None:
        self._obj = obj
        self._attr = attr
        self._original = getattr(obj, attr)
        self.n = 0

        def wrapper(*args, **kwargs):
            self.n += 1
            return self._original(*args, **kwargs)

        setattr(obj, attr, wrapper)

    def restore(self) -> None:
        setattr(self._obj, self._attr, self._original)


class TestMainWindowLogRefresh:
    def _make_window(self, qapp, monkeypatch) -> MainWindow:
        config = AppConfig()
        state = AppState(config)  # 未连接：构造期页面进入同步被守卫自然跳过
        service = ConnectionService(config)
        win = MainWindow(state, service)
        # 构造期排队的 120ms 启动序列在测试结束时仍会触发：置忙碌使其 no-op，
        # 避免跨用例污染后续测试（真实 SSH 任务 / Toast 作用于已关闭窗口）
        win._remote_busy = True
        state.set_connection_state(ConnectionState.CONNECTED)
        state.set_env(FancyssEnv(version="3.5.30", schema="2", supported=True))
        # _last_dashboard 桩：仅 _sync_nav_connectivity 读 .probe
        win._last_dashboard = SimpleNamespace(probe=None)
        monkeypatch.setattr(win.dashboard_page, "update_data", lambda *a, **k: None)
        monkeypatch.setattr(win, "_sync_nav_connectivity", lambda: None)
        return win

    def test_proxy_toggle_success_immediately_polls_log(self, qapp, monkeypatch):
        """核心回归：代理开关成功后立即发起一次日志读取任务（不等 3 秒轮询）。"""
        win = self._make_window(qapp, monkeypatch)
        try:
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            status = FancyssStatus(proxy_state=ProxyState.RUNNING, xray_pid=1234)
            win._on_proxy_ok(status, True)
            names = [task[0] for task in started]
            assert "读取运行日志" in names, "开关代理成功后应立即拉取日志"
        finally:
            win.close()

    def test_restart_success_immediately_polls_log(self, qapp, monkeypatch):
        win = self._make_window(qapp, monkeypatch)
        try:
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            status = FancyssStatus(proxy_state=ProxyState.RUNNING, xray_pid=4321)
            win._on_restart_ok(status)
            names = [task[0] for task in started]
            assert "读取运行日志" in names
        finally:
            win.close()

    def test_poll_log_requires_connection(self, qapp, monkeypatch):
        win = self._make_window(qapp, monkeypatch)
        try:
            state = win.state
            state.set_connection_state(ConnectionState.DISCONNECTED)
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            win._poll_log()
            assert started == [], "未连接不应发起日志轮询"
        finally:
            win.close()

    def test_poll_log_requires_dashboard_page(self, qapp, monkeypatch):
        win = self._make_window(qapp, monkeypatch)
        try:
            win.stack.setCurrentIndex(1)  # 节点管理页
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            win._poll_log()
            assert started == [], "非仪表盘页不应发起日志轮询"
        finally:
            win.close()

    def test_poll_log_skips_when_in_flight(self, qapp, monkeypatch):
        win = self._make_window(qapp, monkeypatch)
        try:
            win._log_poll_in_flight = True
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            win._poll_log()
            assert started == [], "在飞任务期间不重复发起"
        finally:
            win.close()

    def test_poll_log_skips_when_env_unsupported(self, qapp, monkeypatch):
        """FancySS 环境不可用：日志读取必失败，不应静默重试。"""
        win = self._make_window(qapp, monkeypatch)
        try:
            win.state.set_env(FancyssEnv(version="2.0", supported=False))
            started: list = []
            monkeypatch.setattr(win, "_run_task", lambda *a, **k: started.append(a))
            win._poll_log()
            assert started == [], "环境不可用不应发起日志轮询"
        finally:
            win.close()
