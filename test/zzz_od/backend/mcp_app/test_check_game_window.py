"""check_game_window 工具的单元测试：WindowStatusOut 透传与未就绪异常通道。

搭景与 mock 面见 mcp_scene.py。
"""

import pytest
from mcp_scene import _mcp_with_backend, _tool_fn

from zzz_od.backend.backend_context import BackendNotReadyError
from zzz_od.backend.schemas import WindowStatus, WindowStatusOut


def test_check_game_window_tool_error_on_not_ready() -> None:
    """check_game_window 在 backend 未就绪时异常原样透传(不转 error dict)。"""
    mcp, backend = _mcp_with_backend()
    backend.check_window.side_effect = BackendNotReadyError("未就绪")
    with pytest.raises(BackendNotReadyError, match="未就绪"):
        _tool_fn(mcp, "check_game_window")()


def test_check_game_window_returns_window_status() -> None:
    """check_game_window 在就绪时返回 WindowStatusOut(与 HTTP /game/window 同字段)。"""
    mcp, backend = _mcp_with_backend()
    backend.check_window.return_value = WindowStatus(
        win_title="ZenlessZoneZero",
        is_win_valid=True,
        is_win_active=False,
        is_win_scale=True,
        x=10,
        y=20,
        width=1920,
        height=1080,
    )
    out = _tool_fn(mcp, "check_game_window")()
    assert isinstance(out, WindowStatusOut)
    assert out.win_title == "ZenlessZoneZero"
    assert out.x == 10
    assert out.is_win_valid is True
