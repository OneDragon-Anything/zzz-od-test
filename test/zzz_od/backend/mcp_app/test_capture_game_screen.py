"""capture_game_screen 工具的单元测试：截图交 _save_screenshot 落盘并返回保存路径。

搭景与 mock 面见 mcp_scene.py；落盘桩点说明见用例 docstring。
"""

from unittest.mock import MagicMock

from mcp_scene import _mcp_with_backend, _tool_fn

from zzz_od.backend.mcp import app as app_mod


def test_capture_game_screen_returns_path(monkeypatch, tmp_path) -> None:
    """capture_game_screen 应把 backend 截到的图交给 _save_screenshot,并返回保存路径字符串。

    落盘必须桩掉(测试零真实副作用):桩点是 ``mcp/app.py`` 模块里的名字——工具按导入进
    自己命名空间的 ``_save_screenshot`` 调用,桩 ``backend_context`` 模块对工具层无效。
    """
    import numpy as np

    saved_path = str(tmp_path / 'capture.png')
    saved_images: list = []

    def fake_save(image):  # noqa: ANN202 桩签名对齐 _save_screenshot
        saved_images.append(image)
        return saved_path

    monkeypatch.setattr(app_mod, '_save_screenshot', fake_save)
    # 工具存盘后还会 log.info 路径,框架 logger 会把日志写进项目目录的 .log/log.txt,一并桩掉
    monkeypatch.setattr(app_mod, 'log', MagicMock())
    mcp, backend = _mcp_with_backend()
    image = np.zeros((4, 4, 3), dtype=np.uint8)
    backend.capture.return_value = image
    path = _tool_fn(mcp, "capture_game_screen")()
    assert path == saved_path          # 返回的是桩给的路径 = 工具确实走到了桩上(桩错位置会返回真实落盘路径)
    assert len(saved_images) == 1 and saved_images[0] is image
