"""侧边栏插件运行状态卡测试（离屏 Qt，不触路由器）。

覆盖：
- set_connectivity 三行渲染（国外连接 / 国内连接 / 检测时间）；
- 失败 X 红色、成功 ✓ 延迟绿色；
- IPv6 模式第四行显示/隐藏；
- probe=None（未连接/代理停止/探测失败）未知态。
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from models.node import ConnectivityProbe  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def sidebar(qapp):
    from ui.components.nav_sidebar import NavSidebar

    widget = NavSidebar()
    yield widget
    widget.deleteLater()


def _probe(**kwargs) -> ConnectivityProbe:
    return ConnectivityProbe(**kwargs)


def test_ipv4_probe_renders_three_rows(sidebar):
    probe = _probe(
        foreign_ok=True,
        foreign_latency_ms=403,
        china_ok=True,
        china_latency_ms=13,
        timestamp="2026-12-05 18:30:10",
    )
    sidebar.set_connectivity(probe)
    assert sidebar.row_foreign.value.text() == "✓ 403 ms"
    assert sidebar.row_china.value.text() == "✓ 13 ms"
    assert sidebar.row_time.value.text() == "2026-12-05 18:30:10"
    # IPv4 模式不显示国外IPv6 行
    assert sidebar.row_foreign6.isHidden() is True


def test_failure_shows_x_without_latency(sidebar):
    probe = _probe(
        foreign_ok=False,
        china_ok=True,
        china_latency_ms=13,
        timestamp="2026-12-05 18:30:10",
    )
    sidebar.set_connectivity(probe)
    assert sidebar.row_foreign.value.text() == "X"
    assert sidebar.row_china.value.text() == "✓ 13 ms"


def test_status_colors_follow_result(sidebar):
    from ui.theme import T

    probe = _probe(foreign_ok=True, china_ok=False)
    sidebar.set_connectivity(probe)
    assert T["secondary"] in sidebar.row_foreign.value.styleSheet()
    assert T["tertiary_container"] in sidebar.row_china.value.styleSheet()
    # 国外IPv6 隐藏行不参与配色
    assert sidebar.row_foreign6.isHidden() is True


def test_ipv6_mode_shows_foreign6_row(sidebar):
    probe = _probe(
        foreign_ok=True,
        foreign_latency_ms=420,
        foreign6_ok=False,
        china_ok=True,
        china_latency_ms=9,
        ipv6_mode=True,
        timestamp="2026-12-05 18:30:10",
    )
    sidebar.set_connectivity(probe)
    assert sidebar.row_foreign6.isHidden() is False
    assert sidebar.row_foreign6.value.text() == "X"
    assert sidebar.row_foreign.value.text() == "✓ 420 ms"
    # 切回 IPv4 模式后再次隐藏
    sidebar.set_connectivity(_probe(foreign_ok=True, china_ok=True))
    assert sidebar.row_foreign6.isHidden() is True


def test_none_probe_shows_placeholders(sidebar):
    sidebar.set_connectivity(None)
    assert sidebar.row_foreign.value.text() == "—"
    assert sidebar.row_china.value.text() == "—"
    assert sidebar.row_time.value.text() == "—"
    assert sidebar.row_foreign6.isHidden() is True


def test_waiting_probe_shows_placeholders(sidebar):
    # 等待态 payload（ok 全 None）与未知态同样显示占位
    probe = _probe(timestamp="2026-12-05 18:30:10")
    sidebar.set_connectivity(probe)
    assert sidebar.row_foreign.value.text() == "—"
    assert sidebar.row_china.value.text() == "—"
    # 时间戳仍显示（Web 后台等待态也带时间戳）
    assert sidebar.row_time.value.text() == "2026-12-05 18:30:10"
