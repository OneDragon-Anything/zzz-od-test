"""MCP 工具层异常通道:backend 抛出的异常经工具层原样透传到调用方(不转 dict / 字符串兜底)。

口径(od-dev-write-backend skill §2.5):MCP 层不 catch,由 MCP 框架把异常转成 tool error
(``isError=True``)。本文件只放没有存量用例可原地改写的净增用例;存量 error 兜底用例已在
test_mcp_app.py 原地改写为 ``pytest.raises``——check_game_window / close_game 未就绪透传、
open_game / run_operation 受理拒绝、list_operations 扫描异常、describe_operation /
run_operation 入参错。

用例经 ``create_mcp_server`` 注册后的工具函数调用(与线上的工具本体是同一个函数对象)。
backend 默认 MagicMock(不碰真实游戏 / 配置);画面名未找到的文案要用真 backend 组装,才断言得到
「画面名未找到 + 既有画面名示例」的真实产出。
"""
import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from zzz_od.backend.backend_context import (
    AnalyzeScreenError,
    BackendNotReadyError,
    RunStartRefusedError,
    ScreenInfoError,
    ZzzBackendContext,
)
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.mcp.config_app import ConfigError
from zzz_od.backend.schemas import RunStatusResult

#: (工具名, 被调的 backend 方法, 调用入参, backend 抛的异常)。各工具用它线上会遇到的异常类型。
_PASSTHROUGH_TOOLS = [
    ('capture_game_screen', 'capture', {}, BackendNotReadyError),
    ('analyze_screen', 'analyze', {}, AnalyzeScreenError),
    ('upsert_screen_area', 'upsert_screen_area',
     {'screen_name': '菜单', 'area_name': '标题', 'pc_rect': [1, 1, 2, 2]}, ScreenInfoError),
    ('delete_screen_area', 'delete_screen_area', {'screen_name': '菜单', 'area_name': '标题'}, ScreenInfoError),
    ('create_screen', 'create_screen', {'screen_id': 'menu_2', 'screen_name': '菜单2'}, ScreenInfoError),
    ('list_screen_names', 'list_screen_names', {}, BackendNotReadyError),
    ('goto_screen', 'goto_screen', {'target_screen_name': '菜单'}, ScreenInfoError),
    ('get_screen_detail', 'get_screen_detail', {'screen_name': '菜单'}, ScreenInfoError),
    ('delete_screen', 'delete_screen', {'screen_name': '菜单'}, ScreenInfoError),
    ('click_game', 'click_game', {'x': 1, 'y': 2}, BackendNotReadyError),
    ('key_tap', 'key_tap', {'key': 'esc'}, BackendNotReadyError),
    ('drag', 'drag', {'x1': 1, 'y1': 2, 'x2': 3, 'y2': 4}, BackendNotReadyError),
    ('input_text', 'input_text', {'text': 'abc'}, BackendNotReadyError),
    ('list_applications', 'list_applications', {}, BackendNotReadyError),
    ('get_predefined_teams', 'list_predefined_teams', {}, BackendNotReadyError),
    ('get_run_status', 'query_status', {}, BackendNotReadyError),
    ('stop_run', 'stop', {}, BackendNotReadyError),
]

#: 既有画面名(故意乱序且超过 10 个:示例段要按字符排序后截取前 10 个)
_KNOWN_SCREENS = ['邮件', '主界面', '战斗', '菜单', '设置', '商店', '地图', '背包', '任务', '编队', '频道', '登录']

#: 带 app_id 的 config 工具及其除 app_id 外的入参(list_app_configs 不收 app_id,不在列)
_CONFIG_TOOLS = [
    ('add_config_item', {'list_field': 'plan_list', 'item_dict': {}}),
    ('delete_config_item', {'list_field': 'plan_list', 'item_id': 'x'}),
    ('update_config_item', {'list_field': 'plan_list', 'item_id': 'x', 'item_dict': {}}),
    ('get_config', {}),
    ('set_config', {'key': 'loop', 'value': True}),
    ('describe_config', {}),
]


def _tool(mcp: object, name: str) -> Callable:
    """取注册进 server 的工具函数本体(直接调用,绕开 MCP 协议层)。"""
    return mcp._tool_manager._tools[name].fn


@pytest.mark.parametrize(
    ('tool_name', 'backend_method', 'kwargs', 'exc_type'), _PASSTHROUGH_TOOLS,
    ids=[row[0] for row in _PASSTHROUGH_TOOLS],
)
def test_tool_passes_backend_exception_through(tool_name, backend_method, kwargs, exc_type) -> None:
    """backend 方法抛什么,工具层就抛同一个异常对象(不包装成 dict /「错误： …」字符串)。"""
    backend = MagicMock(name='ZzzBackendContext')
    raised = exc_type('backend 失败现场')
    getattr(backend, backend_method).side_effect = raised
    with pytest.raises(exc_type) as exc_info:
        _tool(create_mcp_server(backend), tool_name)(**kwargs)
    assert exc_info.value is raised


@pytest.mark.parametrize(
    ('tool_name', 'kwargs'), [
        ('upsert_screen_area', {'screen_name': '不存在的画面', 'area_name': '标题', 'pc_rect': [1, 1, 2, 2]}),
        ('delete_screen_area', {'screen_name': '不存在的画面', 'area_name': '标题'}),
        ('get_screen_detail', {'screen_name': '不存在的画面'}),
    ],
    ids=['upsert_screen_area', 'delete_screen_area', 'get_screen_detail'],
)
def test_screen_not_found_passes_through_with_examples(tool_name, kwargs) -> None:
    """画面名未找到 → backend raise ScreenInfoError(文案带「画面名未找到」+ 既有画面名示例),工具层透传且不写盘。

    ``delete_screen`` 的同一条文案由 backend 层锁(test_delete_screen.py),不重复入表。
    """
    ctx = MagicMock(name='ZContext')
    ctx.screen_loader.screen_info_list = [SimpleNamespace(screen_name=n) for n in _KNOWN_SCREENS]
    ctx.screen_loader.get_screen.side_effect = Exception('画面 不存在')  # 框架 get_screen 未找到抛的是裸 Exception

    with pytest.raises(ScreenInfoError) as exc_info:
        _tool(create_mcp_server(ZzzBackendContext(ctx)), tool_name)(**kwargs)

    msg = str(exc_info.value)
    assert '画面名未找到: 不存在的画面' in msg
    assert f'示例: {"、".join(sorted(_KNOWN_SCREENS)[:10])} …' in msg  # 按字符排序后的前 10 个
    assert 'list_screen_names' in msg  # 指路句指向已存在的工具
    assert '原始错误: 画面 不存在' in msg
    ctx.screen_loader.save_screen.assert_not_called()


@pytest.mark.parametrize(
    ('tool_name', 'kwargs'), _CONFIG_TOOLS, ids=[row[0] for row in _CONFIG_TOOLS],
)
def test_config_tool_rejects_unknown_app_id_via_config_error(tool_name, kwargs) -> None:
    """app_id 不在路由表 → raise ConfigError,不返回 ``{ok: False, error}`` 信封。"""
    tool = _tool(create_mcp_server(MagicMock(name='ZzzBackendContext')), tool_name)
    with pytest.raises(ConfigError, match='不支持的 app_id: no_such_app'):
        asyncio.run(tool(app_id='no_such_app', **kwargs))


@pytest.mark.parametrize(
    ('tool_name', 'backend_method', 'kwargs'), [
        ('run_one_dragon', 'run_one_dragon', {}),
        ('run_standalone_app', 'run_standalone_app', {'app_id': 'x'}),
    ],
    ids=['run_one_dragon', 'run_standalone_app'],
)
def test_run_tool_refusal_raises_run_start_refused_error(tool_name, backend_method, kwargs) -> None:
    """单跑道已有运行(backend 入口返 ok=False)→ raise RunStartRefusedError,文案带运行来源 + 下一步提示。

    run 家族另两个工具(open_game / run_operation)的同一拒绝分支已在 test_mcp_app.py 锁过。
    """
    backend = MagicMock(name='ZzzBackendContext')
    getattr(backend, backend_method).return_value = (False, None)
    backend.query_status.return_value = RunStatusResult(state='running', source='http', app='一条龙')
    # 拒绝文案由 ZzzBackendContext.run_refusal_error 装配(只读 query_status):绑真实现到 mock 上
    backend.run_refusal_error = ZzzBackendContext.run_refusal_error.__get__(backend)

    with pytest.raises(
        RunStartRefusedError,
        match=r'已有运行在进行中\(当前/最近运行来源: http;先 get_run_status 查状态,或 stop_run 停止\)',
    ):
        asyncio.run(_tool(create_mcp_server(backend), tool_name)(**kwargs))
