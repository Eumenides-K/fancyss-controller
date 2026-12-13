"""credentials.py 平台守卫回归测试（PyInstaller 打包前置，Phase 3 任务 5）。

背景：utils/credentials.py 顶层原本无条件 `ctypes.WinDLL("crypt32")`，
而非 Windows 平台（macOS 分发目标）`ctypes.WinDLL` / `ctypes.wintypes`
不存在 → ui/main_window.py 顶层 import credentials 时进程直接崩溃，
PyInstaller 打出的 macOS 包无法启动。

守卫契约（修复后，非 Windows 平台）：
- 模块可正常导入（含 ui.main_window 整条 import 链）；
- DPAPI_AVAILABLE=False；
- 保存密码抛 CredentialError（不落盘）；
- 加载密码静默返回空串（AC014：不阻断启动）；
- 文件管理操作（exists/clear）作为纯文件操作保持可用；
- Windows：行为与修复前完全一致（真实 DPAPI 测试见 test_credentials.py）。

验证方式：在干净子进程中把 sys.platform 伪造为目标平台后从零
import 整条链，结果以 JSON 回传主进程断言 —— 与主进程测试状态完全
隔离（reload 方案会重新定义 CredentialError 等类对象、破坏
main_window 等已加载模块持有的旧引用，故不采用）。
"""

import json
import subprocess
import sys
from pathlib import Path

import utils.credentials as cred

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 子进程探针：伪造非 Windows 平台后从零 import，逐项收集守卫行为证据。
# 顺序敏感：sys.platform 必须在 import utils.credentials 之前改写。
_PROBE = r"""
import base64, json, sys, tempfile
from pathlib import Path

sys.platform = "darwin"  # noqa: E401 伪造非 Windows（须先于任何业务模块 import）

import utils.credentials as c  # 若守卫失效，这里会直接抛错 → 子进程退出码非 0
result = {}

result["dpapi_available"] = c.DPAPI_AVAILABLE
result["importable"] = True

# 保存：应抛 CredentialError 且不落盘
with tempfile.TemporaryDirectory() as td:
    path = Path(td) / "credentials.dat"
    try:
        c.save_stored_password(path, "192.168.5.2", "admin", "pw")
        result["save_error"] = ""
    except c.CredentialError as e:
        result["save_error"] = str(e)
    result["save_no_file"] = not path.exists()

    # 加载：文件存在/缺失均静默返回空串
    payload = {"version": c.CREDENTIALS_VERSION, "host": "192.168.5.2",
               "username": "admin", "encrypted": base64.b64encode(b"x").decode("ascii")}
    path.write_text(json.dumps(payload), encoding="utf-8")
    result["load_existing_empty"] = c.load_stored_password(path, "192.168.5.2", "admin") == ""
    result["load_missing_empty"] = c.load_stored_password(path.parent / "none.dat", "h", "u") == ""

    # 文件管理：纯文件操作保持平台无关
    result["file_ops_ok"] = (
        c.stored_password_exists(path) is True
        and (c.clear_stored_password(path) or True)
        and c.stored_password_exists(path) is False
    )

# 整条应用 import 链（ui.main_window → utils.credentials）必须不崩：
# 这是 PyInstaller macOS 包能启动的硬前提（main.py 顶层 → main_window）。
import ui.main_window  # noqa: F401
result["main_window_importable"] = True

print(json.dumps(result))
"""


def _run_probe() -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=120,
        env={"PYTHONIOENCODING": "utf-8", **__import__("os").environ},
    )
    assert proc.returncode == 0, (
        f"子进程在伪造非 Windows 平台时崩溃（守卫失效）：\n"
        f"returncode={proc.returncode}\n{proc.stderr[-3000:]}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestNonWindowsGuard:
    def test_module_importable_and_flag_off(self):
        """非 Windows：模块可导入（fixture 探针本身）且 DPAPI 旗标关闭。"""
        result = _run_probe()
        assert result["importable"] is True
        assert result["dpapi_available"] is False

    def test_save_raises_platform_error_and_no_file(self):
        """非 Windows：保存密码抛 CredentialError（含平台提示），不写凭据文件。"""
        result = _run_probe()
        assert "不支持" in result["save_error"]
        assert result["save_no_file"] is True

    def test_load_returns_empty_silently(self):
        """非 Windows：加载凭据静默返回空串（文件存在/缺失一致，AC014）。"""
        result = _run_probe()
        assert result["load_existing_empty"] is True
        assert result["load_missing_empty"] is True

    def test_file_management_ops_still_work(self):
        """非 Windows：exists/clear 纯文件操作保持可用（清理路径不崩溃）。"""
        result = _run_probe()
        assert result["file_ops_ok"] is True

    def test_main_window_import_chain_survives(self):
        """非 Windows：ui.main_window 整条 import 链不崩（macOS 打包硬前提）。"""
        result = _run_probe()
        assert result["main_window_importable"] is True


class TestPlatformFlagConsistency:
    def test_flag_matches_actual_platform(self):
        """主进程自洽断言：Windows=True / 非 Windows=False（不 reload，零污染）。"""
        assert cred.DPAPI_AVAILABLE is (sys.platform == "win32")
