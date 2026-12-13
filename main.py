"""FancySS Controller 应用入口。

启动流程（PRD 2.6）：
0. 管理员权限检查（非管理员且未设置 FANCYSS_NO_ELEVATE 则 UAC 提权重启自身）；
1. 加载 config.yaml（不存在则创建默认；语法/校验错误时降级为默认配置，
   降级说明并入仪表盘首次使用引导卡）；
2. 初始化日志系统（控制台 + 滚动文件）；
3. 创建 QApplication 并应用主题（原型设计令牌 → QSS）；
4. 启动主窗口，自动开始连接检测 + FancySS 环境检测。

开发辅助：`--screenshot <dir>` 在启动序列完成后对两个页面截图（供 UI 核验），
截图完成即退出，不影响路由器状态（全程只读操作）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.config import AppConfig, ConfigError, load_config
from app.state import AppState, ConnectionState
from services.connection_service import ConnectionService
from ui.icons import app_icon
from ui.main_window import MainWindow
from ui.theme import apply_theme
from utils.elevation import ensure_admin_or_exit
from utils.logger import get_logger, setup_logging
from utils.paths import config_path

logger = get_logger(__name__)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FancySS Controller")
    parser.add_argument(
        "--screenshot",
        metavar="DIR",
        default=None,
        help="开发用：启动序列完成后截图两个页面到指定目录并退出",
    )
    return parser.parse_args(argv)


def load_config_safely() -> tuple[AppConfig, str | None]:
    """加载配置；失败时降级为默认配置并返回面向用户的错误说明。"""
    path = config_path()
    try:
        config = load_config(path)
    except ConfigError as exc:
        logger.error("配置加载失败，降级为默认配置：%s", exc)
        return AppConfig(), str(exc)
    error_message = None
    if config.created_default:
        if config.gateway_auto_detected:
            error_message = (
                f"首次运行：已创建默认配置文件 {path}，"
                f"router.host 已自动探测为默认网关 {config.router.host}，如不符请在设置页修改。"
            )
        else:
            error_message = (
                f"首次运行：已创建默认配置文件 {path}，默认网关探测失败，"
                f"router.host 使用兜底地址 {config.router.host}，请按需修改。"
            )
        logger.info("已生成默认配置文件：%s（router.host=%s，探测=%s）",
                    path, config.router.host, config.gateway_auto_detected)
    return config, error_message


def run_screenshot_mode(app: QApplication, win: MainWindow, out_dir: Path) -> None:
    """等待启动序列完成后依次截图两个页面（全程只读），随后退出。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    state = win.state
    start_time = app.property("screenshot_start") or 0

    def ready() -> bool:
        return state.connection_state in (
            ConnectionState.CONNECTED,
            ConnectionState.FAILED,
            ConnectionState.TIMEOUT,
        )

    def do_capture() -> None:
        # 截图需要稳定画面：关闭「进入页面自动同步」，避免刷新中的忙碌态入镜
        win._entry_sync_enabled = False

        # 等待 Toast 自动消失（4.2s），获得与原型可比的干净画面
        def capture() -> None:
            import time as _t

            for key, name in (("dashboard", "page_dashboard"), ("nodes", "page_nodes"), ("settings", "page_settings")):
                win.sidebar.select(key)
                app.processEvents()
                _t.sleep(0.4)
                png = out_dir / f"{name}.png"
                win.grab().save(str(png))
                print(f"screenshot:{name}={png}")
            app.quit()

        QTimer.singleShot(4600, capture)

    def poll() -> None:
        import time as _time

        if ready():
            do_capture()
        elif _time.time() - start_time < 40:
            QTimer.singleShot(500, poll)
        else:
            logger.warning("截图模式：启动序列超时，按当前状态截图")
            do_capture()

    QTimer.singleShot(500, poll)


def main(argv: list[str] | None = None) -> int:
    # 入口守卫：非管理员 → 以管理员身份重启自身（逃生阀 FANCYSS_NO_ELEVATE 跳过）
    ensure_admin_or_exit(sys.argv)

    args = parse_args(argv if argv is not None else sys.argv[1:])

    config, config_error = load_config_safely()
    setup_logging(
        level=config.logging.level,
        max_size_mb=config.logging.max_size_mb,
        backup_count=config.logging.backup_count,
    )
    logger.info("FancySS Controller 启动（Python %s）", sys.version.split()[0])

    app = QApplication(sys.argv[:1])
    app.setApplicationName("FancySS Controller")
    app.setOrganizationName("FancySS Controller")
    app.setWindowIcon(app_icon())
    if args.screenshot:
        import time as _time

        app.setProperty("screenshot_start", _time.time())
    # 应用主题：浅色 / 深色 / 跟随系统（配置 application.theme）
    apply_theme(app, config.application.theme)

    state = AppState(config)
    service = ConnectionService(config)
    win = MainWindow(state, service, first_run_note=config_error)
    win.show()
    logger.info("主窗口已显示，开始自动连接：%s", config.router.host)

    if args.screenshot:
        run_screenshot_mode(app, win, Path(args.screenshot))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
