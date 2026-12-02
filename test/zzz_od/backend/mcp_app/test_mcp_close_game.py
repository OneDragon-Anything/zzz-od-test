"""close_game 工具（内联注册，同 check_game_window）的单元测试：注册与未就绪异常通道。

搭景与 mock 面见 mcp_scene.py。文件名带 mcp_ 中缀：上层目录已有同名 test_close_game.py，
pytest 默认导入模式下同名并存会报 import file mismatch。
"""

import asyncio

import pytest
from mcp_scene import _mcp_with_backend, _tool_fn

from zzz_od.backend.backend_context import BackendNotReadyError


def test_close_game_tool_registered() -> None:
    """create_mcp_server 应注册内联 close_game tool(同 check_game_window,非工厂)。"""
    mcp, _ = _mcp_with_backend()
    tools = asyncio.run(mcp.list_tools())
    assert any(t.name == "close_game" for t in tools)


def test_close_game_tool_error_on_not_ready() -> None:
    """close_game 在 backend 未就绪时异常原样透传(不转「错误： …」字符串)。"""
    mcp, backend = _mcp_with_backend()
    backend.close_game.side_effect = BackendNotReadyError("未就绪")
    with pytest.raises(BackendNotReadyError, match="未就绪"):
        _tool_fn(mcp, "close_game")()
