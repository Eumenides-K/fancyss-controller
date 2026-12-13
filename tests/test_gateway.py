"""utils.gateway：默认网关探测测试（纯解析 + subprocess 封装 mock，不发真实命令）。"""

import subprocess
import sys

import pytest

from utils.gateway import detect_default_gateway, parse_route_print

# ----------------------------------------------------------------解析：route print 输出

_EN_OUTPUT = """\
===========================================================================

Interface List
 11...aa bb cc dd ee ff ... Intel(R) Wi-Fi 6 AX201 160MHz
  1...aa bb cc dd ee ff ... Microsoft Wi-Fi Direct Virtual Adapter
===========================================================================

IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.168.5.1    192.168.5.23     25
       192.168.5.0    255.255.255.0          On-link     192.168.5.23    281
===========================================================================
Persistent Routes:
  None
"""

_ZH_OUTPUT = """\
===========================================================================

接口列表
 11...aa bb cc dd ee ff ... Intel(R) Wi-Fi 6 AX201 160MHz
===========================================================================

IPv4 路由表
===========================================================================
活动路由
网络目标           网络掩码          网关       接口   跃点数
          0.0.0.0          0.0.0.0    192.168.50.1   192.168.50.23     25
     192.168.50.0    255.255.255.0          On-link    192.168.50.23    281
===========================================================================
永久路由:
  无
"""


def test_parse_english_output_single_default_route():
    assert parse_route_print(_EN_OUTPUT) == "192.168.5.1"


def test_parse_chinese_output_single_default_route():
    assert parse_route_print(_ZH_OUTPUT) == "192.168.50.1"


def test_parse_multiple_default_routes_lowest_metric_wins():
    output = (
        "Active Routes:\n"
        "Network Destination        Netmask          Gateway       Interface  Metric\n"
        "          0.0.0.0          0.0.0.0        10.0.0.1       10.0.0.5    100\n"
        "          0.0.0.0          0.0.0.0      192.168.5.1    192.168.5.23     25\n"
    )
    assert parse_route_print(output) == "192.168.5.1"


def test_parse_same_gateway_repeated_keeps_min_metric():
    output = (
        "Active Routes:\n"
        "          0.0.0.0          0.0.0.0      192.168.5.1    192.168.5.23     50\n"
        "          0.0.0.0          0.0.0.0      192.168.5.1    192.168.5.23     25\n"
    )
    assert parse_route_print(output) == "192.168.5.1"


def test_parse_on_link_only_returns_none():
    output = (
        "Active Routes:\n"
        "Network Destination        Netmask          Gateway       Interface  Metric\n"
        "          0.0.0.0          0.0.0.0          On-link     192.168.5.23    281\n"
    )
    assert parse_route_print(output) is None


def test_parse_loopback_gateway_excluded():
    output = (
        "Active Routes:\n"
        "          0.0.0.0          0.0.0.0      127.0.0.1       127.0.0.1      1\n"
    )
    assert parse_route_print(output) is None


def test_parse_persistent_route_ignored():
    """活动段无非默认路由、持久段残留静态默认路由：不采纳失效路由。"""
    output = (
        "Active Routes:\n"
        "Network Destination        Netmask          Gateway       Interface  Metric\n"
        "       192.168.5.0    255.255.255.0          On-link     192.168.5.23    281\n"
        "===========================================================================\n"
        "Persistent Routes:\n"
        "          0.0.0.0          0.0.0.0        10.9.9.9       10.9.9.9      1\n"
    )
    assert parse_route_print(output) is None


def test_parse_without_active_marker_falls_back_to_full_scan():
    """段落标记不可识别（其他语言系统）：宽松回退为全表扫描。"""
    output = (
        "Table de routage IPv4\n"
        "          0.0.0.0          0.0.0.0      172.16.0.1     172.16.0.9     10\n"
    )
    assert parse_route_print(output) == "172.16.0.1"


def test_parse_non_default_rows_ignored():
    output = (
        "Active Routes:\n"
        "Network Destination        Netmask          Gateway       Interface  Metric\n"
        "       192.168.5.0    255.255.255.0      192.168.5.1    192.168.5.23    281\n"
    )
    assert parse_route_print(output) is None


@pytest.mark.parametrize(
    "output",
    [
        "",
        "route: 命令执行失败",
        "Active Routes:\n  None\n",
    ],
)
def test_parse_unusable_output_returns_none(output: str):
    assert parse_route_print(output) is None


# ----------------------------------------------------------------探测：detect_default_gateway


def _fake_run(stdout: bytes, returncode: int = 0, stderr: bytes = b""):
    def fake(*args, **kwargs):
        return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)

    return fake


def test_detect_success_utf8(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", _fake_run(_EN_OUTPUT.encode("utf-8")))
    assert detect_default_gateway() == "192.168.5.1"


def test_detect_decodes_gbk_chinese_output(monkeypatch: pytest.MonkeyPatch):
    """中文 Windows 的 route print 为 GBK 输出，须正确解码后再解析。"""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", _fake_run(_ZH_OUTPUT.encode("gbk")))
    assert detect_default_gateway() == "192.168.50.1"


def test_detect_nonzero_returncode_returns_none(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", _fake_run(b"", returncode=1))
    assert detect_default_gateway() is None


def test_detect_unparseable_output_returns_none(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", _fake_run(b"garbage\n"))
    assert detect_default_gateway() is None


def test_detect_timeout_returns_none(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def fake_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="route", timeout=5)

    monkeypatch.setattr(subprocess, "run", fake_timeout)
    assert detect_default_gateway() is None


def test_detect_oserror_returns_none(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def fake_missing(*args, **kwargs):
        raise FileNotFoundError("route")

    monkeypatch.setattr(subprocess, "run", fake_missing)
    assert detect_default_gateway() is None


def test_detect_non_windows_skipped(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "linux")
    called = False

    def fake_run(*args, **kwargs):
        nonlocal called
        called = True
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert detect_default_gateway() is None
    assert called is False  # 非 Windows 不应发起子进程
