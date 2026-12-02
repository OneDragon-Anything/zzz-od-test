"""goto_screen 的单元测试（ZzzBackendContext 直调）；另含三个新工具在 create_mcp_server 里的标注断言。

搭景与 mock 面见 screen_scene.py。导航场景是一条链：画面 A 经出口区域通向 B，B 经出口区域通向 C；
路由按场景里的边给（到 B 一跳、到 C 两跳），每轮的画面识别结果由用例逐轮指定。
"""

import re
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import numpy as np
import pytest
from screen_scene import make_screen

import zzz_od.backend.backend_context as bc
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea, ScreenAreaType
from one_dragon.base.screen.screen_loader import ScreenRoute, ScreenRouteNode
from zzz_od.backend.backend_context import (
    BackendNotReadyError,
    ScreenInfoError,
    ZzzBackendContext,
)
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import GotoScreenResult

_EXIT_AREA_NAME = '按钮-邮件'
"""画面 A 的出口区域：点它到 B。"""

_EXIT_RECT = Rect(100, 200, 300, 400)
"""A 的出口区域在画面上的位置，中心 (200, 300)。"""

_EXIT_AREA_NAME_B = '按钮-详情'
"""画面 B 的出口区域：点它到 C。"""

_EXIT_RECT_B = Rect(500, 600, 700, 800)
"""B 的出口区域在画面上的位置，中心 (600, 700)；与 A 的出口不重合，两次点击按坐标分先后。"""


def _id_mark_area() -> ScreenArea:
    """目标画面的可匹配 id_mark 区域（文本区域 + id_mark）：有它，画面识别才可能确认到达。"""
    return ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT,
                      pc_rect=Rect(800, 20, 1100, 80), text='邮件', id_mark=True)


def _route(*nodes: tuple[str, str, str]) -> ScreenRoute:
    """按 (起点画面, 出口区域名, 终点画面) 的节点序列构造一条路由。"""
    route = ScreenRoute(nodes[0][0], nodes[-1][2])
    for from_screen, from_area, to_screen in nodes:
        route.node_list.append(
            ScreenRouteNode(from_screen=from_screen, from_area=from_area, to_screen=to_screen))
    return route


_ROUTE_AB = _route(('A', _EXIT_AREA_NAME, 'B'))
"""画面 A 经出口区域到 B 的一跳路由。"""

_ROUTE_BC = _route(('B', _EXIT_AREA_NAME_B, 'C'))
"""画面 B 经出口区域到 C 的一跳路由。"""

_ROUTE_ABC = _route(('A', _EXIT_AREA_NAME, 'B'), ('B', _EXIT_AREA_NAME_B, 'C'))
"""画面 A 经 B 到 C 的两跳路由。"""


def _stub_sleep(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """桩掉 goto_screen 每步点击后的转场等待（不真等），返回桩供断言调用。"""
    sleep = MagicMock(name='time.sleep')
    monkeypatch.setattr(bc.time, 'sleep', sleep)
    return sleep


def _goto_scene(monkeypatch: pytest.MonkeyPatch, *, recognized: list[str | None],
                target: str = 'B', target_areas: list[ScreenArea] | None = None,
                start_pc_alt: bool = False,
                exit_gamepad_key: str | None = None) -> SimpleNamespace:
    """搭导航场景并打桩：画面 A 经出口区域通向 B，B 经出口区域通向 C，每轮画面识别按 recognized 依次返回。

    Args:
        recognized: 逐轮的画面识别结果（None = 当前画面无法识别）。
        target: 目标画面（B 或 C）；路由按场景里的边给，到 B 一跳、到 C 两跳（A→B→C）。
        target_areas: 目标画面的区域，默认带一个可匹配的 id_mark 区域。
        start_pc_alt: 画面 A 是否锁光标。
        exit_gamepad_key: 画面 A 出口区域的手柄动作名（None = 不带）。

    Returns:
        带 backend / ctx 的命名空间。
    """
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    ctx.controller.is_game_window_ready = True
    ctx.controller.click.return_value = True
    ctx.controller.get_screenshot.return_value = np.zeros((4, 4, 3), dtype=np.uint8)
    screens = {
        'A': make_screen('a', 'A', pc_alt=start_pc_alt),
        'B': make_screen('b', 'B', areas=[_id_mark_area()]),
        'C': make_screen('c', 'C', areas=[_id_mark_area()]),
    }
    if target_areas is not None:  # 指定区域的用例里，目标画面只有这些区域
        screens[target] = make_screen(target.lower(), target, areas=target_areas)
    ctx.screen_loader.screen_info_list = list(screens.values())
    ctx.screen_loader.get_screen.side_effect = screens.__getitem__
    # 出口区域单独构造，不放进画面的 area_list：ScreenInfo 加载时会把画面级 pc_alt 抄给每个 area，
    # 放进去再取出来 area.pc_alt 也是 True，实现写成只看 area.pc_alt 同样通过，
    # 「click 收到 pc_alt=True」这条断言就静默失效。
    exit_areas = {
        ('A', _EXIT_AREA_NAME): ScreenArea(area_name=_EXIT_AREA_NAME, pc_rect=_EXIT_RECT,
                                           gamepad_key=exit_gamepad_key),
        ('B', _EXIT_AREA_NAME_B): ScreenArea(area_name=_EXIT_AREA_NAME_B, pc_rect=_EXIT_RECT_B),
    }
    ctx.screen_loader.get_area.side_effect = lambda screen_name, area_name: exit_areas[(screen_name, area_name)]
    # goto_screen 每轮按「当前画面 → 目标画面」取路由，所以起点画面与目标画面的每种组合都要有路由
    routes = {('A', 'B'): _ROUTE_AB, ('A', 'C'): _ROUTE_ABC, ('B', 'C'): _ROUTE_BC}
    ctx.screen_loader.get_screen_route.side_effect = lambda from_screen, to_screen: routes[(from_screen, to_screen)]
    pending = list(recognized)

    def fake_get_match_screen_name(_ctx, _image) -> str | None:  # 桩签名对齐被桩的模块级函数
        return pending.pop(0)  # 序列用尽还在识别 → IndexError，当场暴露多跑了一轮

    monkeypatch.setattr(bc.screen_utils, 'get_match_screen_name', fake_get_match_screen_name)
    return SimpleNamespace(backend=ZzzBackendContext(ctx), ctx=ctx)


def _assert_interrupted(result: GotoScreenResult, *, current_screen: str | None,
                        steps: list[str]) -> None:
    """断言中断结果的现场：arrived=False，加上中断时确认所在的画面与已完成的步骤。"""
    assert result.arrived is False
    assert result.current_screen == current_screen
    assert result.steps == steps


# ===== goto_screen：到达路径 =====


def test_goto_screen_first_round_is_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """首轮识别即目标画面：直接返回到达，不点击、无步骤。"""
    scene = _goto_scene(monkeypatch, recognized=['B'])

    result = scene.backend.goto_screen('B')

    assert result == GotoScreenResult(
        arrived=True, current_screen='B', steps=[], reason=None)
    scene.ctx.controller.click.assert_not_called()


def test_goto_screen_two_hops_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    """两跳到达：识别 A → 点 A 的出口区域 → 下一轮识别 B → 点 B 的出口区域 → 第三轮识别 C。

    画面 A 锁光标而出口区域不单设 pc_alt，第一次点击应带 pc_alt=True。
    """
    scene = _goto_scene(monkeypatch, recognized=['A', 'B', 'C'], target='C', start_pc_alt=True)
    sleep = _stub_sleep(monkeypatch)

    result = scene.backend.goto_screen('C')

    assert result == GotoScreenResult(
        arrived=True, current_screen='C',
        steps=[f'A --{_EXIT_AREA_NAME}--> B', f'B --{_EXIT_AREA_NAME_B}--> C'], reason=None)
    # Point 没有定义 __eq__，点击坐标按 tuple 比对；出口区域不带 gamepad_key 时透传 None。
    # 两次点击依次落在 A、B 各自的出口区域：每轮只走路由的第一个节点。
    clicks = scene.ctx.controller.click.call_args_list
    assert [c.args[0].tuple() for c in clicks] == [(200, 300), (600, 700)]
    assert [c.kwargs for c in clicks] == [{'pc_alt': True, 'gamepad_key': None},
                                          {'pc_alt': False, 'gamepad_key': None}]
    # 每轮回写识别结果，点完出口区域再回写边的终点
    updates = [c.args[0] for c in scene.ctx.screen_loader.update_current_screen_name.call_args_list]
    assert updates == ['A', 'B', 'B', 'C', 'C']
    assert sleep.call_args_list == [call(bc._GOTO_SCREEN_TRANSITION_WAIT)] * 2


def test_goto_screen_passes_exit_area_gamepad_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """出口 area 带手柄动作名：原样透传给 click——后台模式下控制器按手柄动作点击，与 op 层 find_and_click_area 同口径。"""
    scene = _goto_scene(monkeypatch, recognized=['A', 'B'], exit_gamepad_key='menu')

    result = scene.backend.goto_screen('B')

    assert result == GotoScreenResult(arrived=True, current_screen='B',
                                      steps=[f'A --{_EXIT_AREA_NAME}--> B'], reason=None)
    click = scene.ctx.controller.click.call_args_list[0]
    assert click.kwargs['gamepad_key'] == 'menu'


# ===== goto_screen：中断（带现场的业务多态，不抛异常） =====


@pytest.mark.parametrize('route', [ScreenRoute('A', 'B'), None], ids=['路由不可达', '无路由'])
def test_goto_screen_no_route_interrupts(monkeypatch: pytest.MonkeyPatch, route) -> None:
    """无路径（路由不可达 / 路由表里没有这条边）：中断并指向 goto_list 未建档，不点击。"""
    scene = _goto_scene(monkeypatch, recognized=['A'])
    scene.ctx.screen_loader.get_screen_route.side_effect = None
    scene.ctx.screen_loader.get_screen_route.return_value = route

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen='A', steps=[])
    assert 'goto_list 未建档' in result.reason
    scene.ctx.controller.click.assert_not_called()
    scene.ctx.screen_loader.get_screen_route.assert_called_once_with('A', 'B')


def test_goto_screen_area_not_hit_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    """出口区域在当前画面上没找到可点击点：中断并指出是哪个 area 未命中，不点击。"""
    scene = _goto_scene(monkeypatch, recognized=['A'])
    monkeypatch.setattr(scene.backend, '_find_area_click_point',
                        lambda _image, _screen_info, _area: None)

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen='A', steps=[])
    assert f'area {_EXIT_AREA_NAME} 未命中' in result.reason
    scene.ctx.controller.click.assert_not_called()


def test_goto_screen_unrecognized_screen_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    """当前画面无法识别：中断，现场为空（不知道在哪、没走任何一步）；文案指路 get_screen_detail。"""
    scene = _goto_scene(monkeypatch, recognized=[None])

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen=None, steps=[])
    assert '当前画面无法识别' in result.reason
    assert 'get_screen_detail' in result.reason


def test_goto_screen_screenshot_failure_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    """截图失败：中断（不是异常），现场为空。"""
    scene = _goto_scene(monkeypatch, recognized=[])
    scene.ctx.controller.get_screenshot.return_value = None

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen=None, steps=[])
    assert '截图失败' in result.reason


def test_goto_screen_click_failure_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    """点击失败：中断，这一步不计入 steps，也不回写边的终点。"""
    scene = _goto_scene(monkeypatch, recognized=['A'])
    scene.ctx.controller.click.return_value = False

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen='A', steps=[])
    assert re.search(rf'点击 A/{_EXIT_AREA_NAME} 失败', result.reason)
    scene.ctx.screen_loader.update_current_screen_name.assert_called_once_with('A')


def test_goto_screen_max_steps_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    """每轮都识别成同一非目标画面且路由可达（模拟成环）：点满 max_steps 次后，再识别一次确认未到达才中断。

    识别序列比点击多一个：预算用完只代表不再点击，到达确认不受预算限制。
    """
    max_steps = 3
    scene = _goto_scene(monkeypatch, recognized=['A'] * (max_steps + 1))
    _stub_sleep(monkeypatch)

    result = scene.backend.goto_screen('B', max_steps=max_steps)

    _assert_interrupted(result, current_screen='A', steps=[f'A --{_EXIT_AREA_NAME}--> B'] * max_steps)
    assert f'点击 {max_steps} 次后未到达' in result.reason
    assert scene.ctx.controller.click.call_count == max_steps


def test_goto_screen_arrives_on_last_click_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """一跳可达且 max_steps=1：点完唯一一次预算后仍要识别，确认到达后返回成功而不是按预算用尽中断。"""
    scene = _goto_scene(monkeypatch, recognized=['A', 'B'])
    _stub_sleep(monkeypatch)

    result = scene.backend.goto_screen('B', max_steps=1)

    assert result == GotoScreenResult(
        arrived=True, current_screen='B', steps=[f'A --{_EXIT_AREA_NAME}--> B'], reason=None)
    assert scene.ctx.controller.click.call_count == 1


# ===== goto_screen：异常通道 =====


def test_goto_screen_unknown_target_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """目标画面不在画面名全集：raise ScreenInfoError 并指路 list_screen_names，不点击。"""
    scene = _goto_scene(monkeypatch, recognized=[])

    with pytest.raises(ScreenInfoError, match='list_screen_names'):
        scene.backend.goto_screen('不存在的画面')

    scene.ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('target_areas', [
    [],
    [ScreenArea(area_name='标题', pc_rect=Rect(800, 20, 1100, 80), id_mark=True)],
    [ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT,
                pc_rect=Rect(800, 20, 1100, 80), text='邮件')],
], ids=['没有区域', 'id_mark区域不可匹配', '可匹配区域未设id_mark'])
def test_goto_screen_target_without_matchable_id_mark_raises(
    monkeypatch: pytest.MonkeyPatch, target_areas: list[ScreenArea],
) -> None:
    """目标画面没有「id_mark 且可匹配」的区域：到达判定不可能成立，点击前就 raise。"""
    scene = _goto_scene(monkeypatch, recognized=[], target_areas=target_areas)

    with pytest.raises(ScreenInfoError, match=r'id_mark.*upsert_screen_area'):
        scene.backend.goto_screen('B')

    scene.ctx.controller.click.assert_not_called()


def test_goto_screen_raises_when_ctx_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """ctx 未就绪：raise BackendNotReadyError。"""
    scene = _goto_scene(monkeypatch, recognized=[])
    scene.ctx.ready_for_application = False

    with pytest.raises(BackendNotReadyError):
        scene.backend.goto_screen('B')


def test_goto_screen_raises_when_game_window_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """游戏窗口未就绪：raise BackendNotReadyError，不截图。

    目标故意传不存在的画面名：窗口就绪校验排在目标校验之前，此时报的仍是未就绪。
    """
    scene = _goto_scene(monkeypatch, recognized=[])
    scene.ctx.controller.is_game_window_ready = False

    with pytest.raises(BackendNotReadyError, match='游戏窗口未就绪'):
        scene.backend.goto_screen('不存在的画面')

    scene.ctx.controller.get_screenshot.assert_not_called()


# ===== MCP 工具标注 =====


def test_tool_annotations() -> None:
    """list_screen_names 是观察类工具，标 read_only；goto_screen / create_screen 是操作类工具，不标。"""
    tools = create_mcp_server(MagicMock(name='ZzzBackendContext'))._tool_manager._tools

    assert tools['list_screen_names'].annotations.read_only_hint is True
    assert tools['goto_screen'].annotations.read_only_hint is not True
    assert tools['create_screen'].annotations.read_only_hint is not True
