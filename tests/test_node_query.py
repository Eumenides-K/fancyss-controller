"""节点列表查询/排序/分页/进度计算测试（纯函数，不依赖 Qt/路由器）。"""

from models.node import Node, TestStatus
from models.node_query import (
    DEFAULT_PAGE_SIZE,
    SORT_LATENCY_ASC,
    SORT_LATENCY_DESC,
    SORT_NAME,
    compute_progress,
    filter_nodes,
    latency_stats,
    paginate,
    protocol_options,
    sort_nodes,
)


def make_node(
    node_id: str,
    name: str,
    protocol: str = "vless",
    protocol_label: str = "VLESS",
    server: str = "example.com",
    port: str = "443",
    total: int = 0,
    status: TestStatus = TestStatus.NOT_TESTED,
    latency: int | None = None,
    current: bool = False,
) -> Node:
    return Node(
        node_id=node_id,
        identity=f"id_{node_id}",
        name=name,
        protocol=protocol,
        protocol_label=protocol_label,
        server=server,
        port=port,
        is_current=current,
        test_status=status,
        latency_ms=latency,
    )


def sample_nodes() -> list[Node]:
    return [
        make_node("1", "🇺🇸美国凤凰城2号", "vless", "VLESS", latency=180, status=TestStatus.SUCCESS),
        make_node("2", "🇯🇵日本专线-0.1倍率", "hysteria2", "Hysteria2", latency=42, status=TestStatus.SUCCESS),
        make_node("3", "剩余流量：90 GB", "vless", "VLESS", status=TestStatus.UNKNOWN),
        make_node("4", "🇸🇬新加坡 01", "vless", "VLESS", status=TestStatus.TIMEOUT),
        make_node("5", "🇭🇰香港 01", "hysteria2", "Hysteria2", latency=88, status=TestStatus.SUCCESS),
    ]


class TestFilter:
    def test_all(self):
        nodes = sample_nodes()
        assert len(filter_nodes(nodes)) == 5

    def test_query_matches_name_server_and_group(self):
        nodes = sample_nodes()
        assert [n.node_id for n in filter_nodes(nodes, "凤凰城")] == ["1"]
        assert [n.node_id for n in filter_nodes(nodes, "example")] == ["1", "2", "3", "4", "5"]
        assert [n.node_id for n in filter_nodes(nodes, "JAPAN")] == []

    def test_protocol_filter(self):
        nodes = sample_nodes()
        assert [n.node_id for n in filter_nodes(nodes, protocol="hysteria2")] == ["2", "5"]
        assert filter_nodes(nodes, protocol="all") == nodes

    def test_query_and_protocol_combined(self):
        nodes = sample_nodes()
        assert [n.node_id for n in filter_nodes(nodes, "01", protocol="vless")] == ["4"]
        assert filter_nodes(nodes, "不存在") == []

    def test_protocol_options_dynamic(self):
        options = protocol_options(sample_nodes())
        assert options[0] == ("全部协议", "all")
        assert ("VLESS", "vless") in options
        assert ("Hysteria2", "hysteria2") in options
        assert len(options) == 3


class TestSort:
    def test_latency_asc_puts_success_first_and_unmeasured_last(self):
        nodes = sort_nodes(sample_nodes(), SORT_LATENCY_ASC)
        assert [n.node_id for n in nodes] == ["2", "5", "1", "4", "3"]

    def test_latency_desc(self):
        nodes = sort_nodes(sample_nodes(), SORT_LATENCY_DESC)
        assert [n.node_id for n in nodes] == ["1", "5", "2", "4", "3"]

    def test_name_sort(self):
        nodes = sort_nodes(sample_nodes(), SORT_NAME)
        assert [n.node_id for n in nodes][0] == "3"  # 中文/emoji 按 Unicode 顺序，仅验证稳定
        # 排序结果应包含全部节点且不重复
        assert sorted(n.node_id for n in nodes) == ["1", "2", "3", "4", "5"]

    def test_unknown_status_not_shown_as_zero_latency(self):
        nodes = [make_node("1", "信息节点", status=TestStatus.UNKNOWN, latency=None)]
        stats = latency_stats(nodes)
        assert stats.fastest is None
        assert stats.average_ms is None

    def test_does_not_mutate_input(self):
        nodes = sample_nodes()
        before = [n.node_id for n in nodes]
        sort_nodes(nodes, SORT_NAME)
        assert [n.node_id for n in nodes] == before


class TestPaginate:
    def test_pages_and_bounds(self):
        nodes = [make_node(str(i), f"node-{i}") for i in range(1, 46)]
        result = paginate(nodes, page=2, page_size=20)
        assert result.page == 2
        assert result.total_pages == 3
        assert result.total_items == 45
        assert [n.node_id for n in result.nodes] == [str(i) for i in range(21, 41)]
        assert (result.start_index, result.end_index) == (21, 40)

    def test_page_clamped(self):
        nodes = [make_node(str(i), f"node-{i}") for i in range(1, 6)]
        result = paginate(nodes, page=99, page_size=DEFAULT_PAGE_SIZE)
        assert result.page == 1
        assert result.start_index == 1
        assert result.end_index == 5

    def test_empty(self):
        result = paginate([], page=3)
        assert result.nodes == []
        assert result.page == 1
        assert result.total_pages == 1
        assert result.total_items == 0
        assert result.start_index == 0


class TestStats:
    def test_latency_stats(self):
        stats = latency_stats(sample_nodes())
        assert stats.fastest is not None
        assert stats.fastest.node_id == "2"
        assert stats.average_ms == 103  # (180+42+88)/3 = 103.33
        assert stats.measured_count == 3

    def test_no_measured(self):
        assert latency_stats([make_node("1", "x")]).fastest is None


class TestProgress:
    def test_full_progress(self):
        progress = compute_progress(sample_nodes())
        assert progress.total == 5
        # sample: success 3 + timeout 1 + unknown 1 => tested=5
        assert progress.tested == 5
        assert progress.success == 3
        assert progress.failed == 1
        assert progress.unknown == 1
        assert progress.remaining == 0
        assert progress.percent == 100
        assert progress.completed is True

    def test_running_progress(self):
        nodes = [
            make_node("1", "a", status=TestStatus.SUCCESS, latency=20),
            make_node("2", "b", status=TestStatus.RUNNING),
            make_node("3", "c", status=TestStatus.QUEUED),
            make_node("4", "d", status=TestStatus.NOT_TESTED),
        ]
        progress = compute_progress(nodes)
        assert progress.total == 4
        assert progress.tested == 1
        assert progress.success == 1
        assert progress.running == 1
        assert progress.queued == 1
        assert progress.remaining == 3
        assert progress.percent == 25
        assert progress.completed is False

    def test_empty(self):
        progress = compute_progress([])
        assert progress.total == 0
        assert progress.percent == 0
        assert progress.completed is False

    def test_cancelled_counts_as_tested(self):
        nodes = [make_node("1", "a", status=TestStatus.CANCELLED)]
        progress = compute_progress(nodes)
        assert progress.tested == 1
        assert progress.cancelled == 1
        assert progress.percent == 100