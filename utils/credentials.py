"""SSH 密码加密持久化（PRD AC014 修订版：「记住密码」功能）。

方案：Windows DPAPI（Data Protection API，CryptProtectData / CryptUnprotectData）。
- 密文仅当前 Windows 账户 + 当前机器可解密，凭据文件被拷贝到其他机器 /
  账户后无法解密（操作系统托管密钥，应用自身不保存任何密钥）；
- 带应用专属熵（entropy），同账户下其他程序无法直接复用密文；
- 零第三方依赖（ctypes 调用 crypt32.dll）；
- 非 Windows 平台（macOS 分发用）守卫：模块可正常导入，DPAPI 不可用 ——
  保存密码抛 CredentialError、加载密码静默返回空串（AC014 语义保持，
  不阻断启动），「记住密码」实际只在 Windows 生效。

存储契约（credentials.dat，JSON，UTF-8）：
    {"version": 1, "host": "...", "username": "...", "encrypted": "<base64>"}
- host / username 为明文（与 config.yaml 一致，非敏感）；encrypted 为 DPAPI 密文；
- 加载时校验 version 与 host / username 与当前配置匹配，不匹配视为失效（返回空）；
- 任何读取失败（文件缺失 / JSON 损坏 / 解密失败 / 字段不符）统一返回空串，
  由 UI 引导用户重新输入，不抛出异常中断启动。
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from utils.logger import get_logger

logger = get_logger(__name__)

CREDENTIALS_VERSION = 1
ENTROPY = b"FancySS Controller::ssh-credentials::v1"


class CredentialError(Exception):
    """凭据保存/维护失败（面向用户的异常）。"""


# ---------------------------------------------------------------------------
# Windows DPAPI 封装（仅 Windows 可用；其他平台安全降级）
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.c_void_p),
        ]

    # --- Win32 API 类型声明（64 位下指针必须显式声明，否则按 int 转换溢出）---
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

    _LocalFree = _kernel32.LocalFree
    _LocalFree.argtypes = [ctypes.c_void_p]
    _LocalFree.restype = ctypes.c_void_p

    _CryptProtectData = _crypt32.CryptProtectData
    _CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),   # pDataIn
        wintypes.LPCWSTR,             # szDataDescr
        ctypes.POINTER(_DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,              # pvReserved
        ctypes.c_void_p,              # pPromptStruct
        wintypes.DWORD,               # dwFlags
        ctypes.POINTER(_DATA_BLOB),   # pDataOut
    ]
    _CryptProtectData.restype = wintypes.BOOL

    _CryptUnprotectData = _crypt32.CryptUnprotectData
    _CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),   # pDataIn
        ctypes.POINTER(wintypes.LPWSTR),  # ppszDataDescr
        ctypes.POINTER(_DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,              # pvReserved
        ctypes.c_void_p,              # pPromptStruct
        wintypes.DWORD,               # dwFlags
        ctypes.POINTER(_DATA_BLOB),   # pDataOut
    ]
    _CryptUnprotectData.restype = wintypes.BOOL

    DPAPI_AVAILABLE = True
else:  # macOS / 其他平台：DPAPI 不可用，模块照常导入（防止启动崩溃）
    DPAPI_AVAILABLE = False


def _blob_from_bytes(data: bytes) -> tuple["_DATA_BLOB", "ctypes.Array"]:
    """构造 DATA_BLOB；返回 (blob, 底层 buffer 引用) —— buffer 必须在调用期内存活。"""
    buffer = ctypes.create_string_buffer(data, max(len(data), 1))
    blob = _DATA_BLOB()
    blob.cbData = len(data)
    blob.pbData = ctypes.cast(buffer, ctypes.c_void_p)
    return blob, buffer


def _free_blob(blob: "_DATA_BLOB") -> None:
    if blob.pbData:
        _LocalFree(blob.pbData)


def _protect(data: bytes) -> bytes:
    """DPAPI 加密（CurrentUser 范围）。"""
    if not DPAPI_AVAILABLE:
        raise OSError("DPAPI 仅 Windows 可用")
    in_blob, _in_buf = _blob_from_bytes(data)
    entropy_blob, _entropy_buf = _blob_from_bytes(ENTROPY)
    out_blob = _DATA_BLOB()
    ok = _CryptProtectData(
        ctypes.byref(in_blob),
        None,                      # szDataDescr
        ctypes.byref(entropy_blob),
        None,                      # pvReserved
        None,                      # pPromptStruct
        0,                         # dwFlags：当前用户，无 UI
        ctypes.byref(out_blob),
    )
    if not ok:
        code = ctypes.get_last_error() or ctypes.windll.kernel32.GetLastError()
        raise OSError(f"CryptProtectData 失败（错误码 {code}）")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _free_blob(out_blob)


def _unprotect(data: bytes) -> bytes:
    """DPAPI 解密（CurrentUser 范围）；失败抛 OSError。"""
    if not DPAPI_AVAILABLE:
        raise OSError("DPAPI 仅 Windows 可用")
    in_blob, _in_buf = _blob_from_bytes(data)
    entropy_blob, _entropy_buf = _blob_from_bytes(ENTROPY)
    out_blob = _DATA_BLOB()
    ok = _CryptUnprotectData(
        ctypes.byref(in_blob),
        None,                      # ppszDataDescr
        ctypes.byref(entropy_blob),
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        code = ctypes.get_last_error() or ctypes.windll.kernel32.GetLastError()
        raise OSError(f"CryptUnprotectData 失败（错误码 {code}）")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _free_blob(out_blob)


# ---------------------------------------------------------------------------
# 凭据文件读写（上层 API）
# ---------------------------------------------------------------------------

def save_stored_password(path: Path, host: str, username: str, password: str) -> None:
    """加密保存密码到凭据文件。

    密码为空、平台不支持（非 Windows，DPAPI 不可用）或写盘失败时抛 CredentialError。
    """
    if not password:
        raise CredentialError("密码为空，无需保存")
    if not DPAPI_AVAILABLE:
        raise CredentialError("当前平台暂不支持「记住密码」")
    try:
        encrypted = _protect(password.encode("utf-8"))
    except (OSError, AttributeError, ValueError) as exc:
        raise CredentialError(f"密码加密失败：{exc}") from exc
    payload = {
        "version": CREDENTIALS_VERSION,
        "host": host,
        "username": username,
        "encrypted": base64.b64encode(encrypted).decode("ascii"),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        raise CredentialError(f"凭据文件写入失败：{path}\n{exc}") from exc
    logger.info("SSH 密码已加密保存（DPAPI）：%s", path)


def load_stored_password(path: Path, host: str, username: str) -> str:
    """读取并解密已保存密码；任何失败返回空串（不抛异常）。

    校验 version 与 host / username 匹配，防止把 A 路由器的凭据用于 B 路由器。
    非 Windows 平台直接返回空串（DPAPI 不可用，静默降级为需重新输入）。
    """
    if not DPAPI_AVAILABLE:
        return ""
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("凭据文件读取失败（忽略，需重新输入密码）：%s", exc)
        return ""
    if not isinstance(payload, dict):
        logger.warning("凭据文件结构异常（忽略，需重新输入密码）")
        return ""
    if payload.get("version") != CREDENTIALS_VERSION:
        logger.warning("凭据文件版本不符（忽略，需重新输入密码）：%s", payload.get("version"))
        return ""
    if payload.get("host") != host or payload.get("username") != username:
        logger.warning(
            "已保存凭据目标不匹配（host/username 变更，需重新输入密码）：%s@%s",
            payload.get("username"),
            payload.get("host"),
        )
        return ""
    encrypted_b64 = payload.get("encrypted")
    if not isinstance(encrypted_b64, str) or not encrypted_b64:
        return ""
    try:
        encrypted = base64.b64decode(encrypted_b64, validate=True)
        password = _unprotect(encrypted).decode("utf-8")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        # 典型场景：凭据文件复制到其他机器/账户 → DPAPI 解密失败
        logger.warning("已保存密码解密失败（忽略，需重新输入密码）：%s", exc)
        return ""
    return password


def stored_password_exists(path: Path) -> bool:
    """凭据文件是否存在（用于关闭「记住密码」时清理）。"""
    return path.exists()


def clear_stored_password(path: Path) -> None:
    """删除凭据文件（幂等；文件不存在时静默成功）。"""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise CredentialError(f"凭据文件删除失败：{path}\n{exc}") from exc
    logger.info("已删除凭据文件：%s", path)
