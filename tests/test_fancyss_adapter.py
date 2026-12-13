"""FancySS 适配层测试（全部使用脚本化 Fake SSH，不触路由器）。

覆盖：
- 环境检测解析（Phase 0 T1 数据样例）；
- 节点视图 / 状态 / 测速快照解析（Phase 0 T2/T4/T5 数据样例）；
- 节点切换编排：同 ID 直返、成功路径、预校验拒绝、失败回滚（Phase 0 T3）；
- 代理启停编排（T4：stop 不改 enable、start 前恢复 enable）；
- 测速启动 busy / 锁复核（T5）；
- 节点 ID 安全校验。
"""

import json

import pytest

from app import constants as C
from app.config import RouterConfig, SshConfig
from core.fancyss_adapter import (
    FancySSAdapter,
    FancyssError,
    SpeedTestBusyError,
    SwitchNodeError,
    parse_env_output,
    parse_sections,
)
from core.ssh_client import SshClient, SshError, SshResult
from models.node import Node, ProxyState, TestStatus


class ScriptedSsh(SshClient):
    """按脚本顺序返回预设结果的 Fake SSH 客户端。

    script: list[(expected_substring, stdout, returncode)]
    每次调用按顺序消费一项，不匹配时断言失败。
    """

    def __init__(self, script: list[tuple[str, str, int]]):
        super().__init__(RouterConfig(), SshConfig())
        self.script = list(script)
        self.commands: list[str] = []

    def run(self, remote_command, timeout=None, allow_remote_error=True):
        self.commands.append(remote_command)
        if not self.script:
            raise AssertionError(f"未预期的 SSH 调用：{remote_command}")
        expected, stdout, rc = self.script.pop(0)
        assert expected in remote_command, (
            f"SSH 命令不符预期：\n  期望包含: {expected!r}\n  实际: {remote_command!r}"
        )
        return SshResult(command=remote_command, returncode=rc, stdout=stdout, stderr="")


def make_adapter(script) -> FancySSAdapter:
    return FancySSAdapter(ScriptedSsh(script))


def supported_env_output(
    version="3.5.30",
    schema="2",
    product="TUF-BE3600",
    arch="aarch64",
    tools=None,
) -> str:
    if tools is None:
        tools = "\n".join(
            [C.TOOL_NODE, C.TOOL_STATUSCTL, C.SCRIPT_CONFIG, C.SCRIPT_WEBTEST]
        )
    return (
        f"FSS-V1\n{version}\nFSS-V2\n{schema}\nFSS-V3\n{product}\n"
        f"FSS-V4\n{arch}\nFSS-V5\n{tools}\nFSS-END"
    )


def prime_env(adapter: FancySSAdapter, output: str | None = None) -> None:
    """为适配器注入已通过的环境检测结果（等效于先执行 detect_environment）。"""
    adapter.ssh.script.insert(0, ("echo FSS-V1", output or supported_env_output(), 0))
    adapter.detect_environment()


# ---------------------------------------------------------------------------
# 环境检测
# ---------------------------------------------------------------------------
class TestDetectEnvironment:
    def test_supported_env(self):
        adapter = make_adapter([("echo FSS-V1", supported_env_output(), 0)])
        env = adapter.detect_environment()
        assert env.reachable is True
        assert env.version == "3.5.30"
        assert env.schema == "2"
        assert env.product == "TUF-BE3600"
        assert env.arch == "aarch64"
        assert env.node_tool_available is True
        assert env.config_script_available is True
        assert env.webtest_script_available is True
        assert env.supported is True
        assert env.version_verified is True  # 3.5.30 已实机验证
        assert "TUF-BE3600" in env.describe()

    def test_schema1_unsupported(self):
        adapter = make_adapter([("echo FSS-V1", supported_env_output(schema="1"), 0)])
        env = adapter.detect_environment()
        assert env.supported is False
        assert "schema" in env.error

    def test_missing_node_tool(self):
        output = supported_env_output(tools=C.SCRIPT_CONFIG)
        adapter = make_adapter([("echo FSS-V1", output, 0)])
        env = adapter.detect_environment()
        assert env.supported is False
        assert "node-tool" in env.error

    def test_fancyss_not_installed(self):
        output = (
            "FSS-V1\n\nFSS-V2\n\nFSS-V3\nTUF-BE3600\nFSS-V4\naarch64\n"
            f"FSS-V5\n{C.SCRIPT_CONFIG}\nFSS-END"
        )
        adapter = make_adapter([("echo FSS-V1", output, 0)])
        env = adapter.detect_environment()
        assert env.supported is False
        assert "未找到 FancySS" in env.error

    def test_unverified_3x_version_still_supported_but_flagged(self):
        adapter = make_adapter([("echo FSS-V1", supported_env_output(version="3.6.10"), 0)])
        env = adapter.detect_environment()
        assert env.supported is True  # 3.x 均可尝试
        assert env.version_verified is False  # 但与实机验证版本不一致

    def test_operations_require_env(self):
        adapter = make_adapter([])
        with pytest.raises(FancyssError, match="环境检测"):
            adapter.get_status()
        with pytest.raises(FancyssError, match="环境检测"):
            adapter.get_nodes()


# ---------------------------------------------------------------------------
# 解析纯函数
# ---------------------------------------------------------------------------
class TestParsers:
    def test_parse_sections(self):
        text = "FSS-A\nline1\nline2\nFSS-B\nvalue\nFSS-END"
        sections = parse_sections(text, ["FSS-A", "FSS-B", "FSS-END"])
        assert sections["FSS-A"] == "line1\nline2"
        assert sections["FSS-B"] == "value"

    def test_adapter_probe_output(self):
        from core.fancyss_adapter import parse_probe_output

        text = (
            "国外链接 【2026-11-20 17:13:36】 ✓&nbsp;&nbsp;185 ms@@"
            "国内连接 【2026-11-20 17:13:36】 ✓&nbsp;&nbsp;6 ms"
        )
        foreign, domestic, latency = parse_probe_output(text)
        assert foreign is True
        assert domestic is True
        assert latency == 185


# ---------------------------------------------------------------------------
# 插件运行状态（2026-12-05 路由器实测 payload，status-tool legacy 格式）
# ---------------------------------------------------------------------------
def probe_config_output(mode="", failover="", ipv6="", curl="", furl=""):
    """_CMD_PROBE_CONFIG 的远端输出构造（dbus 空值为空行）。"""
    return (
        f"FSS-PMODE\n{mode}\n\n"
        f"FSS-PFAILOVER\n{failover}\n\n"
        f"FSS-PIPV6\n{ipv6}\n\n"
        f"FSS-PCURL\n{curl}\n\n"
        f"FSS-PFURL\n{furl}\n\n"
        "FSS-END"
    )


PROBE_PAYLOAD_OK = (
    "国外链接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;403 ms@@"
    "国内连接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;13 ms"
)

XRAY_PROXY_ARGS = f"--foreign-proxy socks5://127.0.0.1:{C.XRAY_SOCKS_PORT}"


class TestConnectivityParser:
    def test_parse_ipv4_success_payload(self):
        from core.fancyss_adapter import parse_connectivity_payload

        probe = parse_connectivity_payload(PROBE_PAYLOAD_OK)
        assert probe.complete is True
        assert probe.ipv6_mode is False
        assert probe.foreign_ok is True
        assert probe.foreign_latency_ms == 403
        assert probe.china_ok is True
        assert probe.china_latency_ms == 13
        assert probe.foreign6_ok is None
        assert probe.timestamp == "2026-12-05 18:30:10"

    def test_parse_failure_with_html_red_x(self):
        from core.fancyss_adapter import parse_connectivity_payload

        text = (
            "国外链接 【2026-12-05 18:30:10】 <font color=\"#FF0000\">X</font>@@"
            "国内连接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;13 ms"
        )
        probe = parse_connectivity_payload(text)
        assert probe.foreign_ok is False
        assert probe.foreign_latency_ms is None
        assert probe.china_ok is True
        assert probe.complete is True

    def test_parse_waiting_payload_marks_unknown(self):
        from core.fancyss_adapter import parse_connectivity_payload

        text = (
            "国外链接 【2026-12-05 18:30:10】：等待...@@"
            "国内连接 【2026-12-05 18:30:10】：等待..."
        )
        probe = parse_connectivity_payload(text)
        assert probe.complete is False
        assert probe.foreign_ok is None
        assert probe.china_ok is None
        assert probe.timestamp == "2026-12-05 18:30:10"

    def test_parse_ipv6_three_line_payload(self):
        from core.fancyss_adapter import parse_connectivity_payload

        text = (
            "国外IPv4 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;420 ms@@"
            "国外IPv6 【2026-12-05 18:30:10】 <font color=\"#FF0000\">X</font>@@"
            "国内连接 【2026-12-05 18:30:10】 ✓&nbsp;&nbsp;9 ms"
        )
        probe = parse_connectivity_payload(text)
        assert probe.ipv6_mode is True
        assert probe.foreign_ok is True
        assert probe.foreign_latency_ms == 420
        assert probe.foreign6_ok is False
        assert probe.china_ok is True

    def test_parse_failover_cache_ignores_heartbeat_tail(self):
        from core.fancyss_adapter import parse_connectivity_payload

        # 故障转移缓存 = payload + @@心跳标记（心跳为无 label 文本，应被忽略）
        text = PROBE_PAYLOAD_OK + "@@\u5207\u6362\u8282\u70b9\u6210\u529f@"
        probe = parse_connectivity_payload(text)
        assert probe.foreign_ok is True
        assert probe.china_ok is True
        assert probe.complete is True

    def test_parse_empty_and_garbage(self):
        from core.fancyss_adapter import parse_connectivity_payload

        assert parse_connectivity_payload("").complete is False
        assert parse_connectivity_payload("some error\nanother line").complete is False


class TestProbeConnectivity:
    """probe_connectivity 模式分流（serve / once / failover / 兜底）。"""

    def _adapter(self, script):
        adapter = make_adapter(script)
        prime_env(adapter)
        return adapter

    def test_serve_mode_uses_statusctl_probe_once(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="serve"), 0),
                ("probe-once", PROBE_PAYLOAD_OK, 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.foreign_ok is True
        assert probe.china_latency_ms == 13
        # 两条探测命令：dbus 配置 + statusctl probe-once（无一次性探测、无缓存读）
        cmds = [c for c in adapter.ssh.commands if "FSS-V1" not in c]
        assert len(cmds) == 2
        assert "probe-once" in cmds[1]

    def test_serve_fallback_to_once_when_statusctl_unavailable(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="serve"), 0),
                ("probe-once", "", 1),  # serve socket 不存在
                (f"{C.TOOL_STATUS_TOOL} fancyss", PROBE_PAYLOAD_OK, 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.foreign_ok is True
        once_cmd = adapter.ssh.commands[-1]
        assert "status-tool fancyss" in once_cmd
        assert "--china-url http://connectivitycheck.platform.hicloud.com/generate_204" in once_cmd
        assert "--foreign-url http://www.google.com/generate_204" in once_cmd
        assert "--proxy-ipv6 0" in once_cmd
        assert XRAY_PROXY_ARGS in once_cmd

    def test_once_mode_skips_statusctl(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="once"), 0),
                (f"{C.TOOL_STATUS_TOOL} fancyss", PROBE_PAYLOAD_OK, 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.china_ok is True
        assert all("probe-once" not in cmd for cmd in adapter.ssh.commands)

    def test_ipv6_once_probe_omits_foreign_proxy(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="once", ipv6="1"), 0),
                ("--proxy-ipv6 1", PROBE_PAYLOAD_OK, 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.foreign_ok is True
        once_cmd = adapter.ssh.commands[-1]
        assert "--proxy-ipv6 1" in once_cmd
        assert "--foreign-proxy" not in once_cmd

    def test_failover_reads_cache_without_probing(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="serve", failover="1"), 0),
                (f"cat {C.FILE_STATUS_CACHE}", PROBE_PAYLOAD_OK + "@@", 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.china_ok is True
        # 仅两条探测命令：dbus 配置 + 读缓存，绝无主动探测
        cmds = [c for c in adapter.ssh.commands if "FSS-V1" not in c]
        assert len(cmds) == 2
        assert all("probe-once" not in cmd for cmd in cmds)
        assert all("status-tool fancyss" not in cmd for cmd in cmds)

    def test_custom_urls_used_when_valid(self):
        adapter = self._adapter(
            [
                (
                    "echo FSS-PMODE",
                    probe_config_output(mode="once", curl="http://baidu.com/204", furl="http://ff.example/204"),
                    0,
                ),
                ("--china-url http://baidu.com/204", PROBE_PAYLOAD_OK, 0),
            ]
        )
        adapter.probe_connectivity()
        once_cmd = adapter.ssh.commands[-1]
        assert "--china-url http://baidu.com/204" in once_cmd
        assert "--foreign-url http://ff.example/204" in once_cmd

    def test_invalid_urls_fall_back_to_default(self):
        adapter = self._adapter(
            [
                (
                    "echo FSS-PMODE",
                    probe_config_output(mode="once", curl="rm -rf /", furl="'; cat /etc/passwd"),
                    0,
                ),
                (f"{C.TOOL_STATUS_TOOL} fancyss", PROBE_PAYLOAD_OK, 0),
            ]
        )
        adapter.probe_connectivity()
        once_cmd = adapter.ssh.commands[-1]
        assert C.DEFAULT_CHINA_URL in once_cmd
        assert C.DEFAULT_FOREIGN_URL in once_cmd
        assert "rm -rf" not in once_cmd

    def test_all_failures_return_empty_probe_via_front_cache(self):
        adapter = self._adapter(
            [
                ("echo FSS-PMODE", probe_config_output(mode="serve"), 0),
                ("probe-once", "", 1),
                (f"{C.TOOL_STATUS_TOOL} fancyss", "error", 1),
                (f"cat {C.FILE_STATUS_FRONT_CACHE}", "国外链接 【2026-12-05 18:30:10】：等待...", 0),
            ]
        )
        probe = adapter.probe_connectivity()
        assert probe.complete is False
        assert probe.foreign_ok is None

    def test_parse_xray_pid_excludes_wt_xray_and_grep(self):
        from core.fancyss_adapter import parse_xray_pid

        ps_text = (
            "  PID USER     VSZ STAT COMMAND\n"
            " 9040 admin    123m S    /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
            " 9099 admin    100m S    /tmp/fancyss_webtest/wt-xray run -confdir /tmp/x\n"
            " 9100 admin    100m S    grep xray\n"
        )
        assert parse_xray_pid(ps_text) == 9040

    def test_parse_xray_pid_empty_when_stopped(self):
        from core.fancyss_adapter import parse_xray_pid

        assert parse_xray_pid("") is None
        assert parse_xray_pid("  PID USER VSZ STAT COMMAND") is None


# ---------------------------------------------------------------------------
# 节点视图 / 状态 / 测速快照
# ---------------------------------------------------------------------------
NODE_LIST = json.dumps(
    [
        {"id": "32", "protocol": "vless", "protocol_label": "VLESS", "name": "US-01",
         "server": "142.202.242.195", "port": "443", "identity": "a_b", "latency": "", "ping": ""},
        {"id": "33", "protocol": "vless", "protocol_label": "VLESS", "name": "JP-01",
         "server": "142.202.242.170", "port": "443", "identity": "c_d"},
    ]
)

# `node-tool list --ids 33` 的过滤结果（仅含目标节点）
NODE_33_JSON = json.dumps(
    [{"id": "33", "protocol": "vless", "protocol_label": "VLESS", "name": "JP-01",
      "server": "142.202.242.170", "port": "443", "identity": "c_d"}]
)

VLESS_DETAIL = json.dumps({"name": "JP-01", "protocol": "vless", "server": "142.202.242.170"})

# `node-tool list --ids 4`（hysteria2 目标节点；Phase 3 P1 真实协议来源）
NODE_4_HY2_JSON = json.dumps(
    [{"id": "4", "protocol": "hysteria2", "protocol_label": "Hysteria2", "name": "JP-HY2",
      "server": "203.10.98.189", "port": "443", "identity": "e_f"}]
)


def hy2_detail(up: str | None, down: str | None, rev: int = 1) -> str:
    """构造 hy2 节点详情 JSON（键名与路由器实测一致：hy2_up / hy2_dl）。"""
    payload = {
        "name": "JP-HY2", "hy2_server": "203.10.98.189", "hy2_port": "443",
        "hy2_pass": "xxx", "_rev": rev,
    }
    if up is not None:
        payload["hy2_up"] = up
    if down is not None:
        payload["hy2_dl"] = down
    return json.dumps(payload)


class TestNodeView:
    def test_get_nodes_merges_current_latency_and_last_test_time(self):
        output = (
            "FSS-CUR\n32\n"
            f"FSS-LIST\n{NODE_LIST}\n"
            "FSS-WT\n32>112\n33>timeout\n"
            "FSS-TS\n2026/11/20 17:09:42\n"
            "FSS-END"
        )
        adapter = make_adapter([("echo FSS-CUR", output, 0)])
        prime_env(adapter)
        view = adapter.get_nodes()
        assert view.current_node_id == "32"
        assert view.last_test_time == "2026/11/20 17:09:42"
        assert [node.node_id for node in view.nodes] == ["32", "33"]
        assert view.nodes[0].is_current is True
        assert view.nodes[1].is_current is False
        assert view.nodes[0].latency_ms == 112
        assert view.nodes[0].test_status is TestStatus.SUCCESS
        assert view.nodes[1].test_status is TestStatus.TIMEOUT

    def test_get_nodes_empty_list_rejected(self):
        output = "FSS-CUR\n32\nFSS-LIST\n\nFSS-WT\n\nFSS-TS\n\nFSS-END"
        adapter = make_adapter([("echo FSS-CUR", output, 0)])
        prime_env(adapter)
        with pytest.raises(Exception, match="节点列表"):
            adapter.get_nodes()


def switch_success_script() -> list[tuple[str, str, int]]:
    """33（vless）切换成功路径的完整脚本（Phase 0 T3-3）。

    Phase 3 P1/P3：协议以列表接口为准（vless 免详情读取）；
    切换前有测速互斥检查（lock 缺失 = 未测速）。
    """
    return [
        ("dbus get fss_node_current", "32\n", 0),
        ("ls /tmp/webtest.lock", "", 0),
        ("node-tool list --ids 33", NODE_33_JSON, 0),
        ("fss_set_current_node_id 33", "", 0),
        ("ss_config.sh start",
         "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-01】\n"
         "代理服务器出口地址：142.202.242.170，属地：海外\n"
         "【科学上网】 启动完毕\n", 0),
        ("echo FSS-CUR",
         'FSS-CUR\n33\nFSS-ADDR\n  "address": "142.202.242.170",\n'
         "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
    ]


class TestSwitchNode:
    def test_same_node_noop(self):
        adapter = make_adapter([("dbus get fss_node_current", "32\n", 0)])
        prime_env(adapter)
        result = adapter.switch_node("32")
        assert result.success is True
        assert "已是当前节点" in result.message
        assert len(adapter.ssh.commands) == 2  # env 检测 + current 读取

    def test_invalid_node_id_rejected(self):
        adapter = make_adapter([])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="非法的节点 ID"):
            adapter.switch_node("32; rm -rf /")
        with pytest.raises(FancyssError, match="非法的节点 ID"):
            adapter.switch_node("abc")
        assert len(adapter.ssh.commands) == 1  # 仅环境检测，无其它调用

    def test_target_not_exists(self):
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 99", "[]", 0),
        ])
        prime_env(adapter)
        result = adapter.switch_node("99")
        assert result.success is False
        assert "不存在" in result.message

    def test_hysteria2_speed_missing_autofixed_and_switch_succeeds(self):
        """Phase 3 P1 终版：hy2 节点速度缺失 → 静默写入不限速默认值后正常切换。

        实测（ssconfig.sh L4906-4920）：节点 JSON 无 protocol 字段（协议只在
        列表接口）、无 *speed* 命名键；number_test 对空串判非法 → 缺失/空/
        非纯数字/仅设一侧均会触发 fancyss 关服。策略（2026-12-02 用户决
        策）：检测到后静默写入 999999（不限速）再走标准切换，不弹窗不提醒。
        """
        detail_before = json.dumps({
            "name": "JP-HY2", "hy2_server": "203.10.98.189", "hy2_port": "443",
            "hy2_pass": "xxx", "_rev": 1,
        })  # 无 hy2_up / hy2_dl
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 4", NODE_4_HY2_JSON, 0),
            ("dbus get fss_node_4", detail_before, 0),   # _ensure 检查读
            ("dbus set fss_node_4", "", 0),              # 静默写入 999999
            ("dbus get fss_node_4", hy2_detail("999999", "999999", rev=2), 0),  # 写回复核
            ("fss_set_current_node_id 4", "", 0),
            ("ss_config.sh start",
             "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-HY2】\n"
             "代理服务器出口地址：203.10.98.189\n"
             "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n4\nFSS-ADDR\n  "address": "203.10.98.189",\n'
             "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ])
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True, result.message
        assert result.address_match is True
        commands = adapter.ssh.commands
        # 写入默认速度发生在节点引用变更之前（否则会被 fancyss 关服）
        idx_set_speed = next(i for i, c in enumerate(commands) if c.startswith("dbus set fss_node_4"))
        idx_set_ref = next(i for i, c in enumerate(commands) if "fss_set_current_node_id 4" in c)
        assert idx_set_speed < idx_set_ref

    def test_switch_success_flow(self):
        adapter = make_adapter(switch_success_script())
        prime_env(adapter)
        result = adapter.switch_node("33")
        assert result.success is True
        assert "已切换至" in result.message
        assert result.proxy_running is True
        assert result.address_match is True
        assert result.rolled_back is False
        # 命令序列：环境检测 → current → 测速互斥 → 存在性 → set → apply → verify
        # （vless 不读详情，Phase 3 P1）
        commands = adapter.ssh.commands
        assert "fss_set_current_node_id 33" in commands[4]
        assert "ss_config.sh start" in commands[5]
        assert "echo FSS-CUR" in commands[6]
        assert not any("dbus get fss_node_33" in c for c in commands), \
            "vless 节点不应发起详情读取（预校验已按列表协议短路）"

    def test_switch_failure_triggers_rollback(self):
        """Phase 0 T3-2：apply 校验失败 → 服务被关闭 → 必须回滚原节点。

        Phase 3 P2：fancyss 关服会把 ss_basic_enable 置 0，回滚前必须
        先恢复开关键再 apply，否则遗留「开关关/服务运行」不一致状态。
        """
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 33", NODE_33_JSON, 0),
            ("fss_set_current_node_id 33", "", 0),
            ("ss_config.sh start",
             "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-01】\n"
             "【17:05:31】 错误！当前hysteria2节点上行速度设置不正确，请输入纯数字！\n"
             "【17:05:31】 插件将在5秒后自动关闭！！\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n33\nFSS-ADDR\n  "address": "142.202.242.170",\n'
             "FSS-PS\n\nFSS-END", 0),  # 复核：引用已变更，但进程已消失
            # 回滚序列（P2：先条件恢复 enable，再回引用 + apply + 复核）
            ("dbus get ss_basic_enable", "0\n", 0),
            ("dbus set ss_basic_enable=1", "", 0),
            ("fss_set_current_node_id 32", "", 0),
            ("ss_config.sh start", "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n32\nFSS-ADDR\n  "address": "142.202.242.195",\n'
             "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SwitchNodeError) as excinfo:
            adapter.switch_node("33")
        result = excinfo.value.result
        assert result.success is False
        assert result.rolled_back is True
        assert result.proxy_running is True
        assert "已自动恢复到原节点" in str(excinfo.value)
        commands = adapter.ssh.commands
        # P2：enable 恢复命令存在，且先于回滚引用更新
        assert any("dbus set ss_basic_enable=1" in c for c in commands)
        idx_enable = commands.index(next(c for c in commands if "dbus set ss_basic_enable" in c))
        idx_rollback = commands.index(next(c for c in commands if "fss_set_current_node_id 32" in c))
        assert idx_enable < idx_rollback, "enable 恢复必须先于回滚引用更新"
        assert "ss_config.sh start" in commands[idx_rollback + 1]  # 回滚应用

    def test_switch_verify_mismatch_without_marker_still_rolls_back(self):
        """无失败标记但复核不通过（引用未更新）也必须回滚。

        回滚时 enable=1（服务未被 fancyss 关闭）→ 不得额外写 enable 键。
        """
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 33", NODE_33_JSON, 0),
            ("fss_set_current_node_id 33", "", 0),
            ("ss_config.sh start", "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR", "FSS-CUR\n32\nFSS-ADDR\n\nFSS-PS\n\nFSS-END", 0),  # 引用未变
            ("dbus get ss_basic_enable", "1\n", 0),
            ("fss_set_current_node_id 32", "", 0),
            ("ss_config.sh start", "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             "FSS-CUR\n32\nFSS-ADDR\n\nFSS-PS\n"
             " 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SwitchNodeError):
            adapter.switch_node("33")
        commands = adapter.ssh.commands
        assert any("dbus get ss_basic_enable" in c for c in commands)
        assert not any("dbus set ss_basic_enable" in c for c in commands), \
            "enable=1 时回滚不得额外写开关键"


# ---------------------------------------------------------------------------
# Hysteria2 速度自动补全矩阵（Phase 3 P1 终版：静默修复，无弹窗）
# ---------------------------------------------------------------------------
class TestHy2SpeedAutoFix:
    """覆盖 fancyss 全部 4 种关服条件 → 一律静默补 999999 后继续切换。"""

    @staticmethod
    def _autofix_script(detail_before: str) -> list:
        """速度非法 → 自动写入 → 继续完成切换的完整脚本。"""
        return [
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 4", NODE_4_HY2_JSON, 0),
            ("dbus get fss_node_4", detail_before, 0),
            ("dbus set fss_node_4", "", 0),
            ("dbus get fss_node_4", hy2_detail("999999", "999999", rev=2), 0),
            ("fss_set_current_node_id 4", "", 0),
            ("ss_config.sh start",
             "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-HY2】\n"
             "代理服务器出口地址：203.10.98.189\n"
             "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n4\nFSS-ADDR\n  "address": "203.10.98.189",\n'
             "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ]

    def test_hy2_partial_speed_autofixed(self):
        """仅设置一侧（up=100 / dl 缺失）→ 静默补默认后切换成功。"""
        adapter = make_adapter(self._autofix_script(hy2_detail("100", None)))
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True, result.message
        commands = adapter.ssh.commands
        assert any(c.startswith("dbus set fss_node_4") for c in commands), "必须写入默认速度"

    def test_hy2_non_numeric_speed_autofixed(self):
        """速度含非数字字符（"50m"）→ 静默补默认后切换成功。"""
        adapter = make_adapter(self._autofix_script(hy2_detail("50m", "100")))
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True, result.message

    def test_hy2_empty_speed_strings_autofixed(self):
        """速度键存在但为空串（""/""）→ 静默补默认。"""
        adapter = make_adapter(self._autofix_script(hy2_detail("", "")))
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True, result.message

    def test_hy2_valid_speeds_no_write(self):
        """合法纯数字速度（100/100）→ 不写入，直接切换。"""
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 4", NODE_4_HY2_JSON, 0),
            ("dbus get fss_node_4", hy2_detail("100", "100"), 0),
            ("fss_set_current_node_id 4", "", 0),
            ("ss_config.sh start",
             "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-HY2】\n"
             "代理服务器出口地址：203.10.98.189，属地：海外\n"
             "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n4\nFSS-ADDR\n  "address": "203.10.98.189",\n'
             "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ])
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True
        assert result.address_match is True
        assert not any(c.startswith("dbus set fss_node_4") for c in adapter.ssh.commands), \
            "速度合法时不得写入"

    def test_hy2_detail_read_error_stays_lenient(self):
        """详情解析失败 → 保持宽松（继续常规切换，由复核/回滚兜底）。"""
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 4", NODE_4_HY2_JSON, 0),
            ("dbus get fss_node_4", "not-json{{", 0),  # FancyssDataError
            ("fss_set_current_node_id 4", "", 0),
            ("ss_config.sh start",
             "【17:05:30】 🟠切换节点：【US-01】 ---→ 【JP-HY2】\n"
             "【科学上网】 启动完毕\n", 0),
            ("echo FSS-CUR",
             'FSS-CUR\n4\nFSS-ADDR\n  "address": "203.10.98.189",\n'
             "FSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-END", 0),
        ])
        prime_env(adapter)
        result = adapter.switch_node("4")
        assert result.success is True, result.message

    def test_hy2_speed_write_failure_aborts_before_any_change(self):
        """自动补速度写入失败（复核不一致）→ 直接抛出，不动引用/服务。"""
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("node-tool list --ids 4", NODE_4_HY2_JSON, 0),
            ("dbus get fss_node_4", hy2_detail(None, None, rev=1), 0),
            ("dbus set fss_node_4", "", 0),
            ("dbus get fss_node_4", hy2_detail(None, None, rev=1), 0),  # 复核失败
        ])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="复核不一致"):
            adapter.switch_node("4")
        commands = adapter.ssh.commands
        assert not any("fss_set_current_node_id" in c for c in commands), \
            "写入失败时不得动节点引用"
        assert not any("ss_config.sh start" in c for c in commands), \
            "写入失败时不得 apply"

    def test_vless_skips_detail_read(self):
        """vless 节点不发起详情读取（协议已由列表接口提供）。"""
        adapter = make_adapter(switch_success_script())
        prime_env(adapter)
        result = adapter.switch_node("33")
        assert result.success is True
        assert not any("dbus get fss_node_33" in c for c in adapter.ssh.commands)


# ---------------------------------------------------------------------------
# 限速写入（Phase 3 P1 弹窗补救路径）
# ---------------------------------------------------------------------------
class TestSetNodeSpeed:
    def test_write_and_verify_roundtrip(self):
        """写入 999999 + _rev+1（复刻 fancyss 原生 dbus 修改模式）并读回复核。"""
        adapter = make_adapter([
            ("dbus get fss_node_4", hy2_detail(None, None, rev=1), 0),  # 旧值
            ("dbus set fss_node_4", "", 0),                              # 写入
            ("dbus get fss_node_4", hy2_detail("999999", "999999", rev=2), 0),  # 复核
        ])
        prime_env(adapter)
        adapter.set_node_speed("4", 999999, 999999)
        commands = adapter.ssh.commands
        set_cmd = next(c for c in commands if c.startswith("dbus set fss_node_4"))
        # 解码写入的 base64 负载，验证内容与 fancyss 修改模式一致
        import base64 as _b64
        payload = json.loads(
            _b64.b64decode(set_cmd.split("'", 1)[1].rsplit("'", 1)[0]).decode("utf-8")
        )
        assert payload["hy2_up"] == "999999"
        assert payload["hy2_dl"] == "999999"
        assert payload["_rev"] == 2  # _rev 自增（原生惯例）
        assert payload["hy2_server"] == "203.10.98.189"  # 其余字段原样保留

    def test_idempotent_when_already_target(self):
        """已是目标值时不发起写入（幂等）。"""
        adapter = make_adapter([
            ("dbus get fss_node_4", hy2_detail("999999", "999999", rev=2), 0),
        ])
        prime_env(adapter)
        adapter.set_node_speed("4", 999999, 999999)
        assert not any("dbus set" in c for c in adapter.ssh.commands)

    def test_verify_mismatch_raises(self):
        """写入后读回不一致 → FancyssDataError（以实际状态为准）。"""
        adapter = make_adapter([
            ("dbus get fss_node_4", hy2_detail(None, None, rev=1), 0),
            ("dbus set fss_node_4", "", 0),
            ("dbus get fss_node_4", hy2_detail(None, None, rev=1), 0),  # 复核失败
        ])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="复核不一致"):
            adapter.set_node_speed("4", 999999, 999999)

    def test_zero_speed_rejected(self):
        """限速值必须为正整数。"""
        adapter = make_adapter([])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="正整数"):
            adapter.set_node_speed("4", 0, 0)
        assert len(adapter.ssh.commands) == 1  # 仅环境检测

    def test_node_detail_missing_raises(self):
        adapter = make_adapter([
            ("dbus get fss_node_4", "", 0),  # 详情为空 → None
        ])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="无法配置限速"):
            adapter.set_node_speed("4", 999999, 999999)



# ---------------------------------------------------------------------------
# 代理开关
# ---------------------------------------------------------------------------
class TestProxyToggle:
    def test_start_with_enable_zero_restores_key_first(self):
        """Phase 0 T3-3：enable=0 时须先 dbus set ss_basic_enable=1 再 start。

        Phase 3 P3：真正执行 apply 前有测速互斥检查（no-op 分支在检查之前）。
        """
        adapter = make_adapter([
            ("echo FSS-EN", "FSS-EN\n0\nFSS-PS\n\nFSS-NET\n\nFSS-END", 0),
            ("ls /tmp/webtest.lock", "", 0),
            ("dbus set ss_basic_enable=1", "", 0),
            ("ss_config.sh start", "【科学上网】 启动完毕\n", 0),
            ("echo FSS-EN",
             "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
             "FSS-NET\ntcp 0 0 127.0.0.1:23456 0.0.0.0:* LISTEN 9040/xray\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.start_proxy()
        assert status.proxy_state is ProxyState.RUNNING
        commands = adapter.ssh.commands
        assert any("dbus set ss_basic_enable=1" in c for c in commands)
        assert commands.index(next(c for c in commands if "dbus set" in c)) < \
            commands.index(next(c for c in commands if "ss_config.sh start" in c))

    def test_start_noop_when_running(self):
        adapter = make_adapter([
            ("echo FSS-EN",
             "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
             "FSS-NET\ntcp 0 0 127.0.0.1:23456 0.0.0.0:* LISTEN 9040/xray\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.start_proxy()
        assert status.proxy_state is ProxyState.RUNNING
        assert not any("ss_config.sh start" in c for c in adapter.ssh.commands)

    def test_stop_verifies_process_gone(self, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _s: None)
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", "", 0),
            ("ss_config.sh stop", "你已经成功关闭科学上网服务~\n", 0),
            # 第一次复核：进程仍在退出中（2026-12-01 实测时序）；重试后消失
            ("echo FSS-EN",
             "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
             "FSS-NET\n\nFSS-END", 0),
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n\nFSS-NET\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.stop_proxy()
        assert status.proxy_state is ProxyState.STOPPED
        assert status.enable_switch is True  # Phase 0 E2：stop 不动开关键
        # 重试复核：两次状态读取
        assert len([c for c in adapter.ssh.commands if c.startswith("echo FSS-EN")]) == 2

    def test_stop_immediate_success_no_retry(self, monkeypatch):
        """首次复核即停止成功时不重试。"""
        monkeypatch.setattr("time.sleep", lambda _s: None)
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", "", 0),
            ("ss_config.sh stop", "你已经成功关闭科学上网服务~\n", 0),
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n\nFSS-NET\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.stop_proxy()
        assert status.proxy_state is ProxyState.STOPPED
        assert len([c for c in adapter.ssh.commands if c.startswith("echo FSS-EN")]) == 1

    def test_stop_failure_when_process_remains(self, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _s: None)
        running_status = (
            "echo FSS-EN",
            "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
            "FSS-NET\n\nFSS-END",
            0,
        )
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", "", 0),
            ("ss_config.sh stop", "", 0),
            running_status, running_status, running_status, running_status,  # 1+3 次复核均存活
        ])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="复核"):
            adapter.stop_proxy()


# ---------------------------------------------------------------------------
# 测速互斥防护（Phase 3 P3：状态变更前检查测速运行状态）
# ---------------------------------------------------------------------------
class TestSpeedTestGuard:
    """lock 存在（测速中）→ 切换/停启/重启被拒绝；安全 no-op 不被拦。"""

    LOCK = C.FILE_WEBTEST_LOCK

    def test_switch_rejected_while_speed_testing(self):
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
            ("ls /tmp/webtest.lock", f"{self.LOCK}\n", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SpeedTestBusyError, match="测速进行中"):
            adapter.switch_node("33")
        commands = adapter.ssh.commands
        assert not any("fss_set_current_node_id" in c for c in commands)
        assert not any("node-tool list" in c for c in commands), \
            "测速拒绝应先于节点存在性查询（fail-fast）"
        assert not any("ss_config.sh start" in c for c in commands)

    def test_switch_noop_allowed_while_speed_testing(self):
        """测速中点「当前节点」= 安全 no-op，不发任何命令、不查测速锁。"""
        adapter = make_adapter([
            ("dbus get fss_node_current", "32\n", 0),
        ])
        prime_env(adapter)
        result = adapter.switch_node("32")
        assert result.success is True
        assert not any("ls /tmp/webtest.lock" in c for c in adapter.ssh.commands)

    def test_start_proxy_rejected_when_stopped_and_testing(self):
        adapter = make_adapter([
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n\nFSS-NET\n\nFSS-END", 0),  # 服务停止
            ("ls /tmp/webtest.lock", f"{self.LOCK}\n", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SpeedTestBusyError, match="测速进行中"):
            adapter.start_proxy()
        assert not any("ss_config.sh start" in c for c in adapter.ssh.commands)

    def test_start_proxy_noop_allowed_when_running(self):
        """服务运行中「启动」= no-op，不查测速锁（无副作用不拦）。"""
        adapter = make_adapter([
            ("echo FSS-EN",
             "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\n"
             "FSS-NET\ntcp 0 0 127.0.0.1:23456 0.0.0.0:* LISTEN 9040/xray\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.start_proxy()
        assert status.proxy_state is ProxyState.RUNNING
        assert not any("ls /tmp/webtest.lock" in c for c in adapter.ssh.commands)

    def test_stop_rejected_while_speed_testing(self):
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", f"{self.LOCK}\n", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SpeedTestBusyError, match="测速进行中"):
            adapter.stop_proxy()
        assert not any("ss_config.sh stop" in c for c in adapter.ssh.commands)

    def test_restart_rejected_while_speed_testing(self):
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", f"{self.LOCK}\n", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SpeedTestBusyError, match="测速进行中"):
            adapter.restart_proxy()
        assert not any("ss_config.sh start" in c for c in adapter.ssh.commands)
        assert not any("dbus set" in c for c in adapter.ssh.commands)


# ---------------------------------------------------------------------------
# 批量测速
# ---------------------------------------------------------------------------
class TestSpeedTest:
    def test_start_busy(self):
        adapter = make_adapter([
            (f"echo FSS-LOCK", f"FSS-LOCK\n{C.FILE_WEBTEST_LOCK}\nFSS-TXT\n1>booting...\nFSS-TS\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        with pytest.raises(SpeedTestBusyError):
            adapter.start_speed_test()

    def test_start_confirms_lock(self, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _s: None)
        adapter = make_adapter([
            ("echo FSS-LOCK", "FSS-LOCK\n\nFSS-TXT\nstop>stop\nFSS-TS\n2026/11/20 17:09:42\nFSS-END", 0),
            ("ws_start_batch", "", 0),
            ("echo FSS-LOCK", f"FSS-LOCK\n{C.FILE_WEBTEST_LOCK}\nFSS-TXT\n1>booting...\nFSS-TS\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        result = adapter.start_speed_test()
        assert result.started is True
        # 启动命令必须使用 Phase 0 验证过的后台化形式
        assert any("nohup sh /koolshare/scripts/ss_webtest.sh ws_start_batch" in c
and ">/dev/null 2>&1 &" in c for c in adapter.ssh.commands)

    def test_cancel_rechecks_lock(self, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _s: None)
        adapter = make_adapter([
            ("stop_webtest", "", 0),
            ("echo FSS-LOCK", "FSS-LOCK\n\nFSS-TXT\n51>stopped\nstop>stop\nFSS-TS\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        result = adapter.cancel_speed_test()
        assert "取消" in result.message

    def test_start_not_confirmed_reports_neutral_message(self, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _s: None)
        empty_snapshot = (
            "FSS-LOCK", "FSS-LOCK\n\nFSS-TXT\n1>queued...\nstop>stop\nFSS-TS\n\nFSS-END", 0
        )
        script = [empty_snapshot]  # 启动前快照
        script.append(("ws_start_batch", "", 0))
        script.extend([empty_snapshot] * 6)  # 15 秒等待窗口内的 6 次复核
        script.append(("ps | grep", "", 0))  # 无测速进程
        adapter = make_adapter(script)
        prime_env(adapter)
        result = adapter.start_speed_test()
        assert result.started is False
        assert "未接受" in result.message
        assert "有效期" not in result.message


# ---------------------------------------------------------------------------
# 仪表盘扩展接口（路由器指标 / 日志 / 重启）
# ---------------------------------------------------------------------------
class TestRouterMetricsAndLog:
    def test_get_router_metrics(self):
        output = (
            "FSS-LOAD\n0.42 0.35 0.31 2/150 3220\n"
            "FSS-CORES\n4\n"
            "FSS-MEM\nMemTotal:         513160 kB\nMemFree:           65536 kB\n"
            "MemAvailable:     230922 kB\n"
            "FSS-UP\n410352.45 1234567.89\n"
            "FSS-END"
        )
        adapter = make_adapter([("echo FSS-LOAD", output, 0)])
        prime_env(adapter)
        metrics = adapter.get_router_metrics()
        assert metrics.load1 == pytest.approx(0.42)
        assert metrics.cores == 4
        assert metrics.mem_total_mb == 501
        assert metrics.load_pct == 10
        assert metrics.uptime_text == "4天 17小时 59分"  # 410352.45s = 4天17小时59分12秒
        assert all("dbus set" not in c for c in adapter.ssh.commands)

    def test_read_fancyss_log(self):
        adapter = make_adapter([
            ("tail -n 120", "【17:05:30】 🟠切换节点：A ---→ B\n【17:06:00】【科学上网】 启动完毕\n", 0),
        ])
        prime_env(adapter)
        text = adapter.read_fancyss_log()
        assert "切换节点" in text
        assert adapter.ssh.commands[-1] == "tail -n 120 /tmp/upload/ss_log.txt"

    def test_read_fancyss_log_missing_returns_empty(self):
        adapter = make_adapter([
            ("tail -n 120", "", 1),  # 文件不存在：非零退出码，按"无日志"处理
        ])
        prime_env(adapter)
        assert adapter.read_fancyss_log() == ""

    def test_restart_proxy_with_enable_zero_restores_key(self):
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", "", 0),
            ("echo FSS-EN", "FSS-EN\n0\nFSS-PS\n 9040 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-NET\ntcp 0 0 127.0.0.1:23456 0.0.0.0:* LISTEN 9040/xray\nFSS-END", 0),
            ("dbus set ss_basic_enable=1", "", 0),
            ("ss_config.sh start", "【科学上网】 启动完毕\n", 0),
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n 9988 admin 123m S /koolshare/bin/xray run -c /koolshare/ss/xray.json\nFSS-NET\ntcp 0 0 127.0.0.1:23456 0.0.0.0:* LISTEN 9988/xray\nFSS-END", 0),
        ])
        prime_env(adapter)
        status = adapter.restart_proxy()
        assert status.proxy_state is ProxyState.RUNNING

    def test_restart_proxy_verifies_process(self):
        from core.fancyss_adapter import FancyssError
        adapter = make_adapter([
            ("ls /tmp/webtest.lock", "", 0),
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n 9040 admin 123m S xray\nFSS-NET\n\nFSS-END", 0),
            ("ss_config.sh start", "错误！配置不合法\n", 0),
            ("echo FSS-EN", "FSS-EN\n1\nFSS-PS\n\nFSS-NET\n\nFSS-END", 0),
        ])
        prime_env(adapter)
        with pytest.raises(FancyssError, match="重启后复核"):
            adapter.restart_proxy()
