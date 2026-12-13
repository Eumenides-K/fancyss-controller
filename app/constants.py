"""应用级常量：版本、FancySS 远端组件路径与超时档位。

远端路径与调用方式全部来自 Phase 0 技术预研实机验证结论
（docs/phase0/01-FancySS接口分析.md）：
- 一律使用绝对路径（路由器默认 PATH 不含 /koolshare/bin）；
- 这些是 FancySS 3.x 的约定路径，与具体设备型号无关。
"""

from __future__ import annotations

APP_NAME = "FancySS Controller"
APP_VERSION = "0.1.0"
ORG_NAME = "FancySS Controller"

# ---------------------------------------------------------------------------
# FancySS 远端组件（Phase 0 实测，TUF-BE3600 / FancySS 3.5.30 / schema 2）
# ---------------------------------------------------------------------------
TOOL_NODE = "/koolshare/bin/node-tool"
TOOL_STATUSCTL = "/koolshare/bin/statusctl"
SCRIPT_CONFIG = "/koolshare/scripts/ss_config.sh"
SCRIPT_BASE = "/koolshare/scripts/ss_base.sh"
SCRIPT_NODE_COMMON = "/koolshare/scripts/ss_node_common.sh"
SCRIPT_WEBTEST = "/koolshare/scripts/ss_webtest.sh"

FILE_VERSION = "/koolshare/ss/version"
FILE_XRAY_CONFIG = "/koolshare/ss/xray.json"
FILE_WEBTEST_TXT = "/tmp/upload/webtest.txt"
FILE_WEBTEST_LOCK = "/tmp/webtest.lock"

# 插件运行状态（2026-12-05 路由器实测，Zig status-tool v0.1.3 原生链路）：
# - TOOL_STATUS_TOOL：statusctl probe-once（serve 模式按需探测）失败时的
#   一次性探测兜底（fancyss 子命令带 URL/IPv6/socks5 参数，对齐 ss_status.sh）；
# - FILE_STATUS_CACHE：故障转移模式后台 daemon 周期写入的缓存（前端只读）；
# - FILE_STATUS_FRONT_CACHE：serve/daemon 维护的 legacy 前端缓存（最终兜底）。
TOOL_STATUS_TOOL = "/koolshare/bin/status-tool"
FILE_STATUS_CACHE = "/tmp/upload/ss_status.txt"
FILE_STATUS_FRONT_CACHE = "/tmp/upload/ss_status_front.txt"

# 默认检测网址（ss_base.sh get_fancyss_default_curl/furl 原值；dbus 自定义优先）
DEFAULT_CHINA_URL = "http://connectivitycheck.platform.hicloud.com/generate_204"
DEFAULT_FOREIGN_URL = "http://www.google.com/generate_204"

# FancySS 本地 socks 端口（Phase 0 实测：xray 固定监听 127.0.0.1:23456）
XRAY_SOCKS_PORT = 23456

# 主代理进程在 ps 输出中的判定特征（排除测速专用 wt-xray 实例）
XRAY_MAIN_MARKER = "/koolshare/ss/xray.json"

# 环境探测的目标/兼容范围（PRD 兼容性：FancySS 3.x + schema 2）
SUPPORTED_SCHEMA = "2"
SUPPORTED_VERSION_PREFIX = "3."
VERIFIED_VERSION = "3.5.30"

# 节点切换中 fss_set_current_node_id 需要加载的函数库（Phase 0 §4.3）
NODE_LIB_SOURCES = f". {SCRIPT_BASE}; . {SCRIPT_NODE_COMMON}"

# Hysteria2 「不限速」默认速度（mbps）。Phase 3 P1 实测（2026-12-02）：
# fancyss 校验要求 hy2_up/hy2_dl 必须为纯数字且两侧成对（ssconfig.sh
# number_test 对空串判非法），订阅节点常缺失该字段 → 切换即触发服务整体关闭。
# 999999 与 Web 端同单位（get_value_speed 输出 "999999mbps"），≈1Gbps 上限，
# 实机验证写入后切换成功且服务保持运行。
HY2_UNLIMITED_SPEED_MBPS = 999999

# ---------------------------------------------------------------------------
# 命令超时档位（秒）：远端命令本地 subprocess 超时（Phase 0 §7：busybox 无可靠
# timeout 语法，超时由本地控制）
# ---------------------------------------------------------------------------
TIMEOUT_QUICK = 15          # 只读探测 / dbus 键值读取
TIMEOUT_COMMAND = 30        # 默认命令超时（config.ssh.command_timeout 同源）
TIMEOUT_APPLY = 120         # 节点切换 / 代理启停（实测 15~25s，留足余量）
TIMEOUT_WEBTEST_START = 30  # 批量测速启动（立即返回）
TIMEOUT_CANCEL_VERIFY = 10  # 取消测速后的复核等待窗口
