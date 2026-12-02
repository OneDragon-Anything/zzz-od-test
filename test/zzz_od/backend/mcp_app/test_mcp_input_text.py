"""input_text 工具（内联注册，同 close_game）的单元测试：注册与 InputTextOut 转换。

搭景与 mock 面见 mcp_scene.py。文件名带 mcp_ 中缀：上层目录已有同名 test_input_text.py，
pytest 默认导入模式下同名并存会报 import file mismatch。
"""

import asyncio

from mcp_scene import _mcp_with_backend, _tool_fn

from zzz_od.backend.schemas import InputTextOut, InputTextResult


def test_input_text_tool_registered() -> None:
    mcp, _ = _mcp_with_backend()
    tools = asyncio.run(mcp.list_tools())
    assert any(t.name == "input_text" for t in tools)


def test_input_text_tool_delegates() -> None:
    """input_text tool 直调 backend.input_text(),结果转成 InputTextOut。"""
    mcp, backend = _mcp_with_backend()
    backend.input_text.return_value = InputTextResult(method='clipboard', masked_text='***')
    result = _tool_fn(mcp, 'input_text')(text='abc', use_clipboard=True)
    backend.input_text.assert_called_once_with('abc', True)
    assert result == InputTextOut(method='clipboard', masked_text='***')
