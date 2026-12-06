"""analyze_screen 工具的单元测试：AnalyzeScreenOut 转换、嵌套 screens 逐字段透传、save_image 透传。

搭景与 mock 面见 mcp_scene.py。
"""

from mcp_scene import _mcp_with_backend, _tool_fn

from zzz_od.backend.schemas import AnalyzeScreenOut, AnalyzeScreenResult


def test_analyze_tool_returns_result() -> None:
    """analyze_screen 应把 backend.analyze() 的结果转成 AnalyzeScreenOut(无 success/error 机制字段)。"""
    mcp, backend = _mcp_with_backend()
    backend.analyze.return_value = AnalyzeScreenResult(ocr_texts=[])
    result = _tool_fn(mcp, "analyze_screen")()
    assert isinstance(result, AnalyzeScreenOut)
    assert result.screens == []
    assert result.ocr_texts == []


def test_analyze_screen_tool_returns_screens_field() -> None:
    """analyze_screen tool 返回 AnalyzeScreenOut,嵌套 screens/areas 与 vision_hint 逐字段透传。

    MCP 经 pydantic 的 JSON 序列化与 outputSchema 的一致性由 test_mcp_output_schema.py 覆盖;
    HTTP 端到端 JSON 序列化(area_type → 'text')由 HTTP 测试覆盖。此处验证 tool.fn
    返回的 Out 模型结构正确。
    """
    from one_dragon.base.screen.screen_match import (
        AreaMatchDetail,
        AreaType,
        ScreenMatch,
    )

    mcp, backend = _mcp_with_backend()
    detail = AreaMatchDetail(
        area_name='标题', area_type=AreaType.TEXT,
        x=1, y=1, width=1, height=1, text='菜单',
    )
    match = ScreenMatch(screen_name='菜单', is_precise=True, areas=[detail])
    backend.analyze.return_value = AnalyzeScreenResult(
        ocr_texts=[], screens=[match], vision_hint='提示透传')
    result = _tool_fn(mcp, 'analyze_screen')()
    assert isinstance(result, AnalyzeScreenOut)
    assert result.screens[0].screen_name == '菜单'
    assert result.screens[0].areas[0].area_type == 'text'
    assert result.vision_hint == '提示透传'  # tool 把 backend 结果转 Out,字段透传


def test_analyze_screen_tool_passes_save_image() -> None:
    """analyze_screen tool 应把 save_image 透传给 backend.analyze,并回带 screenshot_path。"""
    mcp, backend = _mcp_with_backend()
    backend.analyze.return_value = AnalyzeScreenResult(ocr_texts=[], screenshot_path='/tmp/x.png')
    result = _tool_fn(mcp, 'analyze_screen')(save_image=True)
    backend.analyze.assert_called_once_with(None, True)
    assert result.screenshot_path == '/tmp/x.png'
