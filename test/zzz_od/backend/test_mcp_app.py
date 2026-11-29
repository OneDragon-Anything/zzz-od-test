"""MCP 适配器的单元测试。

测试使用 MagicMock 伪造 backend，避免依赖真实游戏窗口与 ZContext。

返回体口径（od-dev-write-backend skill §2.5）：工具返回 ``*Out`` 模型 / ``str`` / ``bool``，
失败走异常通道——backend 抛出的异常经工具层原样透传（由 MCP 框架转 tool error），
工具层不做兜底（不转成 ``{'error': …}`` dict 或「错误： …」字符串）。

包含两类用例（互补）：
- ``_mcp_with_backend`` + 直接调用 ``Tool.fn``：覆盖 check/capture/analyze
  + close_game 等内联工具的注册与行为（来自 understand-game 主仓归一）。
- ``_mock_backend`` + ``app_mod.make_*`` 工厂：覆盖 open_game/get_run_status
  /stop_run 的委托与 block/nonblock/受理拒绝分支（来自 backend/run-status-schema）。
"""

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from unittest.mock import MagicMock

import pytest

from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.backend.backend_context import (
    BackendNotReadyError,
    RunStartRefusedError,
    ZzzBackendContext,
)
from zzz_od.backend.mcp import app as app_mod
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import (
    AnalyzeScreenOut,
    AnalyzeScreenResult,
    InputTextOut,
    InputTextResult,
    RunFinishOut,
    RunStartOut,
    RunStatusOut,
    RunStatusResult,
    RunStopOut,
    RunStopResult,
    WindowStatus,
    WindowStatusOut,
)


def _mcp_with_backend() -> tuple[object, MagicMock]:
    """构造一个 MCP 服务器与对应的伪造 backend。

    Returns:
        ``(mcp, backend)`` 元组：mcp 为注册了全部 game 工具的 MCPServer 实例
        （check/capture/analyze + close_game/click_game/input_text
        + open_game/get_run_status/stop_run），
        backend 为 MagicMock，可在测试中配置其方法返回值或副作用。
    """
    backend = MagicMock()
    mcp = create_mcp_server(backend)
    return mcp, backend


def _tool_fn(mcp: object, name: str) -> Callable:
    """取注册进 server 的工具函数本体（直接调用，绕开 MCP 协议层）。"""
    return mcp._tool_manager._tools[name].fn  # type: ignore[attr-defined]


def _mock_backend(start_ok: bool = True, source: str = 'mcp') -> MagicMock:
    """构造一个 mock ZzzBackendContext:run 家族入口返回 (start_ok, Future)。"""
    b = MagicMock(name='ZzzBackendContext')
    b.start_run.return_value = (start_ok, Future())
    b.run_slot._start.return_value = (start_ok, Future())
    b.query_status.return_value = RunStatusResult(
        state='running',
        source=source,
        app='OpenAndEnterGame',
        started_at='2026-07-02T00:00:00',
        duration_seconds=1.0,
    )
    b.stop.return_value = RunStopResult(stopped=False)
    # 受理拒绝的文案由 ZzzBackendContext 的 helper 装配（只读 query_status）：
    # 把真实现绑到 mock 上，拒绝分支才断言得到 RunStartRefusedError 与真实文案
    b.run_refusal_error = ZzzBackendContext.run_refusal_error.__get__(b)
    return b


# ===== check/capture/analyze/close_game 工具注册与行为 =====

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


def test_check_game_window_tool_error_on_not_ready() -> None:
    """check_game_window 在 backend 未就绪时异常原样透传(不转 error dict)。"""
    mcp, backend = _mcp_with_backend()
    backend.check_window.side_effect = BackendNotReadyError("未就绪")
    with pytest.raises(BackendNotReadyError, match="未就绪"):
        _tool_fn(mcp, "check_game_window")()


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


# ===== open_game 工厂委托(enter 选 op)+ get_run_status/stop_run =====

def test_open_game_nonblock_returns_started() -> None:
    """open_game(block=False) 返回受理结果 RunStartOut(union 的受理分支)。"""
    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    res = asyncio.run(tool(enter=True, block=False))
    assert isinstance(res, RunStartOut)
    assert res.app == 'OpenAndEnterGame'
    assert res.started_at == '2026-07-02T00:00:00'
    backend.start_run.assert_called_once()


def test_open_game_concurrent_reject() -> None:
    """单跑道已有运行(ok=False)→ raise RunStartRefusedError(文案带来源 + 下一步提示),不返回拒绝 dict。"""
    backend = _mock_backend(start_ok=False)
    tool = app_mod.make_open_game(backend)
    with pytest.raises(RunStartRefusedError, match='已有运行在进行中.*来源: mcp;先 get_run_status 查状态,或 stop_run 停止'):
        asyncio.run(tool(enter=True, block=False))


def test_open_game_block_success_enter_true() -> None:
    """open_game(block=True) 阻塞到结束,返回运行终态 RunFinishOut(union 的终态分支)。"""
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='成功'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=True, block=True)) == RunFinishOut(
        success=True, status='成功打开并进入绝区零游戏')


def test_open_game_block_success_enter_false() -> None:
    """enter=False 成功 → status 为「打开游戏(未登录)」文案。"""
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='成功'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=False, block=True)) == RunFinishOut(
        success=True, status='成功打开游戏(未登录)')


def test_open_game_block_failed() -> None:
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=False, status='打开游戏失败'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=True, block=True)) == RunFinishOut(
        success=False, status='打开游戏失败: 打开游戏失败')


def test_open_game_enter_false_selects_open_game_op() -> None:
    """enter=False 时传给 start_run 的 op_factory 构造出的是 OpenGame(非 OpenAndEnterGame)。冒烟验证 Task 1 重构。"""
    from unittest.mock import MagicMock

    from zzz_od.operation.enter_game.open_game import OpenGame

    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    asyncio.run(tool(enter=False, block=False))
    op_factory = backend.start_run.call_args[0][1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, OpenGame)


def test_open_game_enter_true_selects_open_and_enter_game_op() -> None:
    """enter=True 时 op_factory 构造出的是 OpenAndEnterGame。"""
    from unittest.mock import MagicMock

    from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame

    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    asyncio.run(tool(enter=True, block=False))
    op_factory = backend.start_run.call_args[0][1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, OpenAndEnterGame)


def test_get_run_status_delegates() -> None:
    backend = _mock_backend()
    res = app_mod.make_get_run_status(backend)()
    assert isinstance(res, RunStatusOut)
    backend.query_status.assert_called_once()


def test_stop_run_delegates() -> None:
    """stop_run 返回 RunStopOut;stopped=False 是「无运行」的幂等正常结果(无 error 字段)。"""
    backend = _mock_backend()
    res = app_mod.make_stop_run(backend)()
    assert res == RunStopOut(stopped=False, source=None)
    backend.stop.assert_called_once()


# ===== click_game / input_text 工具(内联注册,同 close_game) =====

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


def test_analyze_screen_tool_passes_save_image() -> None:
    """analyze_screen tool 应把 save_image 透传给 backend.analyze,并回带 screenshot_path。"""
    mcp, backend = _mcp_with_backend()
    backend.analyze.return_value = AnalyzeScreenResult(ocr_texts=[], screenshot_path='/tmp/x.png')
    result = _tool_fn(mcp, 'analyze_screen')(save_image=True)
    backend.analyze.assert_called_once_with(None, True)
    assert result.screenshot_path == '/tmp/x.png'


# ===== list_operations / describe_operation / run_operation(自定义 operation 入口)=====

_OPEN_AND_ENTER = 'zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame'
_MAP_TRANSPORT = 'zzz_od.operation.map_transport.MapTransport'
_NOTORIOUS = 'zzz_od.operation.compendium.notorious_hunt.NotoriousHunt'
_CHARGE_PLAN_ITEM = 'zzz_od.application.charge_plan.charge_plan_config.ChargePlanItem'


def test_registers_operation_tools() -> None:
    """create_mcp_server 应注册 list_operations/describe_operation/describe_operation_flow/run_operation。"""
    mcp, _ = _mcp_with_backend()
    names = set(mcp._tool_manager._tools.keys())
    assert {'list_operations', 'describe_operation', 'describe_operation_flow', 'run_operation'} <= names


def test_list_operations_contains_open_and_enter_game() -> None:
    """list_operations 扫描结果应含 OpenAndEnterGame(operation 承载包)。"""
    from zzz_od.backend.mcp.service_app import make_list_operations

    backend = MagicMock()
    result = make_list_operations(backend)()
    op_ids = [o.op_id for o in result.operations]
    assert _OPEN_AND_ENTER in op_ids


def test_list_operations_error_passes_through(monkeypatch) -> None:
    """scan_operations 抛异常时 list_operations 原样透传(不转 {error} dict)。"""
    from zzz_od.backend import operation_registry
    from zzz_od.backend.mcp.service_app import make_list_operations

    def _boom(_ctx, refresh: bool = False):  # noqa: ANN202
        raise RuntimeError('扫描失败')

    monkeypatch.setattr(operation_registry, 'scan_operations', _boom)
    with pytest.raises(RuntimeError, match='扫描失败'):
        make_list_operations(MagicMock())()


def test_list_operations_query_filters_and_reports_total() -> None:
    """list_operations 带 query:只返回 op_id 命中子串的条目,total 是过滤前的全量数;不传 query 返回全量。"""
    from zzz_od.backend.mcp.service_app import make_list_operations

    backend = MagicMock()
    hit = make_list_operations(backend)(query='transport')
    assert hit.total > len(hit.operations) > 0
    # 大小写不敏感:小写关键字能命中靠类名后缀才匹配的条目(如 TransportByCompendium)
    assert all('transport' in o.op_id.lower() for o in hit.operations)
    # 不传 query = 全量:total 等于条数,且与带 query 时的 total(全量数)一致
    all_ops = make_list_operations(backend)()
    assert all_ops.total == len(all_ops.operations) == hit.total


def test_describe_operation_delegates() -> None:
    """describe_operation 纯反射参数 schema(op_id 走参数),返回 OperationDescOut。"""
    from zzz_od.backend.mcp.service_app import make_describe_operation
    from zzz_od.backend.schemas import OperationDescOut

    backend = MagicMock()
    info = make_describe_operation(backend)(_MAP_TRANSPORT)
    assert isinstance(info, OperationDescOut)
    assert info.op_id == _MAP_TRANSPORT
    assert info.class_name == 'MapTransport'
    assert [p.name for p in info.params] == ['area_name', 'tp_name']


def test_describe_operation_error_on_bad_op() -> None:
    """describe_operation 非 Operation → ValueError 原样透传(不转 {error} dict)。"""
    from zzz_od.backend.mcp.service_app import make_describe_operation

    backend = MagicMock()
    with pytest.raises(ValueError, match='不是 Operation 子类'):
        make_describe_operation(backend)(_CHARGE_PLAN_ITEM)


def test_describe_operation_ambiguous_returns_matches(monkeypatch) -> None:
    """describe_operation 短名多命中分支:转 AmbiguousMatchesOut(全部候选的完整描述),不当报错抛。"""
    from zzz_od.backend import operation_registry
    from zzz_od.backend.mcp.service_app import make_describe_operation
    from zzz_od.backend.schemas import AmbiguousMatchesOut, OperationDescOut

    single = {
        'op_id': 'pkg.a.FakeDupOp', 'class_name': 'FakeDupOp', 'module': 'pkg.a',
        'description': '同名假 op', 'debuggable': True, 'params': [],
    }
    monkeypatch.setattr(operation_registry, 'describe_operation', lambda _ctx, _op_id: {
        'ambiguous': True, 'count': 2,
        'matches': [single, {**single, 'op_id': 'pkg.b.FakeDupOp', 'module': 'pkg.b'}],
    })
    out = make_describe_operation(MagicMock())('FakeDupOp')
    assert isinstance(out, AmbiguousMatchesOut)
    assert out.ambiguous is True
    assert [m.op_id for m in out.matches] == ['pkg.a.FakeDupOp', 'pkg.b.FakeDupOp']
    assert all(isinstance(m, OperationDescOut) for m in out.matches)


def test_run_operation_runs_via_slot() -> None:
    """合法 op_id + 空 args → run_slot._start 被调(op_factory 路径),返回受理结果 RunStartOut。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, args={}, block=False))
    assert isinstance(res, RunStartOut)
    backend.run_slot._start.assert_called_once()
    call = backend.run_slot._start.call_args
    assert call.args[0] == 'mcp'                                   # source
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    assert callable(op_factory)
    assert call.kwargs.get('display_name') == _OPEN_AND_ENTER      # op_id 作定位标识


def test_run_operation_accepts_short_name() -> None:
    """run_operation 支持类名短名(唯一命中)→ 正常受理,display_name 回填完整 op_id(运行状态里定位得到具体 op)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(op_id='OpenAndEnterGame', args={}, block=False))
    assert isinstance(res, RunStartOut)
    assert backend.run_slot._start.call_args.kwargs.get('display_name') == _OPEN_AND_ENTER


def test_run_operation_rejects_non_operation() -> None:
    """op_id 解析出非 Operation(resolve_op_class raise ValueError)→ 透传,不调 _start。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='不是 Operation 子类'):
        asyncio.run(make_run_operation(backend)(op_id=_CHARGE_PLAN_ITEM, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_rejects_missing_required() -> None:
    """缺必填参数(validate_args 返错)→ ValueError(文案含缺的参数名),不调 _start。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='tp_name'):
        asyncio.run(make_run_operation(backend)(
            op_id=_MAP_TRANSPORT, args={'area_name': '六分街'}, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_rejects_complex_dataclass() -> None:
    """复杂数据类参数(NotoriousHunt.plan)→ ValueError(文案含参数名)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='plan'):
        asyncio.run(make_run_operation(backend)(op_id=_NOTORIOUS, args={}, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_concurrent_reject() -> None:
    """单跑道已有运行 → run_slot._start 返 (False, None) → raise RunStartRefusedError(文案带来源)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend(start_ok=False, source='http')
    with pytest.raises(RunStartRefusedError, match='已有运行在进行中.*来源: http;'):
        asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, block=False))


def test_run_operation_block_success() -> None:
    """block=True + 成功结果 → 返回运行终态 RunFinishOut(成功摘要;无数据时 data 为 None)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='ok'))
    backend.run_slot._start.return_value = (True, fut)
    res = asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, args={}, block=True))
    assert res == RunFinishOut(success=True, status='operation 运行成功', data=None)


def test_run_operation_bakes_args_into_factory() -> None:
    """op_factory 闭包 bake 了 args:展开后等价 cls(ctx, area_name=..., tp_name=...)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation
    from zzz_od.operation.map_transport import MapTransport

    backend = _mock_backend()
    asyncio.run(make_run_operation(backend)(
        op_id=_MAP_TRANSPORT, args={'area_name': '六分街', 'tp_name': '黑糖工作室'}, block=False))
    call = backend.run_slot._start.call_args
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, MapTransport)
    assert op.area_name == '六分街'
    assert op.tp_name == '黑糖工作室'


def test_run_operation_coerces_dataclass_param() -> None:
    """``@dataclass``+``from_dict`` 参数(plan)从 dict 反序列化:传 dict → 受理成功(RunStartOut),op_factory 构造后 plan 是实例。"""
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
    from zzz_od.backend.mcp.service_app import make_run_operation
    from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(
        op_id=_NOTORIOUS,
        args={'plan': {'category_name': '恶名狩猎', 'plan_times': 2}},
        block=False,
    ))
    # 传 dict → 不再被拒(coercible),受理成功
    assert isinstance(res, RunStartOut)
    # op_factory 构造出 NotoriousHunt,plan 被 coerce 成 ChargePlanItem 实例
    call = backend.run_slot._start.call_args
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, NotoriousHunt)
    assert isinstance(op.plan, ChargePlanItem)
    assert op.plan.category_name == '恶名狩猎'
    assert op.plan.plan_times == 2
