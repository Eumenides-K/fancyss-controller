"""节点与状态数据模型（Phase 0 交付物 03《节点数据结构定义》的实现）。

关键设计（Phase 0 结论）：
- 节点唯一键使用 identity（稳定标识），操作参数使用 fancyss 数字 id；
- 延迟数据不存在于节点 JSON，仅从 webtest.txt 合并；
- webtest 结果中的特殊值 `0` 一律按 UNKNOWN 处理，禁止展示为 0 ms；
- 同一节点在 webtest 输出中会出现多行（状态随测速推进），解析时"最后一行生效"。

注意：Phase 0 样例代码将 `testing...` 一并归入 QUEUED，与交付物 03 §4.2
（testing → RUNNING/测速中）矛盾；此处按 §4.2 的枚举表实现并修正。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class TestStatus(Enum):
    """测速状态（webtest 输出 → 客户端映射，交付物 03 §4.2）。"""

    __test__ = False  # 告知 pytest 这不是测试类（名称以 Test 开头）

    QUEUED = "queued"          # booting... / queued... / waiting...
    RUNNING = "running"        # testing...
    SUCCESS = "success"        # 正整数毫秒
    FAILED = "failed"          # failed / ns
    TIMEOUT = "timeout"        # timeout
    NOT_SUPPORTED = "ns"       # ns（脚本终态：不支持）
    CANCELLED = "cancelled"    # stopped / canceled
    UNKNOWN = "unknown"        # 特殊值 0 或无法识别
    NOT_TESTED = "not_tested"  # 本轮无结果记录


class ProxyState(Enum):
    """代理服务实际运行状态（进程 + 端口复核，非 dbus 开关键）。"""

    RUNNING = "running"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


# 测速终态：进入这些状态后，后续快照中的"排队/测速中"不应使其回退
# （webtest.txt 为滚动快照，读取时可能遇到重写中的旧内容，PRD 3.4.5 要求进度不倒退）。
TERMINAL_TEST_STATUSES = frozenset(
    {
        TestStatus.SUCCESS,
        TestStatus.FAILED,
        TestStatus.TIMEOUT,
        TestStatus.NOT_SUPPORTED,
        TestStatus.CANCELLED,
        TestStatus.UNKNOWN,
    }
)


def is_terminal_test_status(status: TestStatus) -> bool:
    return status in TERMINAL_TEST_STATUSES


# webtest.txt 中会被误当作节点行的标记行（非节点 ID）
_WEBTEST_MARKERS = {"stop", "refresh"}


@dataclass
class Node:
    """FancySS 节点（node-tool 列表视图 + 测速结果合并后）。"""

    node_id: str                 # fancyss 数字 ID（切换/测速操作参数）
    identity: str                # 稳定唯一标识（跨刷新比对用）
    name: str                    # 展示名（可能重复、含 emoji）
    protocol: str                # hysteria2 / vless / ...
    protocol_label: str          # Hysteria2 / VLESS / ...
    source: str = ""             # subscribe / user
    source_tag: str = ""
    group: str = ""
    airport_identity: str = ""
    server: str = ""
    port: str = ""
    is_current: bool = False     # == dbus fss_node_current
    latency_ms: Optional[int] = None
    test_status: TestStatus = TestStatus.NOT_TESTED

    @classmethod
    def from_list_json(cls, raw: dict) -> "Node":
        """由 node-tool list --format json 的单元素构造。"""
        return cls(
            node_id=str(raw.get("id", "")),
            identity=str(raw.get("identity", "")),
            name=str(raw.get("name", "")),
            protocol=str(raw.get("protocol", "")),
            protocol_label=str(raw.get("protocol_label") or raw.get("protocol", "")),
            source=str(raw.get("source", "")),
            source_tag=str(raw.get("source_tag", "")),
            group=str(raw.get("group", "")),
            airport_identity=str(raw.get("airport_identity", "")),
            server=str(raw.get("server", "")),
            port=str(raw.get("port", "")),
        )

    @staticmethod
    def parse_webtest_line(line: str) -> tuple[str, TestStatus, Optional[int]]:
        """解析 webtest.txt 单行 `<id>><value>` → (id, status, latency)。

        返回 id 为空串表示该行不可解析（调用方应跳过）。
        """
        line = line.strip()
        if not line or ">" not in line:
            return "", TestStatus.UNKNOWN, None
        node_id, value = line.split(">", 1)
        node_id = node_id.strip()
        value = value.strip()
        if not node_id or node_id in _WEBTEST_MARKERS:
            return "", TestStatus.UNKNOWN, None
        if value.isdigit():
            ms = int(value)
            if ms > 0:
                return node_id, TestStatus.SUCCESS, ms
            return node_id, TestStatus.UNKNOWN, None  # 特殊值 0：语义未标注
        mapping = {
            "timeout": TestStatus.TIMEOUT,
            "failed": TestStatus.FAILED,
            "ns": TestStatus.NOT_SUPPORTED,
            "stopped": TestStatus.CANCELLED,
            "canceled": TestStatus.CANCELLED,
        }
        status = mapping.get(value)
        if status is not None:
            return node_id, status, None
        if value == "testing...":
            return node_id, TestStatus.RUNNING, None
        if value.endswith("..."):  # booting... / queued... / waiting...
            return node_id, TestStatus.QUEUED, None
        return node_id, TestStatus.UNKNOWN, None

    @staticmethod
    def parse_webtest_text(text: str) -> dict[str, tuple[TestStatus, Optional[int]]]:
        """解析整个 webtest.txt 内容 → {node_id: (status, latency)}。

        同一节点多行时最后一行生效（交付物 03 §4.3）。
        """
        results: dict[str, tuple[TestStatus, Optional[int]]] = {}
        for line in text.splitlines():
            node_id, status, latency = Node.parse_webtest_line(line)
            if node_id:
                results[node_id] = (status, latency)
        return results

    @staticmethod
    def merge_webtest_results(
        nodes: list["Node"],
        results: dict[str, tuple[TestStatus, Optional[int]]],
        preserve_terminal: bool = False,
    ) -> None:
        """把 webtest 结果按 node_id 合并进节点列表（延迟列数据源）。

        preserve_terminal=True 用于测速过程中的轮询：节点一旦进入终态，
        后续快照中的 QUEUED/RUNNING 不会将其降级，保证进度单调不回退。
        终态之间仍允许更新（例如 timeout → success 的重试结果）。
        """
        for node in nodes:
            entry = results.get(node.node_id)
            if entry is None:
                continue
            if (
                preserve_terminal
                and is_terminal_test_status(node.test_status)
                and not is_terminal_test_status(entry[0])
            ):
                continue
            node.test_status, node.latency_ms = entry


@dataclass
class ConnectivityProbe:
    """插件运行状态探测结果（等价 FancySS Web 后台顶部「插件运行状态」）。

    数据源为 statusctl probe-once / status-tool fancyss 的 legacy 文本
    payload（github: ss_status.sh / status-tool，2026-12-05 路由器实测）：
    `国外链接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;403 ms@@国内连接 【…】 ✓ 13 ms`。
    开启 IPv6 代理时为三检测项：国外IPv4 / 国外IPv6 / 国内连接。

    ok=None 表示等待中/未知（payload 为"等待..."或探测失败）。
    """

    foreign_ok: Optional[bool] = None          # 国外IPv4（或未开 IPv6 时的国外链接）
    foreign_latency_ms: Optional[int] = None
    foreign6_ok: Optional[bool] = None         # 仅开启 IPv6 代理时有值
    foreign6_latency_ms: Optional[int] = None
    china_ok: Optional[bool] = None
    china_latency_ms: Optional[int] = None
    ipv6_mode: bool = False                    # payload 含 国外IPv6 行
    timestamp: str = ""                        # 探测时间戳（路由器本地时间）

    @property
    def complete(self) -> bool:
        """是否解析到任一有效检测行（等待/空 payload 为 False）。"""
        return any(
            ok is not None
            for ok in (self.foreign_ok, self.foreign6_ok, self.china_ok)
        )


@dataclass
class FancyssStatus:
    """Dashboard / 状态栏聚合（Phase 0 交付物 03 §5 + 进程复核扩展）。"""

    ssh_connected: bool = False
    schema: str = ""
    current_node_id: str = ""
    current_node_name: str = ""
    enable_switch: bool = False                   # dbus ss_basic_enable（Web 开关键）
    proxy_state: ProxyState = ProxyState.UNKNOWN   # 进程+端口复核后的实际状态
    xray_pid: Optional[int] = None
    socks_listening: bool = False
    foreign_ok: Optional[bool] = None             # statusctl probe-once（可选）
    domestic_ok: Optional[bool] = None
    latency_ms: Optional[int] = None
    last_updated: str = ""


@dataclass
class NodeDetail:
    """单个节点完整协议配置（dbus fss_node_<id> 解码后的 JSON）。"""

    node_id: str = ""
    name: str = ""
    protocol: str = ""
    server: str = ""
    port: str = ""
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_json(cls, node_id: str, payload: dict) -> "NodeDetail":
        return cls(
            node_id=node_id,
            name=str(payload.get("name", "")),
            protocol=str(payload.get("protocol", "") or payload.get("xray_prot", "")),
            server=str(payload.get("server", "")),
            port=str(payload.get("port", "")),
            raw=payload,
        )


def parse_node_list_json(text: str) -> list[Node]:
    """解析 node-tool list --format json 的输出。"""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("node-tool 输出应为 JSON 数组")
    return [Node.from_list_json(item) for item in data if isinstance(item, dict)]


def parse_xray_address(text: str) -> str:
    """从 xray.json 的 grep 输出中提取首个出站服务器地址（切换复核用）。"""
    for line in text.splitlines():
        match = re.search(r'"address"\s*:\s*"([^"]+)"', line)
        if match:
            return match.group(1)
    return ""
