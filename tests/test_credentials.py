"""SSH 密码加密持久化测试（PRD AC014 修订版：「记住密码」Windows DPAPI）。

在 Windows 上调用真实 DPAPI（CurrentUser 范围），验证：
- 加密保存 / 读取 round-trip；
- 空密码拒绝保存；
- 文件缺失 / JSON 损坏 / 版本不符 / 目标不匹配 / 密文损坏 → 静默返回空串；
- 凭据文件不含明文密码；
- 清除幂等。
非 Windows 平台自动跳过（项目目标平台为 Windows 11 x64）。
"""

import base64
import json
import sys
from pathlib import Path

import pytest

from utils.credentials import (
    CREDENTIALS_VERSION,
    CredentialError,
    clear_stored_password,
    load_stored_password,
    save_stored_password,
    stored_password_exists,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI 仅 Windows 可用（目标平台 Windows 11 x64）"
)


class TestRoundTrip:
    def test_save_then_load(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "s3cret-密码")
        assert stored_password_exists(path) is True
        assert load_stored_password(path, "192.168.5.2", "admin") == "s3cret-密码"

    def test_unicode_password_round_trip(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        password = "P@ss中文 passphrase ✓"
        save_stored_password(path, "192.168.5.2", "admin", password)
        assert load_stored_password(path, "192.168.5.2", "admin") == password

    def test_file_not_contains_plaintext(self, tmp_path: Path):
        """凭据文件中不得出现明文密码（DPAPI 密文 + Base64 存储）。"""
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "plain-secret-123")
        raw = path.read_text(encoding="utf-8")
        assert "plain-secret-123" not in raw
        payload = json.loads(raw)
        assert payload["encrypted"]
        # 密文本身也不应包含明文
        decoded = base64.b64decode(payload["encrypted"])
        assert b"plain-secret-123" not in decoded

    def test_file_records_target(self, tmp_path: Path):
        """文件记录 host / username 与版本，供加载时校验。"""
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "10.0.0.8", "root", "pw")
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["version"] == CREDENTIALS_VERSION
        assert payload["host"] == "10.0.0.8"
        assert payload["username"] == "root"


class TestSaveValidation:
    def test_empty_password_rejected(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        with pytest.raises(CredentialError) as excinfo:
            save_stored_password(path, "192.168.5.2", "admin", "")
        assert "密码为空" in str(excinfo.value)
        assert not path.exists()


class TestLoadFailures:
    def test_missing_file_returns_empty(self, tmp_path: Path):
        assert load_stored_password(tmp_path / "none.dat", "192.168.5.2", "admin") == ""

    def test_corrupted_json_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        path.write_text("{ not valid json", encoding="utf-8")
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_wrong_version_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        payload = {"version": 99, "host": "192.168.5.2", "username": "admin", "encrypted": "x"}
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_host_mismatch_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "pw")
        assert load_stored_password(path, "10.0.0.9", "admin") == ""

    def test_username_mismatch_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "pw")
        assert load_stored_password(path, "192.168.5.2", "root") == ""

    def test_invalid_base64_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        payload = {
            "version": CREDENTIALS_VERSION,
            "host": "192.168.5.2",
            "username": "admin",
            "encrypted": "!!!not-base64!!!",
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_tampered_ciphertext_returns_empty(self, tmp_path: Path):
        """密文被替换为随机字节 → DPAPI 解密失败 → 静默空串。"""
        path = tmp_path / "credentials.dat"
        fake_cipher = base64.b64encode(b"garbage-not-dpapi-blob").decode("ascii")
        payload = {
            "version": CREDENTIALS_VERSION,
            "host": "192.168.5.2",
            "username": "admin",
            "encrypted": fake_cipher,
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_missing_encrypted_field_returns_empty(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        payload = {"version": CREDENTIALS_VERSION, "host": "192.168.5.2", "username": "admin"}
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_overwrite_old_password(self, tmp_path: Path):
        """再次保存覆盖旧密码。"""
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "old-pw")
        save_stored_password(path, "192.168.5.2", "admin", "new-pw")
        assert load_stored_password(path, "192.168.5.2", "admin") == "new-pw"


class TestClear:
    def test_clear_removes_file(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        save_stored_password(path, "192.168.5.2", "admin", "pw")
        clear_stored_password(path)
        assert stored_password_exists(path) is False
        assert load_stored_password(path, "192.168.5.2", "admin") == ""

    def test_clear_idempotent(self, tmp_path: Path):
        path = tmp_path / "credentials.dat"
        clear_stored_password(path)  # 文件本就不存在，应静默成功
        assert stored_password_exists(path) is False


class TestDpapiSecurityProperty:
    def test_ciphertext_differs_between_saves(self, tmp_path: Path):
        """DPAPI 每次加密带随机盐，同一密码两次密文不同（防重放比对）。"""
        path1 = tmp_path / "a.dat"
        path2 = tmp_path / "b.dat"
        save_stored_password(path1, "192.168.5.2", "admin", "same-password")
        save_stored_password(path2, "192.168.5.2", "admin", "same-password")
        cipher1 = json.loads(path1.read_text(encoding="utf-8"))["encrypted"]
        cipher2 = json.loads(path2.read_text(encoding="utf-8"))["encrypted"]
        assert cipher1 != cipher2
