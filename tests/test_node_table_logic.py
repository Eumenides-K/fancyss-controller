"""节点表格展示逻辑测试（纯函数，不创建窗口）。"""

from models.node import Node, TestStatus
from ui.components.node_table import (
    NodeTableCard,
    latency_display,
    node_state,
    split_leading_emoji,
)


def make_node(
    status: TestStatus = TestStatus.NOT_TESTED,
    latency: int | None = None,
    current: bool = False,
) -> Node:
    return Node(
        node_id="32",
        identity="a_b",
        name="🇺🇸美国凤凰城2号",
        protocol="vless",
        protocol_label="VLESS",
        server="1.2.3.4",
        port="443",
        is_current=current,
        test_status=status,
        latency_ms=latency,
    )


class TestSplitEmoji:
    def test_flag_emoji(self):
        emoji, name = split_leading_emoji("🇺🇸美国凤凰城2号")
        assert emoji == "🇺🇸"
        assert name == "美国凤凰城2号"

    def test_no_emoji(self):
        assert split_leading_emoji("剩余流量：90 GB") == ("", "剩余流量：90 GB")

    def test_symbol_emoji(self):
        emoji, name = split_leading_emoji("⚡ 高速节点")
        assert emoji == "⚡"
        assert name == "高速节点"


class TestNodeState:
    def test_current_has_priority(self):
        node = make_node(status=TestStatus.RUNNING, current=True)
        assert node_state(node, "32") == ("已连接", "current")
        assert node_state(node, "32", proxy_running=False) == ("已选择", "selected")

    def test_status_mapping(self):
        assert node_state(make_node(), "1") == ("待命", "standby")
        assert node_state(make_node(TestStatus.QUEUED), "1") == ("排队中", "queued")
        assert node_state(make_node(TestStatus.RUNNING), "1") == ("测速中", "testing")
        assert node_state(make_node(TestStatus.TIMEOUT), "1") == ("无法连接", "failed")
        assert node_state(make_node(TestStatus.FAILED), "1") == ("无法连接", "failed")
        assert node_state(make_node(TestStatus.CANCELLED), "1") == ("已取消", "cancelled")


class TestLatencyDisplay:
    def test_fast_medium_slow(self):
        assert latency_display(make_node(TestStatus.SUCCESS, 38)) == ("38 ms", "fast")
        assert latency_display(make_node(TestStatus.SUCCESS, 100)) == ("100 ms", "medium")
        assert latency_display(make_node(TestStatus.SUCCESS, 251)) == ("251 ms", "slow")

    def test_failures_not_zero_ms(self):
        assert latency_display(make_node(TestStatus.TIMEOUT)) == ("超时", "timeout")
        assert latency_display(make_node(TestStatus.FAILED)) == ("失败", "timeout")
        assert latency_display(make_node(TestStatus.UNKNOWN)) == ("无结果", "muted")
        assert latency_display(make_node(TestStatus.NOT_TESTED)) == ("未测速", "muted")

    def test_in_progress(self):
        assert latency_display(make_node(TestStatus.QUEUED)) == ("排队中", "pending")
        assert latency_display(make_node(TestStatus.RUNNING)) == ("测速中", "running")


class TestPageNumbers:
    def test_small_total(self):
        assert NodeTableCard._page_numbers(1, 3) == [1, 2, 3]

    def test_first_pages(self):
        assert NodeTableCard._page_numbers(2, 10) == [1, 2, 3, 4, 5, 0, 10]

    def test_middle(self):
        assert NodeTableCard._page_numbers(5, 10) == [1, 0, 4, 5, 6, 0, 10]

    def test_last_pages(self):
        assert NodeTableCard._page_numbers(9, 10) == [1, 0, 6, 7, 8, 9, 10]