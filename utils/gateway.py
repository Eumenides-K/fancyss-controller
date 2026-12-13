"""默认网关自动探测（首次运行生成默认配置时使用）。

仅读取系统路由表（Windows `route print -4 0.0.0.0`），全程只读，
不修改任何网络配置。探测结果用于预填 config.yaml 的 router.host；
探测失败（非 Windows 平台、命令不可用、输出无法解析）返回 None，
由调用方决定兜底地址（app.config.FALLBACK_ROUTER_HOST = 192.168.50.1）。

解析要点：
- route print 的表头文案随系统语言变化（英文 Active Routes / 中文 活动路由），
  但数据行恒为「目标 掩码 网关 接口 跃点数」五列数值/地址；
- 中文 Windows 输出为 GBK 编码，需按 utf-8 → gbk 顺序尝试解码；
- 网关列可能为 On-link（在链路上）等非 IP 文本，视为不可判定跳过；
- 「持久路由」段可能残留失效的静态默认路由，须排除，只认活动路由段。
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys

from utils.logger import get_logger

logger = get_logger(__name__)

# 路由数据行：目标 掩码 网关 接口 跃点数（末列必须为纯数字，排除表头/接口列表）
_ROUTE_ROW_RE = re.compile(r"^\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)\s*$")

# 活动路由 / 持久路由段落标记（覆盖中英文系统；匹配前已转小写）
_ACTIVE_SECTION_MARKERS = ("active routes", "活动路由")
_PERSISTENT_SECTION_MARKERS = ("persistent routes", "永久路由")

_DETECT_TIMEOUT_SECONDS = 5


def _is_valid_gateway(value: str) -> bool:
    """网关列须为合法 IPv4，且排除未指定地址与环回地址。"""
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    return addr.version == 4 and not addr.is_unspecified and not addr.is_loopback


def _decode_output(raw: bytes) -> str:
    """route print 输出解码：英文系统为 ASCII，中文系统为 GBK（控制台代码页）。"""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_row(line: str) -> tuple[str, int] | None:
    """单行解析：IPv4 默认路由行返回 (网关, 跃点数)，其余返回 None。"""
    match = _ROUTE_ROW_RE.match(line)
    if match is None:
        return None
    dest, mask, gateway, _interface, metric = match.groups()
    if dest != "0.0.0.0" or mask != "0.0.0.0":
        return None
    if not _is_valid_gateway(gateway):
        return None
    return gateway, int(metric)


def _rows_between_markers(lines: list[str]) -> list[tuple[str, int]] | None:
    """提取「活动路由」段内的候选行；段落标记不可识别时返回 None（触发宽松扫描）。"""
    candidates: list[tuple[str, int]] = []
    in_active = False
    for line in lines:
        stripped = line.strip().lower()
        if not in_active:
            if any(marker in stripped for marker in _ACTIVE_SECTION_MARKERS):
                in_active = True
            continue
        if any(marker in stripped for marker in _PERSISTENT_SECTION_MARKERS):
            break  # 进入持久路由段：可能含失效静态路由，一律忽略
        row = _parse_row(line)
        if row is not None:
            candidates.append(row)
    if not in_active:
        return None
    return candidates


def parse_route_print(output: str) -> str | None:
    """解析 `route print -4 0.0.0.0` 输出，返回跃点数最小的有效网关；无则 None。

    - 仅取 IPv4 默认路由行（目标与掩码均为 0.0.0.0）；
    - 多张网卡/多条默认路由时取跃点数最小者（即实际生效的默认路径）；
    - 优先只认「活动路由」段（排除持久路由残留）；段落标记不可识别时
      宽松回退为全表扫描，保证非中英文系统下仍可尝试解析。
    """
    lines = output.splitlines()
    candidates = _rows_between_markers(lines)
    if candidates is None:
        candidates = [row for line in lines if (row := _parse_row(line)) is not None]

    best: dict[str, int] = {}
    for gateway, metric in candidates:
        best[gateway] = min(best.get(gateway, metric), metric)
    if not best:
        return None
    return min(best.items(), key=lambda kv: kv[1])[0]


def detect_default_gateway() -> str | None:
    """探测系统 IPv4 默认网关；失败返回 None（只读探测，绝不抛异常）。"""
    if sys.platform != "win32":
        logger.debug("非 Windows 平台，跳过默认网关探测")
        return None
    try:
        # CREATE_NO_WINDOW：GUI 形态下调用子进程不闪控制台窗口（POSIX 无此属性）
        completed = subprocess.run(
            ["route", "print", "-4", "0.0.0.0"],
            capture_output=True,
            timeout=_DETECT_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("默认网关探测失败（route print 调用异常）：%s", exc)
        return None
    if completed.returncode != 0:
        logger.warning(
            "默认网关探测失败（route print 退出码 %s）：%s",
            completed.returncode,
            _decode_output(completed.stderr or b"").strip() or "无 stderr 输出",
        )
        return None
    gateway = parse_route_print(_decode_output(completed.stdout or b""))
    if gateway is None:
        logger.warning("默认网关探测失败：route print 输出中未找到可用的 IPv4 默认路由")
    else:
        logger.info("已探测到系统默认网关：%s", gateway)
    return gateway
