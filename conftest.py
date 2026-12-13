"""pytest 根配置：确保项目根目录在 sys.path 中。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _mock_gateway_detection(monkeypatch: pytest.MonkeyPatch):
    """默认关闭真实网关探测：首次运行测试结果确定性，不触发 route print 子进程。

    需要覆盖探测行为的用例在测试体内自行 monkeypatch
    app.config.detect_default_gateway（测试级覆盖晚于本 fixture 生效）；
    utils.gateway 自身的解析/调用测试不受影响（直接测 utils.gateway）。
    """
    monkeypatch.setattr("app.config.detect_default_gateway", lambda: None)
