"""连接编排服务（PRD 2.6 应用启动流程：检查 SSH → 连接 → 环境检测 → 概览读取）。

纯 Python 编排层（不含 Qt），由 UI 通过 TaskWorker 在后台线程调用：
1. check_ssh_executable —— 定位 OpenSSH 客户端（仅密钥认证通道）；
2. probe_connection    —— SSH 连通性探测（密钥：BatchMode；密码：paramiko）；
3. detect_environment  —— FancySS 版本 / schema / 工具链检测（只读）；
4. fetch_overview      —— 节点概览 + 代理运行状态（只读，供首页与状态栏展示）；
5. fetch_dashboard     —— 概览 + 状态明细 + 路由器指标 + fancyss 日志（仪表盘数据）。

认证通道选择（PRD 2.3.1）：
- auth_method=key   → SshClient（系统 OpenSSH + subprocess）；
- auth_method=password（默认）→ ParamikoSshClient（paramiko SSH2，密码仅会话内存）。
密码通过 set_password() 注入，provider 延迟读取，服务层不写任何文件或日志；
持久化由 UI 层按「记住密码」开关经 Windows DPAPI 加密完成（AC014 修订版，
见 utils/credentials.py）。

连接失败时返回带类型的异常，由 UI 转换为 PRD 3.6 要求的明确反馈。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import AppConfig
from core.fancyss_adapter import (
    FancySSAdapter,
    FancyssEnv,
    NodeView,
    RouterMetrics,
    SpeedTestSnapshot,
    SpeedTestStartResult,
    SwitchResult,
)
from core.ssh_client import ParamikoSshClient, SshClient
from models.node import ConnectivityProbe, FancyssStatus, ProxyState
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ConnectionProbe:
    """连接探测结果。"""

    handshake_ms: int = 0
    ssh_executable: str = ""


@dataclass
class Overview:
    """首页/状态栏概览（节点概要 + 代理运行状态）。"""

    node_count: int = 0
    current_node_id: str = ""
    current_node_name: str = ""
    current_node_protocol: str = ""
    current_node_latency_ms: int | None = None
    current_node_server: str = ""
    status: FancyssStatus | None = None


@dataclass
class NodePageData:
    """节点管理页数据（节点全集 + 当前节点 + 代理运行状态）。"""

    view: NodeView
    status: FancyssStatus


@dataclass
class DashboardData:
    """仪表盘页完整数据（一次后台任务读取）。"""

    overview: Overview
    status: FancyssStatus
    metrics: RouterMetrics | None = None
    log_text: str = ""
    log_available: bool = False
    node_view: NodeView | None = None
    # 插件运行状态（侧边栏卡片，同步状态时刷新）；代理停止/探测失败为 None
    probe: ConnectivityProbe | None = None


class ConnectionService:
    """持有 SSH 客户端与 FancySSAdapter，串联启动/刷新/重连流程。"""

    def __init__(self, config: AppConfig, password: str = "") -> None:
        self._config = config
        self._password = password
        self.ssh_client: SshClient | ParamikoSshClient | None = None
        self.adapter: FancySSAdapter | None = None
        self._build()

    # ------------------------------------------------------------- 客户端构建
    def _build(self) -> None:
        """按配置构建 SSH 客户端与适配器（密钥/密码双通道）。"""
        if self._config.ssh.auth_method == "password":
            self.ssh_client = ParamikoSshClient(
                self._config.router,
                self._config.ssh,
                password_provider=lambda: self._password,
            )
        else:
            self.ssh_client = SshClient(self._config.router, self._config.ssh)
        self.adapter = FancySSAdapter(self.ssh_client)

    @property
    def config(self) -> AppConfig:
        return self._config

    @property
    def using_password_auth(self) -> bool:
        return self._config.ssh.auth_method == "password"

    # ------------------------------------------------------------- 配置热更
    def rebuild(self, config: AppConfig) -> None:
        """配置变更后重建底层客户端（保留会话密码），下次操作即使用新目标。"""
        self._config = config
        self._build()
        logger.info(
            "连接服务已按新配置重建：%s（认证：%s）",
            config.router.host,
            config.ssh.auth_method,
        )

    def set_password(self, password: str) -> None:
        """更新会话密码（仅内存；ParamikoSshClient 通过 provider 延迟读取）。"""
        self._password = password or ""

    @property
    def has_password(self) -> bool:
        return bool(self._password)

    # ------------------------------------------------------------- 步骤方法
    def check_ssh_executable(self) -> str:
        """步骤 1：定位 OpenSSH 客户端，返回其路径（仅密钥认证通道需要）。"""
        path = self.ssh_client.check_executable()
        logger.info("OpenSSH 客户端：%s", path)
        return str(path)

    def probe_connection(self) -> ConnectionProbe:
        """步骤 2：SSH 连通性探测，返回握手耗时。"""
        if self.using_password_auth:
            executable = "密码认证"
        else:
            executable = str(self.ssh_client.check_executable())
        handshake_ms = self.ssh_client.probe()
        logger.info(
            "SSH 连接成功（握手 %d ms）：%s@%s:%s（%s）",
            handshake_ms,
            self._config.router.username,
            self._config.router.host,
            self._config.router.port,
            self._config.ssh.auth_method,
        )
        return ConnectionProbe(handshake_ms=handshake_ms, ssh_executable=executable)

    def detect_environment(self) -> FancyssEnv:
        """步骤 3：FancySS 环境检测（只读组合命令）。"""
        return self.adapter.detect_environment()

    def fetch_overview(self) -> Overview:
        """节点概览 + 代理状态（两次只读组合命令）。"""
        data = self.fetch_nodes()
        return self._build_overview(data.view, data.status)

    @staticmethod
    def _build_overview(view: NodeView, status: FancyssStatus) -> Overview:
        """由节点视图与运行状态生成首页概览（纯数据组装）。"""
        current_name = ""
        current_protocol = ""
        current_latency: int | None = None
        current_server = ""
        for node in view.nodes:
            if node.node_id == view.current_node_id:
                current_name = node.name
                current_protocol = node.protocol_label
                current_latency = node.latency_ms
                current_server = node.server
                break
        overview = Overview(
            node_count=len(view.nodes),
            current_node_id=view.current_node_id,
            current_node_name=current_name,
            current_node_protocol=current_protocol,
            current_node_latency_ms=current_latency,
            current_node_server=current_server,
            status=status,
        )
        logger.info(
            "概览读取完成：%d 个节点，当前节点 %s（%s），代理 %s",
            overview.node_count,
            overview.current_node_id or "无",
            current_name or "未知名称",
            status.proxy_state.value,
        )
        return overview

    def fetch_nodes(self) -> NodePageData:
        """节点管理页数据：节点全集（含测速结果）+ 当前节点 + 运行状态。"""
        view = self.adapter.get_nodes()
        status = self.adapter.get_status()
        return NodePageData(view=view, status=status)

    def fetch_dashboard(self) -> DashboardData:
        """仪表盘数据：节点视图 + 状态明细 + 路由器指标 + fancyss 日志尾部。

        代理运行中时附带一次插件运行状态探测（Web 后台「插件运行状态」
        等价链路）；探测为增强信息，失败不阻断页面。"""
        view = self.adapter.get_nodes()
        status = self.adapter.get_status()
        overview = self._build_overview(view, status)
        metrics: RouterMetrics | None
        try:
            metrics = self.adapter.get_router_metrics()
        except Exception as exc:  # noqa: BLE001 —— 指标为增强信息，失败不阻断页面
            logger.warning("路由器指标读取失败（忽略）：%s", exc)
            metrics = None
        probe: ConnectivityProbe | None = None
        if status.proxy_state == ProxyState.RUNNING:
            # 对齐 Web 后台 prepare() 语义：代理未运行时显示等待而非探测
            try:
                probe = self.adapter.probe_connectivity()
            except Exception as exc:  # noqa: BLE001 —— 探测为增强信息，失败不阻断页面
                logger.warning("插件运行状态探测失败（忽略）：%s", exc)
                probe = None
        elif status.proxy_state == ProxyState.STOPPED:
            logger.info("插件运行状态探测跳过：代理未运行")
        log_text, log_available = "", False
        try:
            log_text = self.adapter.read_fancyss_log()
            log_available = bool(log_text.strip())
        except Exception as exc:  # noqa: BLE001 —— 日志为增强信息，失败不阻断页面
            logger.warning("fancyss 日志读取失败（忽略）：%s", exc)
            log_available = False
        return DashboardData(
            overview=overview,
            status=status,
            metrics=metrics,
            log_text=log_text,
            log_available=log_available,
            node_view=view,
            probe=probe,
        )

    def read_fancyss_log(self, lines: int = 200) -> str:
        """读取 fancyss 日志尾部（只读，供仪表盘流式轮询）。

        /tmp 运行时文件随路由器重启消失，返回空串按"无日志"处理。
        """
        return self.adapter.read_fancyss_log(lines)

    # ------------------------------------------------------------- 节点操作
    def switch_node(self, node_id: str) -> SwitchResult:
        """切换节点（适配层完成预校验、复核与失败回滚）。"""
        return self.adapter.switch_node(node_id)

    # ------------------------------------------------------------- 批量测速
    def start_speed_test(self) -> SpeedTestStartResult:
        """启动 fancyss 原生批量测速（全量节点）。"""
        return self.adapter.start_speed_test()

    def poll_speed_test(self) -> SpeedTestSnapshot:
        """读取一次测速进度快照（只读，供 UI 定时轮询）。"""
        return self.adapter.get_speed_test_snapshot()

    def cancel_speed_test(self) -> SpeedTestStartResult:
        """取消批量测速（原生入口，调用后复核 lock 消失）。"""
        return self.adapter.cancel_speed_test()

    def startup_sequence(self) -> tuple[ConnectionProbe, FancyssEnv, "DashboardData | None"]:
        """完整启动序列（一次后台任务内完成，减少线程切换开销）。

        FancySS 环境不兼容时不抛异常，而是返回 dashboard=None，
        由 UI 展示环境检测结果并禁用远程操作（PRD 3.6：插件不可用）。
        """
        probe = self.probe_connection()
        env = self.detect_environment()
        dashboard: DashboardData | None = None
        if env.supported:
            dashboard = self.fetch_dashboard()
        return probe, env, dashboard

    def refresh_dashboard(self) -> DashboardData:
        """手动/定时刷新：重新读取仪表盘全套数据（只读）。"""
        return self.fetch_dashboard()

    def test_connection(self) -> tuple[ConnectionProbe, FancyssEnv]:
        """设置页「测试 SSH 连接」：探测 + 环境检测，返回两者结果。"""
        probe = self.probe_connection()
        env = self.detect_environment()
        return probe, env
