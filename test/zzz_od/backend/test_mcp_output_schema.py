"""MCP 工具 outputSchema 冒烟:调工具函数,把返回经 SDK 真实序列化后的线上载荷,用 jsonschema 对照工具对外声明的 outputSchema。

锁「工具实际返回 ↔ 对外声明的 outputSchema」不漂移(防 backend dataclass ↔ Out 模型漂移),锁面三条:

1. 覆盖断言:用例表的工具名集合 == ``output_schema`` 非空的工具全集(遍历 server 的工具注册表取,
   不写死个数)——mys 四件是 ``-> dict``、没有 outputSchema,天然不入锁;
2. union 两分支入锁:run 家族四个工具(``open_game`` / ``run_one_dragon`` / ``run_standalone_app`` /
   ``run_operation``)各调两次,``block=False`` 校验 ``RunStartOut`` 分支、``block=True`` 校验
   ``RunFinishOut`` 分支;``describe_operation`` 与 ``describe_operation_flow`` 各按完整 op_id / 短名
   调一次,分别校验单命中分支(``OperationDescOut`` / ``FlowOut``)与短名多命中分支
   (``AmbiguousMatchesOut`` / ``AmbiguousCandidatesOut``);每个 union 工具该有哪两个分支,由用例里的
   期望表逐工具核对;
3. 异步工具(run 家族 + config 七件)用 ``asyncio.run`` 调。

另锁 ``create_screen`` / ``goto_screen`` 的入参转发(工具层 → backend):用例表里传非默认值,冒烟循环后用
``assert_called_once_with`` 断言 backend 收到的实参。

线上载荷取 SDK 的真实转换(``Tool.fn_metadata.convert_result`` → ``structured_content``):mcp 2.0.0
实测,原子注解(``str`` / ``bool`` / ``list``)与 union 注解的 outputSchema 是 wrapped
``{"result": …}`` 形态,由 SDK 按 ``fn_metadata.wrap_output`` 自动包;BaseModel 注解直出不包。
不手搓包装,免得 SDK 换包装形态时测试与线上脱节。

backend 用 MagicMock(不碰真实游戏 / 配置);``capture_game_screen`` 的落盘与日志写文件经 monkeypatch 桩掉
(项目目录内零写入)。
"""
import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import jsonschema
import numpy as np
from pydantic import BaseModel

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.screen.screen_match import AreaMatchDetail, AreaType, ScreenMatch
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.backend import operation_flow, operation_registry
from zzz_od.backend.mcp import app as app_mod
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import (
    AmbiguousCandidatesOut,
    AmbiguousMatchesOut,
    AnalyzeScreenResult,
    ApplicationInfo,
    ApplicationListResult,
    AreaMutationResult,
    FlowAmbiguousResult,
    FlowDiagnostic,
    FlowEdge,
    FlowNode,
    FlowOut,
    FlowResult,
    GotoScreenResult,
    InputTextResult,
    OcrText,
    OperationDescOut,
    OperationInfo,
    OperationListResult,
    OperationParam,
    PredefinedTeamItem,
    PredefinedTeamListResult,
    RunFinishOut,
    RunStartOut,
    RunStatusResult,
    RunStopResult,
    ScreenAreaDetail,
    ScreenCreateResult,
    ScreenDeleteResult,
    ScreenDetailResult,
    WindowStatus,
)

_OP_ID = 'zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame'

#: 用例表:(工具名, 调用入参, 期望命中的 union 分支;非 union 工具为 None)
_CASES: list[tuple[str, dict[str, Any], type[BaseModel] | None]] = [
    ('check_game_window', {}, None),
    ('capture_game_screen', {}, None),
    ('analyze_screen', {'save_image': False}, None),
    ('upsert_screen_area', {'screen_name': '菜单', 'area_name': '标题', 'pc_rect': [1, 1, 2, 2]}, None),
    ('delete_screen_area', {'screen_name': '菜单', 'area_name': '标题'}, None),
    ('delete_screen', {'screen_name': '邮件'}, None),
    ('create_screen', {'screen_id': 'zzz_smoke_screen', 'screen_name': '冒烟测试画面',
                       'app_id': 'lost_void', 'pc_alt': True}, None),
    ('list_screen_names', {}, None),
    ('get_screen_detail', {'screen_name': '菜单'}, None),
    ('goto_screen', {'target_screen_name': '邮件', 'max_steps': 5}, None),
    ('close_game', {}, None),
    ('click_game', {'x': 1, 'y': 2}, None),
    ('key_tap', {'key': 'esc'}, None),
    ('drag', {'x1': 1, 'y1': 2, 'x2': 3, 'y2': 4}, None),
    ('input_text', {'text': 'abc', 'use_clipboard': True}, None),
    ('list_applications', {}, None),
    ('get_predefined_teams', {}, None),
    ('get_run_status', {}, None),
    ('stop_run', {}, None),
    ('list_operations', {}, None),
    # describe_operation:union 两分支各调一次(完整 op_id → 单命中;短名 → 多命中候选)
    ('describe_operation', {'op_id': _OP_ID}, OperationDescOut),
    ('describe_operation', {'op_id': 'OpenAndEnterGame'}, AmbiguousMatchesOut),
    ('add_config_item', {'app_id': 'charge_plan', 'list_field': 'plan_list', 'item_dict': {
        'category_name': '实战模拟室', 'mission_type_name': '基础材料',
        'mission_name': '调查专项', 'plan_times': 1,
    }}, None),
    ('delete_config_item', {'app_id': 'standalone_app', 'list_field': 'app_list', 'item_id': 'coffee'}, None),
    ('update_config_item', {'app_id': 'charge_plan', 'list_field': 'plan_list', 'item_id': 'plan-smoke', 'item_dict': {
        'category_name': '实战模拟室', 'mission_type_name': '基础材料',
        'mission_name': '调查专项', 'plan_times': 2,
    }}, None),
    ('get_config', {'app_id': 'standalone_app'}, None),
    ('set_config', {'app_id': 'charge_plan', 'key': 'loop', 'value': False}, None),
    ('describe_config', {'app_id': 'charge_plan'}, None),
    ('list_app_configs', {}, None),
    ('list_mcp_usage_guides', {}, None),
    ('get_mcp_usage_guide', {'name': 'zzz_check_status'}, None),
    # run 家族:union 两分支各调一次
    ('open_game', {'block': False}, RunStartOut),
    ('open_game', {'block': True}, RunFinishOut),
    ('run_one_dragon', {'block': False}, RunStartOut),
    ('run_one_dragon', {'block': True}, RunFinishOut),
    ('run_standalone_app', {'block': False}, RunStartOut),
    ('run_standalone_app', {'block': True}, RunFinishOut),
    ('run_operation', {'op_id': _OP_ID, 'args': {}, 'block': False}, RunStartOut),
    ('run_operation', {'op_id': _OP_ID, 'args': {}, 'block': True}, RunFinishOut),
    # describe_operation_flow:union 两分支各调一次(完整 op_id → FlowOut;短名多命中 → AmbiguousCandidatesOut)
    ('describe_operation_flow', {'op_id': _OP_ID, 'mermaid': True}, FlowOut),
    ('describe_operation_flow', {'op_id': 'OpenAndEnterGame'}, AmbiguousCandidatesOut),
]

#: union 工具的分支期望表:工具名 → 该有的两个分支(新增 union 工具时在这里加一行)
_UNION_BRANCHES: dict[str, set[type[BaseModel]]] = {
    'open_game': {RunStartOut, RunFinishOut},
    'run_one_dragon': {RunStartOut, RunFinishOut},
    'run_standalone_app': {RunStartOut, RunFinishOut},
    'run_operation': {RunStartOut, RunFinishOut},
    'describe_operation': {OperationDescOut, AmbiguousMatchesOut},
    'describe_operation_flow': {FlowOut, AmbiguousCandidatesOut},
}


def _mock_backend() -> MagicMock:
    """给各工具备好返回值:dataclass 的字段尽量填满,让每个 Out 字段都过一遍 outputSchema。"""
    b = MagicMock(name='ZzzBackendContext')
    b.check_window.return_value = WindowStatus(
        win_title='绝区零', is_win_valid=True, is_win_active=False, is_win_scale=True,
        x=0, y=0, width=1920, height=1080,
    )
    b.capture.return_value = np.zeros((2, 2, 3), dtype=np.uint8)  # 小图即可,不触发真实截图
    detail = AreaMatchDetail(
        area_name='标题', area_type=AreaType.TEXT, x=1, y=1, width=10, height=20, text='菜单', confidence=0.9,
    )
    b.analyze.return_value = AnalyzeScreenResult(
        ocr_texts=[OcrText(text='体力', x=1, y=2, width=3, height=4)],
        screens=[ScreenMatch(screen_name='菜单', is_precise=True, areas=[detail])],
        vision_hint='能力边界提示',
    )
    b.upsert_screen_area.return_value = AreaMutationResult(
        screen_name='菜单', area_name='标题', action='inserted', area_count=5)
    b.delete_screen_area.return_value = AreaMutationResult(
        screen_name='菜单', area_name='标题', action='deleted', area_count=4)
    b.delete_screen.return_value = ScreenDeleteResult(
        screen_id='email', screen_name='邮件', removed_area_count=4)
    b.create_screen.return_value = ScreenCreateResult(
        screen_id='zzz_smoke_screen', screen_name='冒烟测试画面')
    b.list_screen_names.return_value = ['主界面', '菜单', '邮件']
    b.get_screen_detail.return_value = ScreenDetailResult(
        screen_name='菜单', screen_id='menu', app_id='', pc_alt=False, area_count=1, areas=[ScreenAreaDetail(
            area_name='按钮-邮件', area_type='none', id_mark=False, pc_rect=[100, 200, 300, 400], text='',
            lcs_percent=0.5, template_id='', template_sub_dir='', template_match_threshold=0.7,
            color_range=[[0, 0, 0], [255, 255, 255]], goto_list=['邮件'], gamepad_key='menu',
        )],
        goto_neighbors=['邮件'])
    b.goto_screen.return_value = GotoScreenResult(
        arrived=False, current_screen='主界面', steps=['主界面 --菜单按钮--> 菜单'],
        reason='路由图中无 菜单 -> 邮件 的路径(画面档 goto_list 未建档)')
    b.close_game.return_value = '已发送关闭游戏信号,可用 check_game_window 验证'
    b.click_game.return_value = True
    b.key_tap.return_value = '已按下 esc'
    b.drag.return_value = '已拖拽 (1,2)→(3,4)'
    b.input_text.return_value = InputTextResult(method='clipboard', masked_text='***')
    b.list_applications.return_value = ApplicationListResult(
        current_instance_idx=1, active_standalone_app_id='x',
        applications=[ApplicationInfo(
            app_id='x', app_name='X', description='应用描述',
            enabled_in_one_dragon=True, in_standalone_list=True, is_active_standalone=True,
        )],
    )
    b.list_predefined_teams.return_value = PredefinedTeamListResult(
        current_instance_idx=1,
        teams=[PredefinedTeamItem(
            idx=0, name='队', auto_battle='全配队通用', agent_id_list=['anby'],
            agent_name_list=['安比'], weakness_list=['电属性'],
        )],
    )
    b.query_status.return_value = RunStatusResult(
        state='running', source='mcp', app='打开并进入游戏', started_at='2026-07-02T00:00:00',
        duration_seconds=1.5, current_node='进入游戏', retry_count=1,
    )
    b.stop.return_value = RunStopResult(stopped=True, source='mcp')
    # run 家族入口统一返回 (ok, 已完成的 future):block=True 直接拿到终态
    done: Future = Future()
    done.set_result(OperationResult(success=True, status='ok', data={'节点': '返回值'}))
    b.start_run.return_value = (True, done)
    b.run_one_dragon.return_value = (True, done)
    b.run_standalone_app.return_value = (True, done)
    b.run_slot._start.return_value = (True, done)

    # config 工具读 backend.ctx:charge_plan 走 run_context.get_config,standalone_app 直接读 ctx 配置
    ctx = b.ctx
    ctx.current_instance_idx = 1
    charge_cfg = MagicMock()
    # 先放一条既有计划(update_config_item 按它的 plan_id 定位);
    # add_plan / update_plan 对齐真实领域方法:追加进 plan_list / 原位替换
    charge_cfg.plan_list = [ChargePlanItem(
        category_name='实战模拟室', mission_type_name='基础材料',
        mission_name='调查专项', plan_id='plan-smoke',
    )]
    charge_cfg.update_plan.side_effect = lambda idx, plan: charge_cfg.plan_list.__setitem__(idx, plan)
    charge_cfg.add_plan.side_effect = charge_cfg.plan_list.append
    charge_cfg._RO_FIELDS = set()
    charge_cfg.loop = True  # describe_config 的 set_fields 逐字段读当前值,要给 JSON 原生值
    charge_cfg.restore_charge = '不使用'
    charge_cfg.double_reward = False
    charge_cfg.daily_reset_plan_times = True
    ctx.run_context.get_config.return_value = charge_cfg
    ctx.compendium_service.get_charge_plan_category_list = lambda: [ConfigItem('x', '实战模拟室')]
    ctx.compendium_service.get_charge_plan_mission_type_list = lambda c: [ConfigItem('x', '基础材料')]
    ctx.compendium_service.get_charge_plan_mission_list = lambda c, m: [ConfigItem('x', '调查专项')]
    ctx.standalone_app_config = SimpleNamespace(app_list=['coffee'], data={'active_app_id': 'coffee'})
    return b


def _branch_schema(schema: dict[str, Any], branch: type[BaseModel]) -> dict[str, Any]:
    """把工具 outputSchema 里 union 的 ``result`` 收窄到指定分支(保留 ``$defs`` 供嵌套 ``$ref`` 解析)。

    union 的分支之间没有互斥的必填字段(RunStartOut 两个字段都可缺),整包 ``anyOf`` 校验会被
    宽松分支放行、锁不住 RunFinishOut,所以逐分支收窄校验。
    """
    return {**schema, 'properties': {'result': schema['$defs'][branch.__name__]}}


def _is_union_schema(schema: dict[str, Any]) -> bool:
    """outputSchema 的 ``result`` 是否为多分支 union(``anyOf``)。"""
    return 'anyOf' in schema.get('properties', {}).get('result', {})


def test_output_schema_matches_runtime_returns(monkeypatch) -> None:
    """全部带 outputSchema 的工具:实际返回经 SDK 序列化后,必须符合各自对外声明的 outputSchema。"""
    # 落盘桩点在 mcp/app.py 模块命名空间(工具按导入进来的名字调用;桩 backend_context 模块对工具层无效)。
    # 工具存盘后还会 log.info 路径(框架 logger 会写项目目录的 .log/log.txt),logger 一并桩掉
    monkeypatch.setattr(app_mod, '_save_screenshot', lambda image: 'smoke/capture.png')
    monkeypatch.setattr(app_mod, 'log', MagicMock())
    # operation 扫描 / 描述走真实注册表会 import 整棵 operation 包,这里只要 Out 转换,桩成固定返回
    monkeypatch.setattr(operation_registry, 'scan_operations', lambda _ctx, refresh=False: OperationListResult(
        operations=[OperationInfo(
            op_id=_OP_ID, class_name='OpenAndEnterGame',
            module='zzz_od.operation.enter_game.open_and_enter_game',
            params=[OperationParam(
                name='area_name', annotation='str', required=True, default=None,
                json_serializable=True, coercible=False,
            )],
        )],
        failures=['zzz_od.operation.demo: 导入失败示例'],
    ))
    # describe 同理按入参形态分流桩:含点(完整 op_id)返回单条描述,不含点(短名)返回多命中候选
    describe_single = {
        'op_id': _OP_ID, 'class_name': 'OpenAndEnterGame',
        'module': 'zzz_od.operation.enter_game.open_and_enter_game',
        'description': '打开并进入游戏', 'debuggable': True,
        'params': [{
            'name': 'area_name', 'annotation': 'str', 'required': True, 'default': None,
            'json_serializable': True, 'coercible': False,
        }],
    }

    def _fake_describe_operation(_ctx, op_id: str) -> dict:
        """含点 = 完整 op_id → 单条描述;不含点 = 短名 → 多命中候选。"""
        if '.' in op_id:
            return describe_single
        return {
            'ambiguous': True, 'count': 2,
            'matches': [describe_single,
                        {**describe_single, 'op_id': 'pkg.b.OpenAndEnterGame', 'module': 'pkg.b'}],
        }

    monkeypatch.setattr(operation_registry, 'describe_operation', _fake_describe_operation)
    # 流转图提取同理(核心函数会 import 整棵 operation 包):按入参形态分流桩——含点(完整 op_id)
    # 返回填满每个字段的小结果,不含点(短名)返回多命中候选
    flow_result = FlowResult(
        op_id=_OP_ID, class_name='OpenAndEnterGame',
        module='zzz_od.operation.enter_game.open_and_enter_game',
        start_node='画面识别', node_count=2, edge_count=2,
        flow='# OpenAndEnterGame · 2节点 2边 · 起点=画面识别', mermaid='flowchart TD',
        nodes=[
            # 可空的 timeout_seconds 两个取值各出现一次
            FlowNode(cn='画面识别', method='check_screen', is_start_node=True,
                     timeout_seconds=30.0, node_max_retry_times=60, reachable=True),
            FlowNode(cn='下一步', method='next_step', is_start_node=False,
                     timeout_seconds=None, node_max_retry_times=3, reachable=False),
        ],
        edges=[
            # 边的五个字段都非默认地过一遍 schema:来源 / 去向 / 两个方向 / status 与断名边
            FlowEdge(from_node='画面识别', to_node='下一步', success=True,
                     status='继续', ignore_status=False),
            FlowEdge(from_node=None, to_node='下一步', success=False,
                     status=None, ignore_status=True),
        ],
        diagnostics=[FlowDiagnostic(level='warn', code='unreachable_node', message='节点「下一步」从起点不可达')],
        notes=['固定说明一', '固定说明二'],
    )

    def _fake_describe_operation_flow(op_id: str, mermaid: bool = False) -> FlowResult | FlowAmbiguousResult:
        """含点 = 完整 op_id → 小结果;不含点 = 短名 → 多命中候选。"""
        if '.' in op_id:
            return flow_result
        return FlowAmbiguousResult(ambiguous=True, count=2, candidates=['a.FakeOp', 'b.FakeOp'])

    monkeypatch.setattr(operation_flow, 'describe_operation_flow', _fake_describe_operation_flow)

    backend = _mock_backend()
    mcp = create_mcp_server(backend)
    tools = mcp._tool_manager._tools

    # 覆盖断言:用例表的工具名集合 == outputSchema 非空的工具全集(mys 四件 -> dict 无 schema,不在集内)
    assert {name for name, _, _ in _CASES} == {name for name, tool in tools.items() if tool.output_schema}
    # union 工具(顶层 result 是 anyOf)的集合与每个工具的两个分支都按期望表核对:少一个分支就锁不住那个分支
    union_tools = {name for name, tool in tools.items()
                   if tool.output_schema and _is_union_schema(tool.output_schema)}
    branch_cases: dict[str, set[type[BaseModel]]] = {}
    for name, _, branch in _CASES:
        if branch is not None:
            branch_cases.setdefault(name, set()).add(branch)
    assert union_tools == set(_UNION_BRANCHES)
    assert branch_cases == _UNION_BRANCHES

    drifted: list[str] = []
    for name, kwargs, branch in _CASES:
        tool = tools[name]
        try:
            out = asyncio.run(tool.fn(**kwargs)) if tool.is_async else tool.fn(**kwargs)
            if branch is not None:
                assert isinstance(out, branch), f'实际分支是 {type(out).__name__}'
            payload = tool.fn_metadata.convert_result(out).structured_content
            schema = tool.output_schema if branch is None else _branch_schema(tool.output_schema, branch)
            jsonschema.validate(instance=payload, schema=schema)
        except Exception as e:  # noqa: BLE001 逐工具收集全部漂移后一次性报出
            drifted.append(f'{name}({kwargs}): {type(e).__name__}: {e}')
    assert not drifted, '工具返回与 outputSchema 不一致:\n' + '\n'.join(drifted)

    # 入参转发(工具层 → backend):create_screen / goto_screen 在上面的循环里各被调一次,断言挂在这几次
    # 调用上。create_screen 按 4 个位置参数转发,app_id 与 pc_alt 对调后传了 app_id 的画面会静默变成
    # 全局画面,而画面归属建后不可改。
    backend.create_screen.assert_called_once_with('zzz_smoke_screen', '冒烟测试画面', 'lost_void', True)
    backend.goto_screen.assert_called_once_with('邮件', 5)
