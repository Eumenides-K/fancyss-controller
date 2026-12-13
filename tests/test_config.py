"""AppConfig / YAML 配置管理测试（PRD AC001、3.6 边缘情况）。"""

from pathlib import Path

import pytest

from app.config import (
    FALLBACK_ROUTER_HOST,
    AppConfig,
    ConfigError,
    RouterConfig,
    create_default_config,
    load_config,
    save_config,
    update_theme_in_file,
)


def test_load_missing_file_creates_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """首次运行探测失败（conftest 默认 mock 为 None）：使用兜底地址。"""
    path = tmp_path / "config.yaml"
    config = load_config(path)
    assert path.exists()
    assert config.created_default is True
    assert config.router.host == FALLBACK_ROUTER_HOST == "192.168.50.1"
    assert config.gateway_auto_detected is False
    assert config.router.port == 22
    assert config.router.username == "admin"
    assert config.ssh.executable == "ssh"
    assert config.application.theme == "auto"
    # 兜底来源写入注释，便于用户核对修改
    content = path.read_text(encoding="utf-8")
    assert "兜底地址" in content
    # 默认文件内容应可再次正常加载（非首次运行不再探测，host 保持不变）
    reloaded = load_config(path)
    assert reloaded.created_default is False
    assert reloaded.router.host == FALLBACK_ROUTER_HOST


def test_load_missing_file_uses_detected_gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """首次运行探测成功：探测到的默认网关写入 router.host 并落到 config.yaml。"""
    monkeypatch.setattr("app.config.detect_default_gateway", lambda: "192.168.10.1")
    path = tmp_path / "config.yaml"
    config = load_config(path)
    assert config.created_default is True
    assert config.router.host == "192.168.10.1"
    assert config.gateway_auto_detected is True
    content = path.read_text(encoding="utf-8")
    assert 'host: "192.168.10.1"' in content
    assert "自动探测" in content
    # 重新加载走已存在文件分支：host 保持探测值，元信息复位
    reloaded = load_config(path)
    assert reloaded.router.host == "192.168.10.1"
    assert reloaded.gateway_auto_detected is False


def test_load_missing_file_invalid_detection_result_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """探测返回异常值（空串等假值）时同样落到兜底地址。"""
    monkeypatch.setattr("app.config.detect_default_gateway", lambda: "")
    config = load_config(tmp_path / "config.yaml")
    assert config.router.host == FALLBACK_ROUTER_HOST
    assert config.gateway_auto_detected is False


def test_load_valid_yaml(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text(
        """
router:
  host: "10.0.0.1"
  port: 2222
  username: "root"

ssh:
  executable: "C:/tools/ssh.exe"
  auth_method: "password"
  connect_timeout: 3
  command_timeout: 60

application:
  refresh_interval: 15
  theme: "dark"
  autostart: true

logging:
  level: "DEBUG"
  max_size_mb: 5
  backup_count: 3
""",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.router.host == "10.0.0.1"
    assert config.router.port == 2222
    assert config.ssh.executable == "C:/tools/ssh.exe"
    assert config.ssh.auth_method == "password"
    assert config.ssh.connect_timeout == 3
    assert config.application.refresh_interval == 15
    assert config.application.theme == "dark"
    assert config.application.autostart is True
    assert config.logging.level == "DEBUG"


def test_load_invalid_yaml_reports_location(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("router:\n  host: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert "格式错误" in str(excinfo.value)
    assert "行" in str(excinfo.value)  # 错误位置


def test_invalid_port_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("router:\n  host: '10.0.0.1'\n  port: 70000\n  username: 'admin'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert "port" in str(excinfo.value)


def test_empty_host_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("router:\n  host: ''\n  port: 22\n  username: 'admin'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert "host" in str(excinfo.value)


def test_invalid_theme_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("application:\n  theme: 'purple'\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_invalid_auth_method_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("ssh:\n  auth_method: 'token'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert "auth_method" in str(excinfo.value)


def test_password_not_part_of_config_schema():
    """AC014 修订版：配置模型不含密码本体，仅含「记住密码」开关。"""
    config = AppConfig()
    assert not hasattr(config.ssh, "password")
    # 仅开关偏好，不存密码内容
    assert hasattr(config.ssh, "remember_password")
    assert config.ssh.remember_password is True  # 默认开启


def test_unknown_top_level_key_warns_but_loads(tmp_path: Path, caplog):
    path = tmp_path / "config.yaml"
    path.write_text("router:\n  host: '10.0.0.1'\nfuture_section:\n  x: 1\n", encoding="utf-8")
    config = load_config(path)
    assert config.router.host == "10.0.0.1"


def test_partial_yaml_uses_defaults(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("router:\n  host: '10.0.0.1'\n", encoding="utf-8")
    config = load_config(path)
    assert config.router.host == "10.0.0.1"
    assert config.router.port == 22  # 默认
    assert config.ssh.command_timeout == 30  # 默认


def test_save_and_reload_roundtrip(tmp_path: Path):
    path = tmp_path / "config.yaml"
    original = AppConfig(
        router=RouterConfig(host="192.168.9.9", port=2222, username="admin"),
    )
    save_config(path, original)
    reloaded = load_config(path)
    assert reloaded.router == original.router
    assert reloaded.ssh == original.ssh
    assert reloaded.application == original.application
    assert reloaded.logging == original.logging


def test_autostart_bool_variants(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("application:\n  autostart: 'yes'\n", encoding="utf-8")
    config = load_config(path)
    assert config.application.autostart is True
    path.write_text("application:\n  autostart: 0\n", encoding="utf-8")
    config = load_config(path)
    assert config.application.autostart is False


def test_create_default_config_idempotent_content(tmp_path: Path):
    path = tmp_path / "config.yaml"
    create_default_config(path)
    content = path.read_text(encoding="utf-8")
    assert 'host: "192.168.50.1"' in content  # 兜底默认值（PRD 3.5.1）
    assert "auth_method" in content                # 认证方式配置必须存在
    assert "remember_password" in content          # 「记住密码」开关必须存在（默认开启）
    assert "DPAPI" in content                      # 加密存储安全说明必须存在（AC014 修订版）
    assert "config.yaml 本身不保存任何密码" in content  # 明文密码不入配置文件


def test_remember_password_defaults_and_parsing(tmp_path: Path):
    """remember_password：缺省 True；支持布尔/字符串字面量解析。"""
    path = tmp_path / "config.yaml"
    path.write_text("ssh:\n  auth_method: 'password'\n", encoding="utf-8")
    config = load_config(path)
    assert config.ssh.remember_password is True  # 缺省开启

    path.write_text("ssh:\n  remember_password: true\n", encoding="utf-8")
    config = load_config(path)

    path.write_text("ssh:\n  remember_password: 'no'\n", encoding="utf-8")
    config = load_config(path)
    assert config.ssh.remember_password is False


def test_remember_password_invalid_type_rejected(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("ssh:\n  remember_password: 'maybe'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert "remember_password" in str(excinfo.value)


def test_save_writes_remember_password(tmp_path: Path):
    """保存 round-trip：remember_password 开关写回 config.yaml，且不含密码本体字段。"""
    import yaml

    path = tmp_path / "config.yaml"
    config = AppConfig()
    config.ssh.auth_method = "password"
    config.ssh.remember_password = True
    save_config(path, config)
    content = path.read_text(encoding="utf-8")
    assert "remember_password: true" in content
    data = yaml.safe_load(content)
    assert set(data["ssh"].keys()) == {
        "executable",
        "auth_method",
        "remember_password",
        "connect_timeout",
        "command_timeout",
    }  # ssh 段仅 5 个键，无密码本体（AC014 修订版）
    reloaded = load_config(path)
    assert reloaded.ssh.remember_password is True


# ---------------------------------------------------------------------------
# update_theme_in_file：主题单字段持久化（保注释行级替换）
# ---------------------------------------------------------------------------

class TestUpdateThemeInFile:
    _SAMPLE = (
        "# FancySS Controller 配置文件\n"
        "# 用户手写注释必须保留\n"
        "\n"
        "router:\n"
        "  # 路由器 SSH 目标\n"
        '  host: "192.168.5.2"\n'
        "\n"
        "application:\n"
        "  # 状态自动刷新间隔（秒）\n"
        "  refresh_interval: 30\n"
        '  theme: "auto"\n'
        "\n"
        "logging:\n"
        '  level: "INFO"\n'
    )

    def test_replaces_value_and_keeps_comments(self, tmp_path: Path):
        path = tmp_path / "config.yaml"
        path.write_text(self._SAMPLE, encoding="utf-8")
        assert update_theme_in_file(path, "dark") is True
        text = path.read_text(encoding="utf-8")
        assert 'theme: "dark"' in text
        assert "用户手写注释必须保留" in text  # 注释保留
        assert "路由器 SSH 目标" in text
        assert load_config(path).application.theme == "dark"  # 仍可正常加载

    def test_same_value_returns_true_without_rewrite(self, tmp_path: Path):
        path = tmp_path / "config.yaml"
        path.write_text(self._SAMPLE, encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        assert update_theme_in_file(path, "auto") is True
        assert path.read_text(encoding="utf-8") == before

    def test_missing_theme_line_falls_back(self, tmp_path: Path):
        path = tmp_path / "config.yaml"
        path.write_text("router:\n  host: '10.0.0.1'\n", encoding="utf-8")
        assert update_theme_in_file(path, "dark") is False

    def test_ambiguous_theme_lines_fall_back(self, tmp_path: Path):
        path = tmp_path / "config.yaml"
        path.write_text(
            "theme: light\napplication:\n  theme: auto\n", encoding="utf-8"
        )
        assert update_theme_in_file(path, "dark") is False

    def test_missing_file_returns_false(self, tmp_path: Path):
        assert update_theme_in_file(tmp_path / "nope.yaml", "dark") is False

    def test_invalid_theme_returns_false(self, tmp_path: Path):
        path = tmp_path / "config.yaml"
        path.write_text(self._SAMPLE, encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        assert update_theme_in_file(path, "purple") is False
        assert path.read_text(encoding="utf-8") == before
