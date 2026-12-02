"""create_mcp_server 的单元测试：工具注册清单、instructions、副作用标注。

搭景与 mock 面见 mcp_scene.py。
"""

from mcp_scene import _mcp_with_backend


def test_registers_all_tools() -> None:
    """create_mcp_server 应注册全部 game 工具(open_game 替换 open_and_enter_game + 新增 click/input)。"""
    mcp, _ = _mcp_with_backend()
    names = set(mcp._tool_manager._tools.keys())
    assert {
        "check_game_window",
        "capture_game_screen",
        "analyze_screen",
        "open_game",
        "click_game",
        "input_text",
        "get_run_status",
        "stop_run",
    } <= names


def test_server_exposes_instructions() -> None:
    """create_mcp_server 后 mcp.instructions 非空,含跨工具全局口径(握手注入 system prompt)。"""
    mcp, _ = _mcp_with_backend()
    text = mcp.instructions
    assert isinstance(text, str) and len(text) > 0
    assert '1920*1080' in text    # 坐标系全局口径已注入


def test_tool_annotations_marked() -> None:
    """观察类 tool 标 read_only、破坏性 tool 标 destructive(P3 副作用机器可读标注)。"""
    mcp, _ = _mcp_with_backend()
    tools = mcp._tool_manager._tools
    # 观察类(只读)
    assert tools["check_game_window"].annotations.read_only_hint is True
    assert tools["analyze_screen"].annotations.read_only_hint is True
    assert tools["get_run_status"].annotations.read_only_hint is True
    assert tools["list_applications"].annotations.read_only_hint is True
    # 破坏性(不可逆)
    assert tools["close_game"].annotations.destructive_hint is True
    assert tools["delete_screen_area"].annotations.destructive_hint is True
    # 操作类(非破坏)不标 read_only
    click_ann = tools["click_game"].annotations
    assert click_ann is None or click_ann.read_only_hint is None


def test_registers_operation_tools() -> None:
    """create_mcp_server 应注册 list_operations/describe_operation/describe_operation_flow/run_operation。"""
    mcp, _ = _mcp_with_backend()
    names = set(mcp._tool_manager._tools.keys())
    assert {'list_operations', 'describe_operation', 'describe_operation_flow', 'run_operation'} <= names
