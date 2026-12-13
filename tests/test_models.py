"""数据模型解析测试（Phase 0 交付物 03 §4/§5 的行为验证）。

重点：
- webtest 行/文本解析：成功毫秒、特殊值 0、超时/失败/取消、进行中状态、结束标记；
- “同一节点多行，最后一行生效”的合并规则；
- 禁止把 0 展示为 0ms（R5 风险项）。
"""

import pytest

from models.node import (
    Node,
    ProxyState,
    TestStatus,
    parse_node_list_json,
    parse_xray_address,
)


class TestParseWebtestLine:
    def test_success_latency(self):
        node_id, status, latency = Node.parse_webtest_line("42>112")
        assert node_id == "42"
        assert status is TestStatus.SUCCESS
        assert latency == 112

    def test_zero_is_unknown_not_zero_ms(self):
        # Phase 0 E5：`0` 为特殊值，禁止当作 0ms
        node_id, status, latency = Node.parse_webtest_line("43>0")
        assert node_id == "43"
        assert status is TestStatus.UNKNOWN
        assert latency is None

    def test_timeout(self):
        _, status, latency = Node.parse_webtest_line("44>timeout")
        assert status is TestStatus.TIMEOUT
        assert latency is None

    def test_failed(self):
        _, status, _ = Node.parse_webtest_line("36>failed")
        assert status is TestStatus.FAILED

    def test_not_supported(self):
        _, status, _ = Node.parse_webtest_line("37>ns")
        assert status is TestStatus.NOT_SUPPORTED

    def test_cancelled_variants(self):
        assert Node.parse_webtest_line("51>stopped")[1] is TestStatus.CANCELLED
        assert Node.parse_webtest_line("53>canceled")[1] is TestStatus.CANCELLED

    def test_testing_is_running(self):
        # 修正 Phase 0 样例代码的映射错误：testing... 应为 RUNNING
        _, status, _ = Node.parse_webtest_line("7>testing...")
        assert status is TestStatus.RUNNING

    def test_queued_variants(self):
        for line in ("1>booting...", "2>queued...", "5>waiting..."):
            assert Node.parse_webtest_line(line)[1] is TestStatus.QUEUED

    def test_markers_skipped(self):
        assert Node.parse_webtest_line("stop>stop")[0] == ""
        assert Node.parse_webtest_line("refresh>snapshot")[0] == ""
        assert Node.parse_webtest_line("garbage")[0] == ""


class TestParseWebtestText:
    def test_last_line_wins(self):
        text = (
            "7>booting...\n"
            "7>queued...\n"
            "7>testing...\n"
            "7>88\n"
            "8>testing...\n"
            "stop>stop\n"
        )
        results = Node.parse_webtest_text(text)
        assert results["7"] == (TestStatus.SUCCESS, 88)
        assert results["8"] == (TestStatus.RUNNING, None)
        assert "stop" not in results

    def test_empty_text(self):
        assert Node.parse_webtest_text("") == {}


class TestMerge:
    def _sample_nodes(self):
        raw = [
            {"id": "32", "name": "US-01", "identity": "aa_bb", "protocol": "vless",
             "protocol_label": "VLESS", "server": "1.2.3.4", "port": "443"},
            {"id": "33", "name": "JP-01", "identity": "cc_dd", "protocol": "hysteria2",
             "protocol_label": "Hysteria2", "server": "5.6.7.8", "port": "443"},
            {"id": "34", "name": "SG-01", "identity": "ee_ff", "protocol": "vless"},
        ]
        return [Node.from_list_json(item) for item in raw]

    def test_merge_and_defaults(self):
        nodes = self._sample_nodes()
        results = Node.parse_webtest_text("32>112\n33>0\n34>timeout\n")
        Node.merge_webtest_results(nodes, results)
        assert nodes[0].latency_ms == 112
        assert nodes[0].test_status is TestStatus.SUCCESS
        assert nodes[1].latency_ms is None  # 0 → 未知，不显示为 0ms
        assert nodes[1].test_status is TestStatus.UNKNOWN
        assert nodes[2].test_status is TestStatus.TIMEOUT

    def test_node_without_result_stays_not_tested(self):
        nodes = self._sample_nodes()
        Node.merge_webtest_results(nodes, {"99": (TestStatus.SUCCESS, 50)})
        assert all(node.test_status is TestStatus.NOT_TESTED for node in nodes)

    def test_preserve_terminal_prevents_progress_regression(self):
        nodes = self._sample_nodes()
        Node.merge_webtest_results(nodes, {"32": (TestStatus.SUCCESS, 112)})
        # 后续快照把节点 32 回退为"测速中"：preserve_terminal=True 时应保留成功结果
        Node.merge_webtest_results(
            nodes, {"32": (TestStatus.RUNNING, None)}, preserve_terminal=True
        )
        assert nodes[0].test_status is TestStatus.SUCCESS
        assert nodes[0].latency_ms == 112
        # 终态之间仍允许更新（如超时重试成功）
        Node.merge_webtest_results(
            nodes, {"32": (TestStatus.TIMEOUT, None)}, preserve_terminal=True
        )
        assert nodes[0].test_status is TestStatus.TIMEOUT

    def test_preserve_terminal_off_allows_overwrite(self):
        nodes = self._sample_nodes()
        Node.merge_webtest_results(nodes, {"32": (TestStatus.SUCCESS, 112)})
        Node.merge_webtest_results(
            nodes, {"32": (TestStatus.RUNNING, None)}, preserve_terminal=False
        )
        assert nodes[0].test_status is TestStatus.RUNNING

    def test_from_list_json_defaults(self):
        node = Node.from_list_json({"id": "1", "name": "x", "identity": "i", "protocol": "vless"})
        assert node.protocol_label == "vless"  # label 缺省回退 protocol
        assert node.server == ""
        assert node.is_current is False


class TestNodeListJson:
    def test_parse(self):
        text = '[{"id":"32","name":"US","identity":"a_b","protocol":"vless"}]'
        nodes = parse_node_list_json(text)
        assert len(nodes) == 1
        assert nodes[0].node_id == "32"

    def test_invalid(self):
        with pytest.raises(ValueError):
            parse_node_list_json('{"id": "32"}')  # 非数组
        with pytest.raises(ValueError):
            parse_node_list_json("not json")


class TestXrayAddress:
    def test_parse_address(self):
        text = '  "address": "142.202.242.195",\n  "method": "none"\n'
        assert parse_xray_address(text) == "142.202.242.195"

    def test_missing(self):
        assert parse_xray_address("") == ""


def test_proxy_state_enum():
    assert ProxyState.RUNNING.value == "running"
    assert ProxyState.STOPPED.value == "stopped"
    assert ProxyState.UNKNOWN.value == "unknown"
