"""YAML 配置管理（PRD 2.3.2 / 3.6 边缘情况）。

行为约定：
- 配置文件不存在：探测系统默认网关写入 router.host（探测失败用兜底
  地址 FALLBACK_ROUTER_HOST = 192.168.50.1），写出默认配置并返回
  （created_default=True，UI 提示修改；gateway_auto_detected 标记
  探测结果，仅供启动提示语使用，不写入 yaml）。
- YAML 语法错误：抛出 ConfigError，携带文件内的行列位置，不执行任何远程操作。
- 字段校验失败：抛出 ConfigError，说明具体字段与原因。
- 未识别的键：记录警告日志，不阻断加载（前向兼容）。
- 配置文件不保存密码本体：「记住密码」开启时，密码经 Windows DPAPI 加密
  存于独立凭据文件 credentials.dat（见 utils/credentials.py，仅当前
  Windows 账户可解密）；未开启时密码仅存会话内存。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import yaml

from utils.gateway import detect_default_gateway
from utils.logger import get_logger

logger = get_logger(__name__)

VALID_THEMES = ("light", "dark", "auto")
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
VALID_AUTH_METHODS = ("key", "password")


class ConfigError(Exception):
    """配置加载/校验失败，message 面向用户展示。"""


# 首次运行网关探测失败时的兜底地址（PRD 3.5.1：Router IP 默认 192.168.50.1）
FALLBACK_ROUTER_HOST = "192.168.50.1"


@dataclass
class RouterConfig:
    host: str = FALLBACK_ROUTER_HOST
    port: int = 22
    username: str = "admin"


@dataclass
class SshConfig:
    executable: str = "ssh"
    auth_method: str = "password"  # key = 密钥认证（系统 OpenSSH）；password = 密码认证（paramiko，默认）
    remember_password: bool = True  # 密码认证时是否经 DPAPI 加密记住密码（默认开启）
    connect_timeout: int = 5
    command_timeout: int = 30


@dataclass
class ApplicationConfig:
    refresh_interval: int = 30
    theme: str = "auto"
    autostart: bool = False


@dataclass
class LoggingConfig:
    level: str = "INFO"
    max_size_mb: int = 10
    backup_count: int = 5


@dataclass
class AppConfig:
    router: RouterConfig = field(default_factory=RouterConfig)
    ssh: SshConfig = field(default_factory=SshConfig)
    application: ApplicationConfig = field(default_factory=ApplicationConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    # 元信息（不写入 yaml）
    created_default: bool = False
    # 仅 created_default=True 时有意义：router.host 是否来自网关自动探测
    gateway_auto_detected: bool = False


def create_default_config(
    path: Path,
    host: str = FALLBACK_ROUTER_HOST,
    gateway_auto_detected: bool = False,
) -> None:
    """写出默认配置文件（含中文注释说明）。

    host 为首次运行写入的 router.host：调用方传入探测结果时，注释
    标注来源（自动探测 / 兕底地址），便于用户核对修改。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        default_config_yaml(host=host, gateway_auto_detected=gateway_auto_detected),
        encoding="utf-8",
    )
    logger.info("已创建默认配置文件：%s（router.host=%s）", path, host)


def load_config(path: Path) -> AppConfig:
    """加载配置；不存在则探测网关并创建默认；语法/校验错误抛出 ConfigError。"""
    if not path.exists():
        logger.warning("配置文件不存在，将创建默认配置：%s", path)
        host, detected = _resolve_initial_host()
        try:
            create_default_config(path, host=host, gateway_auto_detected=detected)
        except OSError as exc:
            raise ConfigError(f"无法创建默认配置文件：{path}\n{exc}") from exc
        config = AppConfig(created_default=True)
        config.router.host = host
        config.gateway_auto_detected = detected
        logger.info("使用默认配置（首次运行）")
        return config

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        location = _yaml_error_location(exc)
        raise ConfigError(f"config.yaml 格式错误{location}，未执行任何远程操作。\n{exc}") from exc
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件：{path}\n{exc}") from exc

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml 顶层结构必须是映射（键值对）。")

    return _build_config(raw)


def save_config(path: Path, config: AppConfig) -> None:
    """将配置写回 yaml（仅业务字段，不含 created_default 元信息）。"""
    data = {
        "router": asdict(config.router),
        "ssh": asdict(config.ssh),
        "application": asdict(config.application),
        "logging": asdict(config.logging),
    }
    try:
        path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False),
            encoding="utf-8",
        )
    except OSError as exc:
        raise ConfigError(f"配置保存失败：{path}\n{exc}") from exc
    logger.info("配置已保存：%s", path)


_THEME_LINE_RE = re.compile(r"^(?P<indent>[ \t]*)theme[ \t]*:.*$", re.MULTILINE)


def update_theme_in_file(path: Path, theme: str) -> bool:
    """仅替换 config.yaml 中 theme 行的值，保留用户注释与既有格式。

    主题切换等单字段偏好持久化使用本函数，避免全量 save_config 重写
    文件导致用户手写的中文注释丢失。任一环节不满足（文件缺失、theme
    行缺失或多处出现、写入失败）返回 False，调用方应回退为全量保存。
    """
    if theme not in VALID_THEMES or not path.exists():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    matches = _THEME_LINE_RE.findall(text)
    if len(matches) != 1:
        return False  # theme 行缺失或歧义：无法安全做行级替换
    new_text = _THEME_LINE_RE.sub(
        lambda m: f'{m.group("indent")}theme: "{theme}"', text, count=1
    )
    if new_text == text:
        return True  # 值未变化，无需写盘
    try:
        path.write_text(new_text, encoding="utf-8")
    except OSError:
        return False
    logger.info("配置主题已更新：%s（保留原注释与格式）", path)
    return True


# ---------------------------------------------------------------------------
# 内部实现
# ---------------------------------------------------------------------------

def _resolve_initial_host() -> tuple[str, bool]:
    """首次运行时的 router.host：优先系统默认网关探测，失败用兜底地址。

    返回 (host, 是否探测成功)。探测由 utils.gateway 完成（只读），
    任何异常在探测层内部吞掉并返回 None，不会阻断首次启动。
    """
    detected = detect_default_gateway()
    if detected:
        return detected, True
    logger.warning("默认网关探测失败，router.host 使用兜底地址：%s", FALLBACK_ROUTER_HOST)
    return FALLBACK_ROUTER_HOST, False


def _yaml_error_location(exc: yaml.YAMLError) -> str:
    problem = getattr(exc, "problem_mark", None)
    if problem is not None:
        return f"（第 {problem.line + 1} 行，第 {problem.column + 1} 列附近）"
    return ""


def _build_config(raw: dict[str, Any]) -> AppConfig:
    config = AppConfig()
    known_sections = {"router", "ssh", "application", "logging"}
    for key in raw:
        if key not in known_sections:
            logger.warning("配置中存在未识别的顶层键：%s（已忽略）", key)

    try:
        _fill_router(config.router, raw)
        _fill_ssh(config.ssh, raw)
        _fill_application(config.application, raw)
        _fill_logging(config.logging, raw)
    except KeyError as exc:
        raise ConfigError(f"配置结构错误：{exc}") from exc

    _validate(config)
    return config


def _section(raw: dict, name: str) -> dict:
    value = raw.get(name)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"配置段 [{name}] 必须是键值对结构。")
    return value


def _get_int(section: dict, key: str, default: int, min_value: int, max_value: int) -> int:
    raw = section.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"配置项 {key} 需为整数，当前值：{raw!r}") from exc
    if not (min_value <= value <= max_value):
        raise ConfigError(f"配置项 {key} 超出范围（{min_value}~{max_value}），当前值：{value}")
    return value


def _get_str(section: dict, key: str, default: str, allow_empty: bool = False) -> str:
    value = section.get(key, default)
    if value is None:
        value = ""
    value = str(value).strip()
    if not allow_empty and not value:
        raise ConfigError(f"配置项 {key} 不能为空。")
    return value


def _get_bool(section: dict, key: str, default: bool) -> bool:
    value = section.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() in ("true", "yes", "1", "on"):
            return True
        if value.lower() in ("false", "no", "0", "off"):
            return False
    if isinstance(value, int):
        return bool(value)
    raise ConfigError(f"配置项 {key} 需为布尔值，当前值：{value!r}")


def _fill_router(target: RouterConfig, raw: Any) -> None:
    section = _section(raw, "router")
    target.host = _get_str(section, "host", target.host)
    target.port = _get_int(section, "port", target.port, 1, 65535)
    target.username = _get_str(section, "username", target.username)


def _fill_ssh(target: SshConfig, raw: Any) -> None:
    section = _section(raw, "ssh")
    # 密码认证时 executable 无用，允许为空
    target.executable = _get_str(section, "executable", target.executable, allow_empty=True)
    auth = _get_str(section, "auth_method", target.auth_method)
    if auth not in VALID_AUTH_METHODS:
        raise ConfigError(f"ssh.auth_method 需为 {'/'.join(VALID_AUTH_METHODS)}，当前值：{auth!r}")
    target.auth_method = auth
    target.remember_password = _get_bool(section, "remember_password", target.remember_password)
    target.connect_timeout = _get_int(section, "connect_timeout", target.connect_timeout, 1, 60)
    target.command_timeout = _get_int(section, "command_timeout", target.command_timeout, 1, 300)


def _fill_application(target: ApplicationConfig, raw: Any) -> None:
    section = _section(raw, "application")
    target.refresh_interval = _get_int(section, "refresh_interval", target.refresh_interval, 0, 3600)
    theme = _get_str(section, "theme", target.theme)
    if theme not in VALID_THEMES:
        raise ConfigError(f"application.theme 需为 {'/'.join(VALID_THEMES)}，当前值：{theme!r}")
    target.theme = theme
    target.autostart = _get_bool(section, "autostart", target.autostart)


def _fill_logging(target: LoggingConfig, raw: Any) -> None:
    section = _section(raw, "logging")
    level = _get_str(section, "level", target.level).upper()
    if level not in VALID_LOG_LEVELS:
        raise ConfigError(f"logging.level 需为 {'/'.join(VALID_LOG_LEVELS)}，当前值：{level!r}")
    target.level = level
    target.max_size_mb = _get_int(section, "max_size_mb", target.max_size_mb, 1, 1024)
    target.backup_count = _get_int(section, "backup_count", target.backup_count, 0, 50)


def _validate(config: AppConfig) -> None:
    # 结构校验已分散到各 _get_* 中；此处仅做跨段约束（当前无）
    pass


DEFAULT_CONFIG_YAML_TEMPLATE = """\
# FancySS Controller 配置文件
# 使用方法：修改下方 host / port / username 后启动应用即可。
# 密钥认证依赖 Windows 现有 OpenSSH 免密配置；密码认证在设置页输入。
# 未开启「记住密码」时密码仅保存在会话内存；开启后密码经 Windows DPAPI
# 加密保存于同目录 credentials.dat（仅当前 Windows 账户可解密），
# config.yaml 本身不保存任何密码或私钥内容。

router:
  # 路由器 SSH 目标（华硕官改固件 · FancySS 3.x）
  # __HOST_NOTE__
  host: "__ROUTER_HOST__"
  port: 22
  username: "admin"

ssh:
  # 认证方式：key = 密钥认证（系统 OpenSSH 免密）；password = 密码认证（paramiko 通道，默认）
  auth_method: "password"
  # 记住密码（仅密码认证）：开启后密码经 Windows DPAPI 加密保存于 credentials.dat
  #（仅当前 Windows 账户可解密）；关闭或使用密钥认证时不保存、已保存的将被清除。默认开启。
  remember_password: true
  # OpenSSH 客户端：默认使用系统 PATH 中的 ssh.exe，也可填写绝对路径（仅密钥认证使用）
  executable: "ssh"
  # SSH 连接等待时间（秒）
  connect_timeout: 5
  # 远程命令默认超时（秒）；节点切换/配置应用等长操作会在代码内单独放宽
  command_timeout: 30

application:
  # 状态自动刷新间隔（秒），0 表示不自动刷新
  refresh_interval: 30
  # 界面主题：light（浅色）/ dark（深色）/ auto（跟随系统）
  theme: "auto"
  # 开机自启偏好：实际生效以注册表 Run 项为准（utils/autostart.py 维护）
  autostart: false

logging:
  level: "INFO"
  max_size_mb: 10
  backup_count: 5
"""


def default_config_yaml(host: str, gateway_auto_detected: bool) -> str:
    """渲染默认配置模板：填入 router.host 及其来源注释。"""
    if gateway_auto_detected:
        note = "首次运行自动探测的系统默认网关；如与实际不符请修改"
    else:
        note = "默认网关探测失败时的兜底地址；请按实际路由器修改"
    return DEFAULT_CONFIG_YAML_TEMPLATE.replace("__ROUTER_HOST__", host).replace(
        "__HOST_NOTE__", note
    )
