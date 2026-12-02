"""click_game 工具（内联注册，同 close_game）的单元测试：注册与 backend 直调透传。

搭景与 mock 面见 mcp_scene.py。文件名带 mcp_ 中缀：上层目录已有同名 test_click_game.py，
pytest 默认导入模式下同名并存会报 import file mismatch。
"""

import asyncio

from mcp_scene import _mcp_with_backend, _tool_fn


def test_click_game_tool_registered() -> None:
    mcp, _ = _mcp_with_backend()
    tools = asyncio.run(mcp.list_tools())
    assert any(t.name == "click_game" for t in tools)


def test_click_game_tool_delegates() -> None:
    """click_game tool 直调 backend.click_game(),默认 press_time=0.1/pc_alt=False,返回 bool 原样透传。"""
    mcp, backend = _mcp_with_backend()
    backend.click_game.return_value = True
    result = _tool_fn(mcp, 'click_game')(x=960, y=540)
    backend.click_game.assert_called_once_with(960, 540, 0.1, False)
    assert result is True
