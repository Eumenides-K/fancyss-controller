"""节点列表查询、排序、分页与测速进度计算（纯函数，便于单元测试）。

设计依据：
- PRD 3.3.5 节点排序：延迟升序 / 延迟降序 / 节点名称；无测速结果节点排在
  已测速节点之后；超时/失败不得显示为 0 ms。
- PRD 3.4.5 进度反馈：总节点数、已完成、成功、失败、排队中、整体进度。
- PRD 3.3.2 节点唯一标识：使用 fancyss 数字 id（操作）与 identity（跨刷新比对），
  本模块只读节点对象，不改变数据来源。

本模块不依赖 Qt，UI 层可以直接使用，也可被 CLI / 测试复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import Iterable, Optional

from models.node import Node, TestStatus

# 排序键（与原型下拉选项一一对应）
SORT_LATENCY_ASC = "latency-asc"
SORT_LATENCY_DESC = "latency-desc"
SORT_NAME = "name"
DEFAULT_SORT = SORT_LATENCY_ASC
DEFAULT_PAGE_SIZE = 20

# 测试终态中"没有可用延迟"的状态（PRD 3.3.5：排在成功节点之后）
_FAILED_STATUSES = {
    TestStatus.TIMEOUT,
    TestStatus.FAILED,
    TestStatus.NOT_SUPPORTED,
}
# 测速过程态（尚在队列中）
_PENDING_STATUSES = {
    TestStatus.QUEUED,
    TestStatus.RUNNING,
    TestStatus.NOT_TESTED,
}
# 无有效延迟（特殊值 0 / 已取消）的终态
_EMPTY_RESULT_STATUSES = {
    TestStatus.UNKNOWN,
    TestStatus.CANCELLED,
}


# ---------------------------------------------------------------------------
# 筛选 / 排序
# ---------------------------------------------------------------------------
def protocol_options(nodes: Iterable[Node]) -> list[tuple[str, str]]:
    """生成协议筛选下拉项：[(显示文本, 筛选值)]，首项为「全部」。

    以实际节点数据为准（不硬编码设备上的协议类型），同协议只出现一次。
    """
    labels: dict[str, str] = {}
    for node in nodes:
        value = (node.protocol or "").strip().lower()
        if not value:
            continue
        labels.setdefault(value, (node.protocol_label or node.protocol or value).strip())
    options = [("全部协议", "all")]
    for value in sorted(labels, key=lambda key: labels[key].casefold()):
        options.append((labels[value], value))
    return options


def filter_nodes(nodes: Iterable[Node], query: str = "", protocol: str = "all") -> list[Node]:
    """按关键字与协议筛选节点。

    - 关键字匹配：节点名称、服务器、端口、协议显示名、订阅组；不区分大小写；
    - protocol="all" 或空串表示不过滤。
    """
    keyword = (query or "").strip().casefold()
    protocol_key = (protocol or "all").strip().lower()
    result: list[Node] = []
    for node in nodes:
        if protocol_key not in ("", "all") and (node.protocol or "").lower() != protocol_key:
            continue
        if keyword:
            haystack = " ".join(
                (
                    node.name,
                    node.server,
                    node.port,
                    node.protocol_label,
                    node.group,
                )
            ).casefold()
            if keyword not in haystack:
                continue
        result.append(node)
    return result


def _latency_rank(node: Node) -> int:
    """排序分组：0=有有效延迟，1=失败/超时，2=无结果，3=未测速/进行中。"""
    if node.test_status is TestStatus.SUCCESS and node.latency_ms is not None:
        return 0
    if node.test_status in _FAILED_STATUSES:
        return 1
    if node.test_status in _EMPTY_RESULT_STATUSES:
        return 2
    return 3


def sort_nodes(nodes: Iterable[Node], sort_key: str = DEFAULT_SORT) -> list[Node]:
    """按指定键排序（返回新列表，不修改输入）。

    - 延迟升序 / 降序：只在成功节点内部比较延迟，其余节点排在后面；
    - 节点名称：按 Unicode casefold 排序，同名时以 node_id 稳定排序。
    """
    items = list(nodes)
    if sort_key == SORT_NAME:
        return sorted(items, key=lambda n: (n.name.casefold(), n.node_id))
    if sort_key == SORT_LATENCY_DESC:
        def desc_key(node: Node):
            rank = _latency_rank(node)
            latency = node.latency_ms if rank == 0 and node.latency_ms is not None else 0
            return (rank, -latency, node.name.casefold(), node.node_id)

        return sorted(items, key=desc_key)

    def asc_key(node: Node):
        rank = _latency_rank(node)
        latency = node.latency_ms if rank == 0 and node.latency_ms is not None else 0
        return (rank, latency, node.name.casefold(), node.node_id)

    return sorted(items, key=asc_key)


# ---------------------------------------------------------------------------
# 分页
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PageSlice:
    """一页节点的切片信息。"""

    nodes: list[Node]
    page: int                 # 1-based
    total_pages: int
    total_items: int
    start_index: int          # 1-based，当前页第一个
    end_index: int            # 1-based，当前页最后一个


def paginate(nodes: list[Node], page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> PageSlice:
    """把列表按页切分；页码越界时自动收敛到有效范围。"""
    size = max(1, int(page_size))
    total = len(nodes)
    total_pages = max(1, ceil(total / size)) if total else 1
    current = min(max(1, int(page)), total_pages)
    start = (current - 1) * size
    end = min(start + size, total)
    return PageSlice(
        nodes=nodes[start:end],
        page=current,
        total_pages=total_pages,
        total_items=total,
        start_index=start + 1 if total else 0,
        end_index=end,
    )


# ---------------------------------------------------------------------------
# 统计 / 测速进度
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NodeStats:
    """节点延迟统计（页脚展示）。"""

    fastest: Optional[Node] = None
    average_ms: Optional[int] = None
    measured_count: int = 0


def latency_stats(nodes: Iterable[Node]) -> NodeStats:
    """计算已成功测速节点的最快节点与平均延迟。"""
    measured = [
        node
        for node in nodes
        if node.test_status is TestStatus.SUCCESS and node.latency_ms is not None
    ]
    if not measured:
        return NodeStats()
    fastest = min(measured, key=lambda n: (n.latency_ms or 0, n.name.casefold()))
    average = round(sum(node.latency_ms or 0 for node in measured) / len(measured))
    return NodeStats(fastest=fastest, average_ms=average, measured_count=len(measured))


@dataclass(frozen=True)
class SpeedTestProgress:
    """测速进度概览（PRD 3.4.5）。"""

    total: int = 0
    tested: int = 0
    success: int = 0
    failed: int = 0
    cancelled: int = 0
    unknown: int = 0
    running: int = 0
    queued: int = 0
    remaining: int = 0
    percent: int = 0

    @property
    def completed(self) -> bool:
        """所有节点都进入终态（或总数未知时的保守判断）。"""
        return self.total > 0 and self.tested >= self.total


def compute_progress(nodes: Iterable[Node]) -> SpeedTestProgress:
    """根据节点当前测速状态计算进度。

    进度以「节点状态」为准而不是 webtest.txt 行数，避免文件写入时序
    导致进度回退。`remaining` 包含排队中、测速中与尚未开始的节点。
    """
    total = 0
    tested = 0
    success = 0
    failed = 0
    cancelled = 0
    unknown = 0
    running = 0
    queued = 0

    for node in nodes:
        total += 1
        status = node.test_status
        if status is TestStatus.SUCCESS:
            tested += 1
            success += 1
        elif status in _FAILED_STATUSES:
            tested += 1
            failed += 1
        elif status is TestStatus.CANCELLED:
            tested += 1
            cancelled += 1
        elif status is TestStatus.UNKNOWN:
            tested += 1
            unknown += 1
        elif status is TestStatus.RUNNING:
            running += 1
        elif status is TestStatus.QUEUED:
            queued += 1
        else:  # NOT_TESTED
            pass

    remaining = max(0, total - tested)
    percent = min(100, round(tested * 100 / total)) if total else 0
    return SpeedTestProgress(
        total=total,
        tested=tested,
        success=success,
        failed=failed,
        cancelled=cancelled,
        unknown=unknown,
        running=running,
        queued=queued,
        remaining=remaining,
        percent=percent,
    )