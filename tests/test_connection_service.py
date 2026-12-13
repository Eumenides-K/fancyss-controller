"""连接服务编排测试（Fake Adapter，不触路由器）。"""

from app.config import AppConfig
from core.fancyss_adapter import NodeView
from models.node import (
    ConnectivityProbe,
    FancyssStatus,
    Node,
    ProxyState,
    TestStatus,
)
from services.connection_service import ConnectionService


class FakeAdapter:
    def __init__(self, proxy_state=ProxyState.RUNNING) -> None:
        self.node_view = NodeView(
            nodes=[
                Node(
                    node_id="32", identity="a_b", name="US-01", protocol="vless",
                    protocol_label="VLESS", server="1.2.3.4", port="443",
                    is_current=True, test_status=TestStatus.SUCCESS, latency_ms=88,
                )
            ],
            current_node_id="32",
            last_test_time="2026/12/01 12:00:00",
        )
        self.calls = 0
        self.probe_calls = 0
        self.proxy_state = proxy_state

    def get_nodes(self) -> NodeView:
        self.calls += 1
        return self.node_view

    def get_status(self) -> FancyssStatus:
        return FancyssStatus(
            enable_switch=True, proxy_state=self.proxy_state, xray_pid=123
        )

    def get_router_metrics(self):
        return None

    def read_fancyss_log(self) -> str:
        return "log"

    def probe_connectivity(self) -> ConnectivityProbe:
        self.probe_calls += 1
        return ConnectivityProbe(
            foreign_ok=True,
            foreign_latency_ms=403,
            china_ok=True,
            china_latency_ms=13,
            timestamp="2026-12-05 18:30:10",
        )


def test_fetch_dashboard_includes_node_view_and_single_node_read():
    service = ConnectionService(AppConfig())
    adapter = FakeAdapter()
    service.adapter = adapter
    data = service.fetch_dashboard()
    assert adapter.calls == 1
    assert data.node_view is not None
    assert data.node_view.current_node_id == "32"
    assert data.overview.node_count == 1
    assert data.overview.current_node_name == "US-01"
    assert data.overview.current_node_latency_ms == 88
    assert data.status.proxy_state is ProxyState.RUNNING
    assert data.log_available is True


def test_fetch_dashboard_probes_connectivity_when_running():
    service = ConnectionService(AppConfig())
    adapter = FakeAdapter(proxy_state=ProxyState.RUNNING)
    service.adapter = adapter
    data = service.fetch_dashboard()
    assert adapter.probe_calls == 1
    assert data.probe is not None
    assert data.probe.foreign_ok is True
    assert data.probe.timestamp == "2026-12-05 18:30:10"


def test_fetch_dashboard_skips_probe_when_stopped():
    """代理停止时跳过主动探测（对齐 Web 后台 prepare() 等待语义）。"""
    service = ConnectionService(AppConfig())
    adapter = FakeAdapter(proxy_state=ProxyState.STOPPED)
    service.adapter = adapter
    data = service.fetch_dashboard()
    assert adapter.probe_calls == 0
    assert data.probe is None


def test_fetch_dashboard_probe_failure_does_not_block():
    service = ConnectionService(AppConfig())
    adapter = FakeAdapter(proxy_state=ProxyState.RUNNING)

    def broken_probe():
        raise RuntimeError("socket missing")

    adapter.probe_connectivity = broken_probe
    service.adapter = adapter
    data = service.fetch_dashboard()
    assert data.probe is None
    assert data.node_view is not None  # 其余数据照常装配


def test_fetch_nodes_returns_status_and_view():
    service = ConnectionService(AppConfig())
    service.adapter = FakeAdapter()
    data = service.fetch_nodes()
    assert data.view.current_node_id == "32"
    assert data.status.xray_pid == 123