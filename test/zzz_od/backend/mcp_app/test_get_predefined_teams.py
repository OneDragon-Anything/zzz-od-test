"""get_predefined_teams 工具的单元测试：read_only 注册与 make_get_predefined_teams 委托。

搭景与 mock 面见 mcp_scene.py。
"""

import asyncio
from unittest.mock import MagicMock

from mcp_scene import _mcp_with_backend


def test_get_predefined_teams_tool_registered() -> None:
    """create_mcp_server 应注册 get_predefined_teams(read_only)。"""
    mcp, _ = _mcp_with_backend()
    tools = asyncio.run(mcp.list_tools())
    assert any(t.name == "get_predefined_teams" for t in tools)
    assert mcp._tool_manager._tools["get_predefined_teams"].annotations.read_only_hint is True


def test_get_predefined_teams_tool_delegates() -> None:
    """get_predefined_teams tool 调 backend.list_predefined_teams() 并转成 Out(嵌套队项透传)。"""
    from zzz_od.backend.mcp.service_app import make_get_predefined_teams
    from zzz_od.backend.schemas import (
        PredefinedTeamItem,
        PredefinedTeamListResult,
        PredefinedTeamListResultOut,
    )

    backend = MagicMock()
    backend.list_predefined_teams.return_value = PredefinedTeamListResult(
        current_instance_idx=1,
        teams=[PredefinedTeamItem(idx=0, name='冰雅狼苍', auto_battle='全配队通用', agent_id_list=['a', 'b'])],
    )
    result = make_get_predefined_teams(backend)()
    backend.list_predefined_teams.assert_called_once()
    assert isinstance(result, PredefinedTeamListResultOut)
    assert result.current_instance_idx == 1
    assert result.teams[0].idx == 0
    assert result.teams[0].name == '冰雅狼苍'
    assert result.teams[0].agent_id_list == ['a', 'b']
