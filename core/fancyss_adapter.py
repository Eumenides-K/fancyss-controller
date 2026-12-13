"""FancySS 适配层（PRD 2.4 / A.3 约束 3、4；Phase 0 交付物 01 §4-§5）。

所有 FancySS 特有的远端命令集中在本模块，业务层与 UI 层不得直接拼接 SSH 命令。

关键实现原则（Phase 0 实测结论，交付物 01 §8 / 04 §5）：
1. 一律使用绝对路径（路由器默认 PATH 不含 /koolshare/bin）；
2. 所有状态变更类操作（切换/启停/测速）之后必须独立连接复核实际状态，
   不依赖命令返回值与 stdout（后台化/kill 场景 stdout 会丢失）；
3. 当前节点权威键 = dbus `fss_node_current`（schema 2），
   禁止使用 `node-tool current-env` 无参输出（实测返回错误 ID）；
4. 延迟数据仅存在于 /tmp/upload/webtest.txt，从该文件合并（节点 JSON 无 latency）；
5. 测速结果特殊值 `0` 按未知处理；
6. 切换失败（如 hysteria2 字段校验失败）会导致服务整体关闭且引用已变更 ——
   切换后复核失败时自动回滚到原节点；
7. stop 不修改 ss_basic_enable —— 开关键与运行状态是两个独立状态，
   运行状态以进程 + 端口复核为准。

Phase 0 §4.7 修正：批量测速的统一入口是 ss_webtest.sh（ws_start_batch 等），
webtestctl / webtest-tool 是其内部后端，本客户端不直接调用。
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from app import constants as C
from core.ssh_client import SshClient, SshError
from models.node import (
    ConnectivityProbe,
    FancyssStatus,
    Node,
    NodeDetail,
    ProxyState,
    TestStatus,
    parse_node_list_json,
    parse_xray_address,
)
from utils.logger import get_logger

logger = get_logger(__name__)

# fancyss 运行日志（Phase 0 交付物 01 §2.2：/tmp 运行时文件，随路由器重启消失）
FANCYSS_LOG_FILE = "/tmp/upload/ss_log.txt"


# ---------------------------------------------------------------------------
# 异常类型
# ---------------------------------------------------------------------------
class FancyssError(Exception):
    """FancySS 适配层失败基类，message 面向用户展示。"""


class FancyssEnvError(FancyssError):
    """环境检测未完成或不支持当前环境。"""


class FancyssDataError(FancyssError):
    """远端返回的数据不完整或无法解析。"""


class SwitchNodeError(FancyssError):
    """节点切换失败（含自动回滚结果信息）。"""

    def __init__(self, message: str, result: "SwitchResult"):
        super().__init__(message)
        self.result = result


class SpeedTestBusyError(FancyssError):
    """已有批量测速任务在进行中（PRD 3.4.7 同一时间只允许一个任务）。"""


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class FancyssEnv:
    """FancySS 环境检测结果（Phase 1 核心交付）。"""

    reachable: bool = False
    version: str = ""                  # /koolshare/ss/version，如 "3.5.30"
    schema: str = ""                   # dbus fss_data_schema，如 "2"
    product: str = ""                  # nvram productid，如 "TUF-BE3600"
    arch: str = ""                     # uname -m，如 "aarch64"
    node_tool_available: bool = False
    statusctl_available: bool = False
    config_script_available: bool = False
    webtest_script_available: bool = False
    supported: bool = False            # 版本 3.x + schema 2 + 关键工具齐备
    version_verified: bool = False     # 是否为已实机验证过的版本（3.5.30）
    error: str = ""
    probed_at: str = ""

    def describe(self) -> str:
        parts = []
        if self.product:
            parts.append(self.product)
        if self.version:
            parts.append(f"FancySS v{self.version}")
        if self.schema:
            parts.append(f"schema {self.schema}")
        if self.arch:
            parts.append(self.arch)
        return " · ".join(parts) if parts else "未知设备"


@dataclass
class NodeView:
    """一次节点读取的完整视图（单次 SSH 组合命令获得）。"""

    nodes: list[Node] = field(default_factory=list)
    current_node_id: str = ""
    webtest_results: dict[str, tuple[TestStatus, Optional[int]]] = field(default_factory=dict)
    last_test_time: str = ""           # dbus ss_basic_webtest_ts（上次测速完成时间）


@dataclass
class SpeedTestSnapshot:
    """批量测速进度/结果快照（单次 SSH 组合命令获得）。"""

    running: bool = False              # /tmp/webtest.lock 存在
    finished: bool = False             # webtest.txt 出现 stop>stop
    results: dict[str, tuple[TestStatus, Optional[int]]] = field(default_factory=dict)
    last_finished_at: str = ""         # dbus ss_basic_webtest_ts
    raw_line_count: int = 0


@dataclass
class SwitchResult:
    """节点切换结果（含复核与回滚信息）。"""

    success: bool = False
    message: str = ""
    fancyss_message: str = ""          # fancyss 原生输出摘录（含错误文案）
    rolled_back: bool = False
    state_unknown: bool = False        # SSH 中断等场景：实际状态未能确认
    new_current_id: str = ""
    proxy_running: bool = False
    address_match: Optional[bool] = None


@dataclass
class SpeedTestStartResult:
    started: bool = False
    message: str = ""


@dataclass
class RouterMetrics:
    """路由器系统指标（Linux 标准 /proc 接口，只读，非 fancyss 接口）。

    - load1：1 分钟负载（/proc/loadavg 首字段）；
    - cores：CPU 核心数（/proc/cpuinfo processor 行计数）；
    - mem_total_mb / mem_used_mb / mem_used_pct：由 /proc/meminfo 计算；
    - uptime_seconds：/proc/uptime 首字段。
    """

    load1: float = 0.0
    cores: int = 1
    mem_total_mb: int = 0
    mem_used_mb: int = 0
    mem_used_pct: int = 0
    uptime_seconds: float = 0.0

    @property
    def load_pct(self) -> int:
        """CPU 负载百分比（load1 / cores，仅用于仪表盘进度条展示）。"""
        if self.cores <= 0:
            return 0
        return min(100, int(self.load1 / self.cores * 100))

    @property
    def uptime_text(self) -> str:
        seconds = int(self.uptime_seconds)
        days, seconds = divmod(seconds, 86400)
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)
        if days:
            return f"{days}天 {hours}小时 {minutes}分"
        if hours:
            return f"{hours}小时 {minutes}分 {seconds}秒"
        return f"{minutes}分 {seconds}秒"


# ---------------------------------------------------------------------------
# 远端组合命令模板（全部只读或调用 fancyss 原生脚本；无任何文件写删）
# ---------------------------------------------------------------------------
_CMD_DETECT_ENV = (
    f"echo FSS-V1\n"
    f"cat {C.FILE_VERSION}\n"
    f"echo\n"
    f"echo FSS-V2\n"
    f"dbus get fss_data_schema\n"
    f"echo\n"
    f"echo FSS-V3\n"
    f"nvram get productid\n"
    f"echo\n"
    f"echo FSS-V4\n"
    f"uname -m\n"
    f"echo\n"
    f"echo FSS-V5\n"
    f"ls {C.TOOL_NODE} {C.TOOL_STATUSCTL} {C.SCRIPT_CONFIG} {C.SCRIPT_WEBTEST}\n"
    f"echo\n"
    f"echo FSS-END"
)

_CMD_NODE_VIEW = (
    f"echo FSS-CUR\n"
    f"dbus get fss_node_current\n"
    f"echo\n"
    f"echo FSS-LIST\n"
    f"{C.TOOL_NODE} list --format json\n"
    f"echo\n"
    f"echo FSS-WT\n"
    f"cat {C.FILE_WEBTEST_TXT}\n"
    f"echo\n"
    f"echo FSS-TS\n"
    f"dbus get ss_basic_webtest_ts\n"
    f"echo\n"
    f"echo FSS-END"
)

_CMD_STATUS = (
    f"echo FSS-EN\n"
    f"dbus get ss_basic_enable\n"
    f"echo\n"
    f"echo FSS-PS\n"
    f"ps | grep xray | grep -v grep\n"
    f"echo\n"
    f"echo FSS-NET\n"
    f"netstat -nlp | grep -w {C.XRAY_SOCKS_PORT}\n"
    f"echo\n"
    f"echo FSS-END"
)

_CMD_VERIFY_SWITCH = (
    f"echo FSS-CUR\n"
    f"dbus get fss_node_current\n"
    f"echo\n"
    f"echo FSS-ADDR\n"
    f"grep '\"address\"' {C.FILE_XRAY_CONFIG}\n"
    f"echo\n"
    f"echo FSS-PS\n"
    f"ps | grep xray | grep -v grep\n"
    f"echo\n"
    f"echo FSS-END"
)

# 插件运行状态：一次读取探测所需的 dbus 配置（2026-12-05 路由器实测键名，
# 与 ss_status.sh / ss_status_daemon.sh 取值逻辑一致；空值由适配层补默认）。
_CMD_PROBE_CONFIG = (
    "echo FSS-PMODE\n"
    "dbus get ss_basic_status_mode\n"
    "echo\n"
    "echo FSS-PFAILOVER\n"
    "dbus get ss_failover_enable\n"
    "echo\n"
    "echo FSS-PIPV6\n"
    "dbus get ss_basic_proxy_ipv6\n"
    "echo\n"
    "echo FSS-PCURL\n"
    "dbus get ss_basic_curl\n"
    "echo\n"
    "echo FSS-PFURL\n"
    "dbus get ss_basic_furl\n"
    "echo\n"
    "echo FSS-END"
)

# 一次性探测（对齐 ss_status.sh refresh_payload_once）：IPv6 关闭时外链
# 检测走路由器本机 xray 的 socks5 入站（127.0.0.1:23456）；开启时两项
# 均走透明代理链路，不传 --foreign-proxy。
_CMD_PROBE_ONCE_TMPL = (
    f"{C.TOOL_STATUS_TOOL} fancyss"
    " --china-url {china}"
    " --foreign-url {foreign}"
    " --proxy-ipv6 {ipv6}"
    "{proxy_suffix}"
)


def _valid_probe_url(url: str) -> bool:
    """dbus 中的检测 URL 合法性（http/https 前缀，防注入/坏值）。"""
    return url.startswith("http://") or url.startswith("https://")

_CMD_SPEEDTEST_SNAPSHOT = (
    f"echo FSS-LOCK\n"
    f"ls {C.FILE_WEBTEST_LOCK}\n"
    f"echo\n"
    f"echo FSS-TXT\n"
    f"cat {C.FILE_WEBTEST_TXT}\n"
    f"echo\n"
    f"echo FSS-TS\n"
    f"dbus get ss_basic_webtest_ts\n"
    f"echo\n"
    f"echo FSS-END"
)

# 路由器系统指标：Linux 标准 /proc 接口（只读，与 fancyss 无关，不属受限接口）
_CMD_ROUTER_METRICS = (
    "echo FSS-LOAD\n"
    "cat /proc/loadavg\n"
    "echo\n"
    "echo FSS-CORES\n"
    "grep -c processor /proc/cpuinfo\n"
    "echo\n"
    "echo FSS-MEM\n"
    "cat /proc/meminfo\n"
    "echo\n"
    "echo FSS-UP\n"
    "cat /proc/uptime\n"
    "echo\n"
    "echo FSS-END"
)


def _switch_set_command(node_id: str) -> str:
    """更新当前节点引用（Phase 0 §4.3 ①：原生函数同步写三个键）。"""
    return f'sh -c "{C.NODE_LIB_SOURCES}; fss_set_current_node_id {node_id}"'


def _apply_command() -> str:
    """应用配置并生效（Phase 0 §4.3 ②：等价 Web 端保存）。"""
    return f"sh {C.SCRIPT_CONFIG} start"


_CMD_ADDRESS_ONLY = f"grep '\"address\"' {C.FILE_XRAY_CONFIG}"

# fancyss 原生输出中表示切换失败/服务被关闭的特征（Phase 0 T3-2 实测）
_APPLY_FAILURE_MARKERS = ("错误！", "自动关闭", "已完全关闭")


# ---------------------------------------------------------------------------
# 解析辅助（纯函数，单元测试覆盖）
# ---------------------------------------------------------------------------
def parse_sections(stdout: str, markers: list[str]) -> dict[str, str]:
    """把带 `echo <marker>` 分隔的远端输出切分为 {marker: 段内容}。"""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if stripped in markers:
            if current is not None:
                sections[current] = "\n".join(buffer)
            current = stripped
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer)
    return sections


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


# 插件运行状态 payload 行格式（2026-12-05 路由器实测，status-tool legacy 输出）：
#   `国外链接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;403 ms` （成功）
#   `国外链接 【…】 <font color="#FF0000">X</font>`        （失败，HTML 红色 X）
#   `国外链接 【…】：等待...`                              （socks 未就绪/启动中）
# 开启 IPv6 代理时为三检测项：国外IPv4 / 国外IPv6 / 国内连接。
_PROBE_LINE_RE = re.compile(
    r"^(国外链接|国外IPv4|国外IPv6|国内连接)\s*【([^】]+)】\s*[:：]?\s*(.*)$"
)
_PROBE_LABELS = ("国外链接", "国外IPv4", "国外IPv6", "国内连接")


def parse_connectivity_payload(text: str) -> ConnectivityProbe:
    """解析 statusctl probe-once / status-tool fancyss / 状态缓存的 legacy 文本。

    输出为 ConnectivityProbe（含 IPv6 三行模式与时间戳）；无法识别的段
    （如故障转移缓存尾部的 @@心跳标记）被忽略。等待态行 ok=None。
    纯函数，单元测试覆盖。
    """
    probe = ConnectivityProbe()
    for raw in text.replace("&nbsp;", " ").split("@@"):
        line = re.sub(r"<[^>]+>", "", raw).strip()  # 去 HTML 标签（失败红色 X）
        match = _PROBE_LINE_RE.match(line)
        if not match:
            continue
        label, stamp, tail = match.groups()
        if not probe.timestamp:
            probe.timestamp = stamp
        ok: Optional[bool] = None
        latency: Optional[int] = None
        if "✓" in tail:
            ok = True
            latency_match = re.search(r"(\d+)\s*ms", tail)
            if latency_match:
                latency = int(latency_match.group(1))
        elif "X" in tail or "✗" in tail:
            ok = False
        if label == "国外链接":
            probe.foreign_ok, probe.foreign_latency_ms = ok, latency
        elif label == "国外IPv4":
            probe.ipv6_mode = True
            probe.foreign_ok, probe.foreign_latency_ms = ok, latency
        elif label == "国外IPv6":
            probe.ipv6_mode = True
            probe.foreign6_ok, probe.foreign6_latency_ms = ok, latency
        else:  # 国内连接
            probe.china_ok, probe.china_latency_ms = ok, latency
    return probe


def parse_probe_output(text: str) -> tuple[Optional[bool], Optional[bool], Optional[int]]:
    """解析 probe 输出 → (国外可用, 国内可用, 国外延迟 ms)（三项便捷视图）。

    样例（Phase 0 T4-3）：
    国外链接 【2026-11-20 17:13:36】 ✓&nbsp;&nbsp;185 ms@@国内连接 【...】 ✓ 6 ms
    """
    probe = parse_connectivity_payload(text)
    return probe.foreign_ok, probe.china_ok, probe.foreign_latency_ms


def parse_xray_pid(ps_text: str) -> Optional[int]:
    """从 ps 输出提取主代理 xray 进程 PID（排除 grep 与测速专用 wt-xray）。"""
    for line in ps_text.splitlines():
        if "xray" not in line:
            continue
        lowered = line.lower()
        if "grep" in lowered or "wt-xray" in lowered:
            continue
        if C.XRAY_MAIN_MARKER not in line and "xray run" not in lowered:
            continue
        tokens = line.split()
        for token in tokens:
            if token.isdigit():
                return int(token)
    return None


def parse_socks_listening(netstat_text: str) -> bool:
    return f":{C.XRAY_SOCKS_PORT}" in netstat_text and "LISTEN" in netstat_text.upper()


def parse_router_metrics_output(
    loadavg: str,
    cores_text: str,
    meminfo: str,
    uptime_text: str,
) -> RouterMetrics:
    """解析 /proc 组合命令输出 → RouterMetrics（纯函数，单元测试覆盖）。

    样例：
    - loadavg："0.42 0.35 0.31 2/150 3220"
    - cores_text："4"
    - meminfo：多行 "MemTotal:       1024320 kB" 风格
    - uptime_text："410352.45 1234567.89"
    """
    metrics = RouterMetrics()
    try:
        metrics.load1 = float(loadavg.split()[0])
    except (IndexError, ValueError):
        metrics.load1 = 0.0
    try:
        cores = int(cores_text.strip())
        metrics.cores = cores if cores > 0 else 1
    except ValueError:
        metrics.cores = 1

    mem: dict[str, int] = {}
    for line in meminfo.splitlines():
        parts = line.split(":", 1)
        if len(parts) != 2:
            continue
        key = parts[0].strip()
        value = parts[1].strip().split()[0]
        if value.isdigit():
            mem[key] = int(value)  # 单位 kB
    total_kb = mem.get("MemTotal", 0)
    available_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    if total_kb > 0:
        metrics.mem_total_mb = total_kb // 1024
        used_kb = max(0, total_kb - available_kb)
        metrics.mem_used_mb = used_kb // 1024
        metrics.mem_used_pct = int(used_kb * 100 / total_kb)

    try:
        metrics.uptime_seconds = float(uptime_text.split()[0])
    except (IndexError, ValueError):
        metrics.uptime_seconds = 0.0
    return metrics


# ---------------------------------------------------------------------------
# 适配器
# ---------------------------------------------------------------------------
class FancySSAdapter:
    """FancySS 3.x 原生能力的 SSH 适配器（PRD 2.4 接口的实机映射实现）。"""

    def __init__(self, ssh_client: SshClient) -> None:
        self.ssh = ssh_client
        self._env: Optional[FancyssEnv] = None

    # ------------------------------------------------------------- 环境检测
    def detect_environment(self) -> FancyssEnv:
        """启动时环境探测（PRD 4.1 Phase 1 任务 7）。

        单次组合命令读取：插件版本、数据 schema、设备型号、CPU 架构、关键工具存在性。
        只读操作，不改变路由器任何状态。
        """
        result = self.ssh.run(_CMD_DETECT_ENV, timeout=C.TIMEOUT_QUICK)
        env = parse_env_output(result.stdout)
        self._env = env
        if env.version:
            logger.info(
                "FancySS 环境检测完成：版本 %s，schema %s，设备 %s（%s）",
                env.version, env.schema or "未知", env.product or "未知", env.arch or "未知",
            )
        if not env.supported:
            logger.warning("当前 FancySS 环境未通过适配验证：%s", env.error or "原因未知")
        return env

    @property
    def env(self) -> Optional[FancyssEnv]:
        return self._env

    def _require_env(self) -> FancyssEnv:
        if self._env is None:
            raise FancyssEnvError("尚未完成 FancySS 环境检测，请先连接路由器。")
        return self._env

    def _require_supported(self) -> None:
        env = self._require_env()
        if not env.supported:
            raise FancyssEnvError(
                f"当前路由器环境不满足适配要求（{env.error or 'FancySS 不可用'}），"
                "已禁用远程操作。"
            )

    # ------------------------------------------------------------- 状态读取
    def probe_connectivity(self) -> ConnectivityProbe:
        """插件运行状态探测（复刻 FancySS Web 后台顶部状态的原生链路）。

        模式分流与 fancyss ss_status.sh 语义一致（docs/reference 设计文档）：
        1. ss_failover_enable=1（故障转移）：后台 daemon 周期探测写缓存，
           前端只读缓存文件，绝不主动触发真实探测；
        2. ss_basic_status_mode=once：status-tool fancyss 一次性探测；
        3. 默认 serve：statusctl probe-once 按需探测；serve 不可用时
           退到一次性探测（不重启 serve，避免改变路由器运行状态）；
        4. 全部失败：读 serve/daemon 维护的 legacy 缓存兜底。

        返回的探测不抛业务异常——链路彻底失败时返回空 probe（ok 全 None，
        UI 显示未知），与 Web 后台等待态一致。
        """
        self._require_supported()
        config = self.ssh.run(_CMD_PROBE_CONFIG, timeout=C.TIMEOUT_QUICK)
        sections = parse_sections(
            config.stdout, ["FSS-PMODE", "FSS-PFAILOVER", "FSS-PIPV6", "FSS-PCURL", "FSS-PFURL", "FSS-END"]
        )
        _require_sections(
            sections, ["FSS-PMODE", "FSS-PFAILOVER", "FSS-PIPV6", "FSS-PCURL", "FSS-PFURL"], "运行状态配置"
        )
        mode = _first_line(sections["FSS-PMODE"])
        failover = _first_line(sections["FSS-PFAILOVER"])
        ipv6 = "1" if _first_line(sections["FSS-PIPV6"]) == "1" else "0"
        china_url = _first_line(sections["FSS-PCURL"])
        china_url = china_url if _valid_probe_url(china_url) else C.DEFAULT_CHINA_URL
        foreign_url = _first_line(sections["FSS-PFURL"])
        foreign_url = foreign_url if _valid_probe_url(foreign_url) else C.DEFAULT_FOREIGN_URL

        # ① 故障转移：只读后台缓存（含尾部 @@心跳标记，解析器自动忽略）
        if failover == "1":
            cache = self.ssh.run(f"cat {C.FILE_STATUS_CACHE}", timeout=C.TIMEOUT_QUICK)
            probe = parse_connectivity_payload(cache.stdout)
            if probe.complete:
                return probe

        # ② 默认 serve：statusctl 按需探测（Web 后台同一入口）
        if failover != "1" and mode != "once":
            result = self.ssh.run(f"{C.TOOL_STATUSCTL} probe-once", timeout=C.TIMEOUT_QUICK)
            probe = parse_connectivity_payload(result.stdout)
            if probe.complete:
                return probe

        # ③ once 模式 / serve 兜底：一次性探测（原生兼容路径）
        proxy_suffix = (
            "" if ipv6 == "1" else f" --foreign-proxy socks5://127.0.0.1:{C.XRAY_SOCKS_PORT}"
        )
        command = _CMD_PROBE_ONCE_TMPL.format(
            china=china_url, foreign=foreign_url, ipv6=ipv6, proxy_suffix=proxy_suffix
        )
        result = self.ssh.run(command, timeout=C.TIMEOUT_QUICK)
        probe = parse_connectivity_payload(result.stdout)
        if probe.complete:
            return probe

        # ④ 最终兜底：serve/daemon 维护的 legacy 前端缓存
        cache = self.ssh.run(f"cat {C.FILE_STATUS_FRONT_CACHE}", timeout=C.TIMEOUT_QUICK)
        return parse_connectivity_payload(cache.stdout)

    def get_status(self, include_connectivity: bool = False) -> FancyssStatus:
        """获取代理服务状态（PRD 2.4 get_status 映射：交付物 01 §5）。

        运行状态以「进程 + 端口」复核为准；ss_basic_enable 仅作为 Web 开关键单独返回。
        include_connectivity=True 时额外执行插件运行状态探测（probe_connectivity，
        随插件状态模式分流，耗时 1~3 秒）。
        """
        self._require_supported()
        result = self.ssh.run(_CMD_STATUS)
        sections = parse_sections(result.stdout, ["FSS-EN", "FSS-PS", "FSS-NET", "FSS-END"])
        _require_sections(sections, ["FSS-EN", "FSS-PS", "FSS-NET"], "运行状态")

        enable_text = _first_line(sections["FSS-EN"])
        pid = parse_xray_pid(sections["FSS-PS"])
        listening = parse_socks_listening(sections["FSS-NET"])

        status = FancyssStatus(
            enable_switch=enable_text.strip() == "1",
            proxy_state=ProxyState.RUNNING if pid else ProxyState.STOPPED,
            xray_pid=pid,
            socks_listening=listening,
        )
        if include_connectivity:
            probe = self.probe_connectivity()
            status.foreign_ok = probe.foreign_ok
            status.domestic_ok = probe.china_ok
            status.latency_ms = probe.foreign_latency_ms
        logger.debug(
            "状态读取完成：enable=%s proxy=%s pid=%s port=%s",
            status.enable_switch, status.proxy_state.value, pid, listening,
        )
        return status

    def get_current_node_id(self) -> str:
        """读取当前节点 ID（schema2 权威键 fss_node_current，交付物 01 §4.2）。"""
        self._require_supported()
        result = self.ssh.run("dbus get fss_node_current", timeout=C.TIMEOUT_QUICK)
        return result.stdout.strip()

    def get_node_detail(self, node_id: str) -> Optional[NodeDetail]:
        """读取单节点完整协议配置（dbus fss_node_<id>，base64 JSON）。"""
        self._require_supported()
        _validate_node_id(node_id)
        result = self.ssh.run(
            f"dbus get fss_node_{node_id} | base64 -d", timeout=C.TIMEOUT_QUICK
        )
        text = result.stdout.strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
        except ValueError:
            raise FancyssDataError(f"节点 {node_id} 的详情数据无法解析。") from None
        if not isinstance(payload, dict):
            raise FancyssDataError(f"节点 {node_id} 的详情数据格式异常。")
        detail = NodeDetail.from_json(node_id, payload)
        if not detail.protocol:
            detail.protocol = str(payload.get("xray_prot", ""))
        return detail

    def get_nodes(self) -> NodeView:
        """读取节点全集 + 当前节点 + 最近测速结果（单次 SSH 组合命令）。

        返回的 Node 列表已合并 webtest 延迟；is_current 标记由调用方按
        current_node_id 设置（保持数据与展示分离）。
        """
        self._require_supported()
        result = self.ssh.run(_CMD_NODE_VIEW)
        sections = parse_sections(
            result.stdout, ["FSS-CUR", "FSS-LIST", "FSS-WT", "FSS-TS", "FSS-END"]
        )
        _require_sections(sections, ["FSS-CUR", "FSS-LIST"], "节点列表")

        current_id = _first_line(sections["FSS-CUR"])
        list_text = sections["FSS-LIST"].strip()
        if not list_text:
            raise FancyssDataError("路由器未返回节点列表数据（node-tool 输出为空）。")
        try:
            nodes = parse_node_list_json(list_text)
        except ValueError as exc:
            raise FancyssDataError(f"节点列表解析失败：{exc}") from exc

        webtest_results = Node.parse_webtest_text(sections.get("FSS-WT", ""))
        Node.merge_webtest_results(nodes, webtest_results)
        for node in nodes:
            node.is_current = node.node_id == current_id
        view = NodeView(
            nodes=nodes,
            current_node_id=current_id,
            webtest_results=webtest_results,
            last_test_time=_first_line(sections.get("FSS-TS", "")),
        )
        logger.info("节点读取完成：共 %d 个，当前节点 ID=%s", len(nodes), current_id or "无")
        return view

    def get_speed_test_snapshot(self) -> SpeedTestSnapshot:
        """读取批量测速进度/结果快照（只读；交付物 01 §4.6）。"""
        self._require_supported()
        result = self.ssh.run(_CMD_SPEEDTEST_SNAPSHOT)
        sections = parse_sections(
            result.stdout, ["FSS-LOCK", "FSS-TXT", "FSS-TS", "FSS-END"]
        )
        _require_sections(sections, ["FSS-LOCK", "FSS-TXT"], "测速快照")

        running = "webtest.lock" in sections["FSS-LOCK"]
        txt = sections["FSS-TXT"]
        results = Node.parse_webtest_text(txt)
        finished = "stop>stop" in txt
        snapshot = SpeedTestSnapshot(
            running=running,
            finished=finished,
            results=results,
            last_finished_at=_first_line(sections.get("FSS-TS", "")),
            raw_line_count=len([ln for ln in txt.splitlines() if ln.strip()]),
        )
        return snapshot

    # ------------------------------------------------------------- 节点切换
    def switch_node(self, node_id: str) -> SwitchResult:
        """切换当前节点（Phase 0 §4.3 两步法 + 强制复核 + 失败回滚）。

        流程（交付物 04 §5.2 + Phase 3 P1/P3）：
        预检查（当前节点 no-op / 测速互斥 / 节点存在 / hysteria2 速度缺失时
        静默补不限速默认值）→ fss_set_current_node_id → ss_config.sh start →
        复核（引用 + 进程 + 运行时配置）→ 失败时回滚原节点。
        """
        self._require_supported()
        _validate_node_id(node_id)

        # --- 预检查 0：目标是否已是当前节点
        original_id = self.get_current_node_id()
        if original_id == node_id:
            return SwitchResult(
                success=True,
                message="目标节点已是当前节点，无需切换。",
                new_current_id=node_id,
            )

        # --- 预检查 1：测速互斥（Phase 3 P3：测速中切换会终止整轮测速）
        self._ensure_no_speed_test("切换节点")

        # --- 预检查 2：目标节点存在
        exists = self.ssh.run(
            f"{C.TOOL_NODE} list --ids {node_id} --format json", timeout=C.TIMEOUT_QUICK
        )
        try:
            found = parse_node_list_json(exists.stdout.strip() or "[]")
        except ValueError:
            found = []
        if not found:
            return SwitchResult(
                success=False,
                message=f"节点 {node_id} 不存在，可能已被订阅更新移除，请刷新节点列表。",
                state_unknown=False,
                new_current_id=original_id,
            )

        # --- 预检查 3：hysteria2 节点速度字段自动补全（Phase 0 R1 / Phase 3 P1 终版）
        # 协议以列表接口为准（节点 JSON 内无 protocol 字段）；速度缺失/非法时
        # 静默写入不限速默认值后继续切换（无需用户确认，2026-12-02 用户决策）。
        self._ensure_hy2_speed(node_id, found[0].protocol)

        target_name = found[0].name
        target_server = found[0].server

        # --- ① 更新节点引用（原生函数）
        logger.info("节点切换开始：%s → %s（%s）", original_id or "无", node_id, target_name)
        set_result = self.ssh.run(_switch_set_command(node_id), timeout=C.TIMEOUT_QUICK)
        if "error" in set_result.stdout.lower() and "fss_set_current_node_id" in set_result.stdout:
            return SwitchResult(
                success=False,
                message=f"节点引用更新失败：{set_result.stdout.strip()[:200]}",
                new_current_id=original_id,
            )

        # --- ② 应用生效（等价 Web 端保存，实测 15~25 秒）
        try:
            apply_result = self.ssh.run(_apply_command(), timeout=C.TIMEOUT_APPLY)
            apply_output = apply_result.stdout
        except SshError as exc:
            # 切换期间 SSH 中断：不盲目重试（PRD 3.6），引用可能已变更
            logger.error("切换应用阶段 SSH 失败：%s", exc)
            return SwitchResult(
                success=False,
                message=f"切换过程中连接中断，路由器实际状态未知，请稍后刷新核对。\n{exc}",
                state_unknown=True,
                new_current_id=node_id,
            )

        fancyss_message = _extract_fancyss_log(apply_output)

        # --- ③ 复核：引用 + 进程 + 运行时配置
        try:
            verify = self._read_switch_verify()
        except SshError as exc:
            logger.error("切换后复核 SSH 失败：%s", exc)
            return SwitchResult(
                success=False,
                message=f"切换已执行但复核失败，实际状态未知，请刷新核对。\n{exc}",
                state_unknown=True,
                rolled_back=False,
                new_current_id=node_id,
            )

        failed_marker = any(marker in apply_output for marker in _APPLY_FAILURE_MARKERS)
        current_ok = verify.current_id == node_id
        proxy_running = verify.pid is not None
        address = verify.address
        address_match: Optional[bool] = None
        if target_server and address:
            address_match = address == target_server
            if not address_match:
                logger.warning(
                    "运行时出站地址与目标节点不一致：xray=%s node=%s", address, target_server
                )

        if not failed_marker and current_ok and proxy_running:
            result = SwitchResult(
                success=True,
                message=f"已切换至：{target_name}",
                fancyss_message=fancyss_message,
                new_current_id=node_id,
                proxy_running=True,
                address_match=address_match,
            )
            logger.info("节点切换成功：%s（复核一致，出站地址 %s）", target_name, address)
            return result

        # --- ④ 失败：回滚原节点（Phase 0 T3-2：失败会关闭整个服务且引用已变更）
        reason = _switch_failure_reason(failed_marker, current_ok, proxy_running, apply_output)
        logger.warning("节点切换失败（%s），开始回滚到节点 %s", reason, original_id or "原节点")
        rollback = self._rollback_node(original_id)
        if rollback is None:
            raise SwitchNodeError(
                f"节点切换失败，且回滚时连接中断，路由器实际状态未知，请尽快刷新核对。\n"
                f"失败原因：{reason}",
                SwitchResult(
                    success=False,
                    message=reason,
                    fancyss_message=fancyss_message,
                    rolled_back=False,
                    state_unknown=True,
                    new_current_id=node_id,
                ),
            )
        if not rollback:
            raise SwitchNodeError(
                f"节点切换失败且回滚未能恢复服务，请打开 FancySS Web 管理页检查。\n"
                f"失败原因：{reason}\n{fancyss_message}",
                SwitchResult(
                    success=False,
                    message=reason,
                    fancyss_message=fancyss_message,
                    rolled_back=True,
                    state_unknown=True,
                    new_current_id=original_id,
                ),
            )
        logger.info("已回滚到节点 %s，服务已恢复运行", original_id)
        raise SwitchNodeError(
            f"节点切换失败，已自动恢复到原节点。\n失败原因：{reason}\n{fancyss_message}",
            SwitchResult(
                success=False,
                message=reason,
                fancyss_message=fancyss_message,
                rolled_back=True,
                new_current_id=original_id,
                proxy_running=True,
            ),
        )

    def _rollback_node(self, original_id: str) -> Optional[bool]:
        """回滚到原节点并恢复服务。返回 True=恢复成功，False=恢复失败，None=连接中断。

        Phase 3 P2 修复：切换失败路径中 fancyss 会把 ss_basic_enable 置 0
        （校验失败自动关服），回滚 apply 前先条件恢复开关键，
        与 start_proxy/restart_proxy 的恢复分支保持一致。
        """
        if not original_id:
            return False
        try:
            enable = self.ssh.run("dbus get ss_basic_enable", timeout=C.TIMEOUT_QUICK)
            if enable.stdout.strip() != "1":
                self.ssh.run("dbus set ss_basic_enable=1", timeout=C.TIMEOUT_QUICK)
                logger.info(
                    "回滚前检测到 ss_basic_enable=0，已恢复为 1（fancyss 原生开关键）"
                )
            self.ssh.run(_switch_set_command(original_id), timeout=C.TIMEOUT_QUICK)
            self.ssh.run(_apply_command(), timeout=C.TIMEOUT_APPLY)
            verify = self._read_switch_verify()
        except SshError as exc:
            logger.error("回滚过程 SSH 失败：%s", exc)
            return None
        return verify.current_id == original_id and verify.pid is not None

    def _read_switch_verify(self) -> "_SwitchVerify":
        result = self.ssh.run(_CMD_VERIFY_SWITCH)
        sections = parse_sections(
            result.stdout, ["FSS-CUR", "FSS-ADDR", "FSS-PS", "FSS-END"]
        )
        _require_sections(sections, ["FSS-CUR", "FSS-PS"], "切换复核")
        return _SwitchVerify(
            current_id=_first_line(sections["FSS-CUR"]),
            address=parse_xray_address(sections.get("FSS-ADDR", "")),
            pid=parse_xray_pid(sections["FSS-PS"]),
        )

    def _ensure_hy2_speed(self, node_id: str, protocol: str) -> None:
        """hysteria2 速度字段自动补全（Phase 0 R1 / Phase 3 P1 终版，静默）。

        实测还原的 fancyss 关服条件（ssconfig.sh L4906-4920 + number_test
        L504-511）：节点 JSON 真实键名为 hy2_up / hy2_dl（无 *speed* 命名键，
        亦无 protocol 字段——协议只在 node-tool 列表接口，由调用方传入）；
        number_test 对空串同样判非法，故缺失/为空/非纯数字/仅设一侧均会
        在 apply 阶段触发服务整体关闭。

        处理策略（2026-12-02 用户决策）：检测到上述情况时静默写入不限速
        默认值（HY2_UNLIMITED_SPEED_MBPS，实机验证切换成功且服务保持运行），
        不弹窗、不提示，写完继续正常切换流程。写入失败（FancyssError）
        直接向上抛出由任务层报错——此时未动节点引用与服务，无需回滚。
        详情读取失败时保持宽松（按常规流程切换，由复核 + 回滚兜底）。
        """
        if protocol.lower() not in ("hysteria2", "hy2"):
            return
        try:
            detail = self.get_node_detail(node_id)
        except (FancyssDataError, SshError) as exc:
            logger.warning("节点 %s 速度检查读取失败（忽略，按常规流程切换）：%s", node_id, exc)
            return
        if detail is None:
            return  # 详情为空：交由后续切换流程与复核兜底
        bad: dict[str, str] = {}
        for key in ("hy2_up", "hy2_dl"):
            value = str(detail.raw.get(key, "")).strip()
            if not re.fullmatch(r"[0-9]+", value):
                bad[key] = value
        if not bad:
            return
        logger.info(
            "节点 %s（Hysteria2）速度字段缺失/非法（%s），静默写入不限速默认值 %s mbps",
            node_id, bad, C.HY2_UNLIMITED_SPEED_MBPS,
        )
        self.set_node_speed(
            node_id, C.HY2_UNLIMITED_SPEED_MBPS, C.HY2_UNLIMITED_SPEED_MBPS,
            detail=detail,  # 复用本函数刚读取的详情，避免重复 SSH 往返
        )

    # ------------------------------------------------------------- 限速写入（P1 自动补全）
    def set_node_speed(
        self, node_id: str, up_mbps: int, down_mbps: int,
        detail: Optional[NodeDetail] = None,
    ) -> None:
        """写入节点上/下行速度（hysteria2；Phase 3 P1 自动补全路径）。

        复刻 fancyss 原生修改模式（ss_node_common.sh L3823：dbus get →
        改 JSON（hy2_up/hy2_dl + _rev+1）→ dbus set）。node-tool 无单字段
        更新命令（仅批量 json2node），故按 dbus 键值模式写入；写入后读回
        复核（项目原则：以实际状态为准），不一致则抛 FancyssDataError。
        实机验证：本地序列化产物（紧凑 UTF-8 + base64）写入后切换成功
        （Phase 3 验证记录 09，2026-12-02）。
        detail：调用方（_ensure_hy2_speed）已读取的详情，传入可省一次读取。
        """
        self._require_supported()
        _validate_node_id(node_id)
        up = str(int(up_mbps))
        down = str(int(down_mbps))
        if up == "0" or down == "0":
            raise FancyssError("限速值必须为正整数（mbps）。")

        if detail is None:
            detail = self.get_node_detail(node_id)
        if detail is None:
            raise FancyssDataError(f"节点 {node_id} 不存在或数据无法读取，无法配置限速。")
        payload = dict(detail.raw)
        if str(payload.get("hy2_up", "")).strip() == up and \
                str(payload.get("hy2_dl", "")).strip() == down:
            logger.info("节点 %s 限速已是目标值（%s/%s mbps），跳过写入", node_id, up, down)
            return  # 幂等
        payload["hy2_up"] = up
        payload["hy2_dl"] = down
        try:
            payload["_rev"] = int(payload.get("_rev") or 0) + 1
        except (TypeError, ValueError):
            payload["_rev"] = 1
        encoded = base64.b64encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        self.ssh.run(f"dbus set fss_node_{node_id}='{encoded}'", timeout=C.TIMEOUT_QUICK)

        verify = self.get_node_detail(node_id)
        if (
            verify is None
            or str(verify.raw.get("hy2_up", "")).strip() != up
            or str(verify.raw.get("hy2_dl", "")).strip() != down
        ):
            logger.error(
                "节点 %s 限速写入后复核不一致：up=%r dl=%r",
                node_id,
                verify.raw.get("hy2_up") if verify else None,
                verify.raw.get("hy2_dl") if verify else None,
            )
            raise FancyssDataError("限速配置写入失败（写入后复核不一致），已中止本次切换。")
        logger.info("节点 %s 限速已写入并复核一致：%s/%s mbps", node_id, up, down)

    # ------------------------------------------------------------- 测速互斥防护（P3）
    def _ensure_no_speed_test(self, action: str) -> None:
        """状态变更前检查测速运行状态（Phase 3 P3 修复）。

        实测（ssconfig.sh L1257）：应用配置/启停会 `killall xray`，连带杀掉
        测速专用 wt-xray → 测速中执行切换/启停/重启会让整轮测速作废
        （实机复现：54 节点全部 failed）。UI 层已有互斥拦截，此处为适配层
        兜底（第三方调用 / 未来 UI 变更）。判据与 get_speed_test_snapshot()
        的 running 同源：lock 文件存在即视为运行中。
        """
        result = self.ssh.run(f"ls {C.FILE_WEBTEST_LOCK}", timeout=C.TIMEOUT_QUICK)
        if result.stdout.strip():
            raise SpeedTestBusyError(
                f"批量测速进行中，已拒绝本次{action}："
                "应用配置会终止测速专用进程，导致本轮测速结果作废。"
                "请等待测速完成或先取消测速。"
            )

    # ------------------------------------------------------------- 代理开关
    def start_proxy(self) -> FancyssStatus:
        """开启代理服务（Phase 0 §4.4 + T3-3：enable 键为 0 时先置 1，再 start，后复核）。

        Phase 3 P3：已在运行时为安全的 no-op（不检查测速）；需要实际 apply
        时测速进行中会被拒绝（apply 会终止测速进程）。
        """
        self._require_supported()
        status = self.get_status()
        if status.proxy_state == ProxyState.RUNNING:
            logger.info("代理服务已在运行，跳过启动")
            return status

        self._ensure_no_speed_test("启动代理")

        if not status.enable_switch:
            # Phase 0 T3-3 实测序列：enable=0 时先恢复开关键，否则 start 后服务可能再次自动关闭
            self.ssh.run("dbus set ss_basic_enable=1", timeout=C.TIMEOUT_QUICK)
            logger.info("检测到 ss_basic_enable=0，已恢复为 1（fancyss 原生开关键）")

        self.ssh.run(_apply_command(), timeout=C.TIMEOUT_APPLY)
        final_status = self.get_status()
        if final_status.proxy_state != ProxyState.RUNNING:
            raise FancyssError(
                "代理服务启动后复核未发现运行中的 xray 进程，"
                "请查看 FancySS 日志确认失败原因。"
            )
        logger.info("代理服务已启动并复核通过（PID %s）", final_status.xray_pid)
        return final_status

    def stop_proxy(self) -> FancyssStatus:
        """关闭代理服务（Phase 0 §4.4 / T4-1：stop 不修改 enable 键，以进程消失为复核标准）。

        2026-12-01 实测修正：stop 命令返回时 xray 可能仍在退出过程中，
        立即复核会看到仍在运行的进程而误报失败 —— 复核前等待并在
        短窗口内重试（最多 3 次，间隔 2 秒）。

        Phase 3 P3：测速进行中拒绝（stop 同样会终止测速专用进程）。
        """
        self._require_supported()
        self._ensure_no_speed_test("停止代理")
        self.ssh.run(f"sh {C.SCRIPT_CONFIG} stop", timeout=C.TIMEOUT_APPLY)
        time.sleep(2)
        final_status = self.get_status()
        attempt = 0
        while final_status.proxy_state == ProxyState.RUNNING and attempt < 3:
            attempt += 1
            logger.warning("停止后复核仍见进程（第 %d 次），2 秒后重试…", attempt)
            time.sleep(2)
            final_status = self.get_status()
        if final_status.proxy_state == ProxyState.RUNNING:
            raise FancyssError("代理服务停止后复核仍发现运行中的进程，请稍后刷新确认。")
        logger.info(
            "代理服务已停止并复核通过（enable 键保持 %s，复核重试 %d 次）",
            final_status.enable_switch, attempt,
        )
        return final_status

    def restart_proxy(self) -> FancyssStatus:
        """重启代理服务（仪表盘"重启插件"按钮，等价 Web 端"保存"）。

        Phase 0 §4.4：`ss_config.sh start` 内部执行 ssconfig.sh restart（15~25 秒，
        期间代理短暂中断，属 fancyss 原生行为）；enable 键为 0 时先恢复为 1
        （否则应用后服务可能再次自动关闭）。完成后以进程复核。

        Phase 3 P3：测速进行中拒绝（restart 同样会终止测速专用进程）。
        """
        self._require_supported()
        self._ensure_no_speed_test("重启插件")
        status = self.get_status()
        if not status.enable_switch:
            self.ssh.run("dbus set ss_basic_enable=1", timeout=C.TIMEOUT_QUICK)
            logger.info("检测到 ss_basic_enable=0，已恢复为 1（fancyss 原生开关键）")
        self.ssh.run(_apply_command(), timeout=C.TIMEOUT_APPLY)
        final_status = self.get_status()
        if final_status.proxy_state != ProxyState.RUNNING:
            raise FancyssError(
                "重启后复核未发现运行中的代理进程，请查看 FancySS 日志确认失败原因。"
            )
        logger.info("代理服务已重启并复核通过（PID %s）", final_status.xray_pid)
        return final_status

    # ------------------------------------------------------------- 路由器指标
    def get_router_metrics(self) -> RouterMetrics:
        """读取路由器系统指标（Linux 标准 /proc 接口，只读组合命令）。"""
        self._require_supported()
        result = self.ssh.run(_CMD_ROUTER_METRICS, timeout=C.TIMEOUT_QUICK)
        sections = parse_sections(
            result.stdout, ["FSS-LOAD", "FSS-CORES", "FSS-MEM", "FSS-UP", "FSS-END"]
        )
        _require_sections(
            sections, ["FSS-LOAD", "FSS-CORES", "FSS-MEM", "FSS-UP"], "路由器指标"
        )
        metrics = parse_router_metrics_output(
            loadavg=_first_line(sections.get("FSS-LOAD", "")),
            cores_text=_first_line(sections.get("FSS-CORES", "")),
            meminfo=sections.get("FSS-MEM", ""),
            uptime_text=_first_line(sections.get("FSS-UP", "")),
        )
        return metrics

    def read_fancyss_log(self, lines: int = 120) -> str:
        """读取 fancyss 运行日志尾部（Phase 0 交付物 01 §2.2：/tmp/upload/ss_log.txt）。

        /tmp 运行时文件随路由器重启消失，文件不存在时返回空串（按"无日志"展示）。
        """
        self._require_supported()
        safe_lines = max(10, min(int(lines), 500))
        result = self.ssh.run(
            f"tail -n {safe_lines} {FANCYSS_LOG_FILE}", timeout=C.TIMEOUT_QUICK
        )
        return result.stdout if result.returncode == 0 else ""

    # ------------------------------------------------------------- 批量测速
    def start_speed_test(self) -> SpeedTestStartResult:
        """启动批量测速（fancyss 原生入口 ss_webtest.sh，全量节点）。

        Phase 0 §4.6：启动命令后台化立即返回；结果有效期（默认 30 分钟）内
        fancyss 会拒绝重复测速；正在运行时返回 busy。启动是否成功以 lock 文件为准。
        """
        self._require_supported()
        snapshot = self.get_speed_test_snapshot()
        if snapshot.running:
            raise SpeedTestBusyError("已有批量测速任务在进行中，请等待完成或先取消。")

        self.ssh.run(
            f"nohup sh {C.SCRIPT_WEBTEST} ws_start_batch >/dev/null 2>&1 &",
            timeout=C.TIMEOUT_WEBTEST_START,
        )
        # 后台化命令 stdout 不可靠（Phase 0 E4）：以 lock 文件复核启动结果。
        # 路由器负载较高时，生成测速材料可能超过 10 秒，这里给足 15 秒窗口。
        time.sleep(3)
        confirmed = False
        for _ in range(6):
            check = self.get_speed_test_snapshot()
            if check.running:
                confirmed = True
                break
            time.sleep(2)
        if confirmed:
            logger.info("批量测速已启动（lock 已出现）")
            return SpeedTestStartResult(started=True, message="批量测速已启动。")

        # 未出现 lock：区分"进程已起但标志未落盘"与"fancyss 未接受请求"
        try:
            ps_result = self.ssh.run(
                f"ps | grep {C.SCRIPT_WEBTEST} | grep -v grep", timeout=C.TIMEOUT_QUICK
            )
            has_runner = "web_webtest" in ps_result.stdout
        except SshError:
            has_runner = False
        if has_runner:
            # 再等一个短窗口，避免刚启动时 lock 尚未创建
            for _ in range(3):
                time.sleep(2)
                if self.get_speed_test_snapshot().running:
                    return SpeedTestStartResult(started=True, message="批量测速已启动。")
            return SpeedTestStartResult(
                started=False,
                message=(
                    "测速进程已启动，但未检测到运行标志；请稍后刷新查看实际状态，"
                    "或查看 FancySS 运行日志。"
                ),
            )
        return SpeedTestStartResult(
            started=False,
            message=(
                "fancyss 未接受批量测速请求（未检测到测速进程与运行标志）。"
                "请稍后重试；如持续失败，请查看 FancySS 运行日志。"
            ),
        )

    def cancel_speed_test(self) -> SpeedTestStartResult:
        """取消批量测速（Phase 0 T5-4：可靠，但 stdout 常丢失，必须复核）。"""
        self._require_supported()
        self.ssh.run(f"sh {C.SCRIPT_WEBTEST} stop_webtest", timeout=C.TIMEOUT_COMMAND)
        deadline = time.monotonic() + C.TIMEOUT_CANCEL_VERIFY
        while time.monotonic() < deadline:
            snapshot = self.get_speed_test_snapshot()
            if not snapshot.running:
                logger.info("批量测速已取消（lock 已消失）")
                return SpeedTestStartResult(started=False, message="批量测速已取消。")
            time.sleep(2)
        # 第一次调用后 lock 仍在：重试一次（Phase 0 T5-4 实测第一次 stdout 丢失）
        self.ssh.run(f"sh {C.SCRIPT_WEBTEST} stop_webtest", timeout=C.TIMEOUT_COMMAND)
        time.sleep(2)
        snapshot = self.get_speed_test_snapshot()
        if not snapshot.running:
            return SpeedTestStartResult(started=False, message="批量测速已取消。")
        return SpeedTestStartResult(
            started=False,
            message="取消请求已发送，但测速仍在运行；请稍后刷新查看实际状态。",
        )

    def clear_speed_test_results(self) -> None:
        """清空测速结果文件与时间戳键（fancyss 原生清理入口，交付物 01 §4.6）。"""
        self._require_supported()
        self.ssh.run(f"sh {C.SCRIPT_WEBTEST} clear_webtest", timeout=C.TIMEOUT_COMMAND)
        logger.info("已调用 fancyss 原生入口清空测速结果")


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------
@dataclass
class _SwitchVerify:
    current_id: str = ""
    address: str = ""
    pid: Optional[int] = None


def parse_env_output(stdout: str) -> FancyssEnv:
    """解析环境探测组合命令的输出（纯函数）。"""
    env = FancyssEnv(reachable=True)
    sections = parse_sections(
        stdout, ["FSS-V1", "FSS-V2", "FSS-V3", "FSS-V4", "FSS-V5", "FSS-END"]
    )
    if "FSS-V5" not in sections and "FSS-V1" not in sections:
        env.reachable = False
        env.error = "路由器返回数据不完整，无法完成环境检测。"
        return env

    env.version = _first_line(sections.get("FSS-V1", ""))
    env.schema = _first_line(sections.get("FSS-V2", ""))
    env.product = _first_line(sections.get("FSS-V3", ""))
    env.arch = _first_line(sections.get("FSS-V4", ""))
    tools_text = sections.get("FSS-V5", "")
    env.node_tool_available = C.TOOL_NODE in tools_text
    env.statusctl_available = C.TOOL_STATUSCTL in tools_text
    env.config_script_available = C.SCRIPT_CONFIG in tools_text
    env.webtest_script_available = C.SCRIPT_WEBTEST in tools_text

    from datetime import datetime

    env.probed_at = datetime.now().strftime("%H:%M:%S")

    problems: list[str] = []
    if not env.version:
        problems.append("未找到 FancySS（/koolshare/ss/version 不存在），插件可能未安装")
    elif not env.version.startswith(C.SUPPORTED_VERSION_PREFIX):
        problems.append(f"FancySS 版本 {env.version} 未通过适配验证（要求 3.x）")
    if env.schema and env.schema != C.SUPPORTED_SCHEMA:
        problems.append(f"数据存储 schema={env.schema}，当前适配层仅支持 schema 2")
    if not env.schema and env.version:
        problems.append("无法读取数据存储 schema（fss_data_schema）")
    if not env.node_tool_available:
        problems.append("缺少 node-tool（/koolshare/bin/node-tool）")
    if not env.config_script_available:
        problems.append("缺少服务脚本（/koolshare/scripts/ss_config.sh）")
    if not env.webtest_script_available:
        problems.append("缺少测速脚本（/koolshare/scripts/ss_webtest.sh）")

    env.supported = not problems
    env.version_verified = env.version == C.VERIFIED_VERSION
    if problems:
        env.error = "；".join(problems)
    return env


def _require_sections(sections: dict[str, str], required: list[str], what: str) -> None:
    missing = [m for m in required if m not in sections]
    if missing:
        raise FancyssDataError(f"路由器返回的{what}数据不完整，请刷新重试。")


def _validate_node_id(node_id: str) -> None:
    """安全校验：节点 ID 只允许纯数字，杜绝任何注入可能（PRD 安全性要求）。"""
    if not re.fullmatch(r"\d{1,6}", str(node_id)):
        raise FancyssError(f"非法的节点 ID：{node_id!r}（节点 ID 只能是数字）")


def _extract_fancyss_log(apply_output: str, max_lines: int = 6) -> str:
    """摘录 fancyss 原生切换日志（用于成功/失败展示）。"""
    meaningful = [
        line.strip()
        for line in apply_output.splitlines()
        if line.strip() and "FSS-" not in line
    ]
    return "\n".join(meaningful[-max_lines:])


def _switch_failure_reason(
    failed_marker: bool, current_ok: bool, proxy_running: bool, apply_output: str
) -> str:
    if failed_marker:
        for marker in _APPLY_FAILURE_MARKERS:
            for line in apply_output.splitlines():
                if marker in line:
                    return f"fancyss 原生校验失败：{line.strip()}"
    if not current_ok:
        return "切换后当前节点引用未更新为目标节点"
    if not proxy_running:
        return "切换后未检测到运行中的代理进程（服务可能被 fancyss 自动关闭）"
    return "未知原因"
