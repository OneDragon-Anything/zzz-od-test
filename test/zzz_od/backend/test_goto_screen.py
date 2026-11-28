"""goto_screen / list_screen_names / create_screen 三个 backend 方法的单元测试（ZzzBackendContext 直调）。

mock 面（不连游戏、不落盘、不出网）：ctx 用 MagicMock——screen_loader 是 MagicMock（save_screen
不写盘；create_screen 的画面目录 yml_file_dir 桩到 pytest 的 tmp_path，空加载器防线要读目录）、
controller 的截图返回预置 ndarray；time.sleep 与 screen_utils.get_match_screen_name 按模块命名空间
打桩（monkeypatch，用例结束自动还原）。画面 / area 用真实 ScreenInfo / ScreenArea，不用 MagicMock
冒充：pc_alt 这类布尔字段取到 MagicMock 恒为真值，断言 click 的 pc_alt 入参就不可靠。

返回口径（od-dev-write-backend skill §2.5）：前置校验失败 raise BackendNotReadyError，目标画面 /
入参校验失败 raise ScreenInfoError，成功返回 dataclass；导航中断（arrived=False）是带现场的业务
多态，不抛异常。
"""

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

import zzz_od.backend.backend_context as bc
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.base.screen.screen_area import ScreenArea, ScreenAreaType
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenRoute, ScreenRouteNode
from zzz_od.backend.backend_context import (
    BackendNotReadyError,
    ScreenInfoError,
    ZzzBackendContext,
)
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import GotoScreenResult, ScreenCreateResult

_EXIT_AREA_NAME = '按钮-邮件'
"""导航场景的出口区域：画面 A 上点它跳到 B。"""

_EXIT_RECT = Rect(100, 200, 300, 400)
"""出口区域在画面上的位置，中心 (200, 300)。"""


def _screen(screen_id: str, screen_name: str, *, pc_alt: bool = False,
            areas: list[ScreenArea] | None = None) -> ScreenInfo:
    """构造一个真实画面档；areas 直接挂上去，不经 ScreenInfo 加载时的 pc_alt 抄送。"""
    info = ScreenInfo({'screen_id': screen_id, 'screen_name': screen_name, 'pc_alt': pc_alt})
    info.area_list.extend(areas or [])
    return info


def _id_mark_area() -> ScreenArea:
    """目标画面的可匹配 id_mark 区域（文本区域 + id_mark）：有它，画面识别才可能确认到达。"""
    return ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT,
                      pc_rect=Rect(800, 20, 1100, 80), text='邮件', id_mark=True)


_REACHABLE = ScreenRoute('A', 'B')
_REACHABLE.node_list.append(
    ScreenRouteNode(from_screen='A', from_area=_EXIT_AREA_NAME, to_screen='B'))
"""画面 A 经出口区域到 B 的一跳路由。"""


def _stub_sleep(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """桩掉 goto_screen 每步点击后的转场等待（不真等），返回桩供断言调用。"""
    sleep = MagicMock(name='time.sleep')
    monkeypatch.setattr(bc.time, 'sleep', sleep)
    return sleep


def _goto_scene(monkeypatch: pytest.MonkeyPatch, *, recognized: list[str | None],
                target_areas: list[ScreenArea] | None = None, start_pc_alt: bool = False,
                route: ScreenRoute | None = _REACHABLE) -> SimpleNamespace:
    """搭导航场景并打桩：画面 A 经出口区域通向目标 B，每轮画面识别按 recognized 依次返回。

    Args:
        recognized: 逐轮的画面识别结果（None = 当前画面无法识别）。
        target_areas: 目标画面 B 的区域，默认带一个可匹配的 id_mark 区域。
        start_pc_alt: 画面 A 是否锁光标。
        route: get_screen_route 的返回值。

    Returns:
        带 backend / ctx / exit_area 的命名空间。
    """
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    ctx.controller.is_game_window_ready = True
    ctx.controller.click.return_value = True
    ctx.controller.get_screenshot.return_value = np.zeros((4, 4, 3), dtype=np.uint8)
    start = _screen('a', 'A', pc_alt=start_pc_alt)
    target_areas = [_id_mark_area()] if target_areas is None else target_areas
    target = _screen('b', 'B', areas=target_areas)
    ctx.screen_loader.screen_info_list = [start, target]
    ctx.screen_loader.get_screen.side_effect = {'A': start, 'B': target}.__getitem__
    # 出口区域单独构造，不放进画面 A 的 area_list：ScreenInfo 加载时会把画面级 pc_alt 抄给每个
    # area，放进去再取出来 area.pc_alt 也是 True，实现写成只看 area.pc_alt 同样通过，
    # 「click 收到 pc_alt=True」这条断言就静默失效。
    exit_area = ScreenArea(area_name=_EXIT_AREA_NAME, pc_rect=_EXIT_RECT)
    exit_areas = {('A', _EXIT_AREA_NAME): exit_area}
    ctx.screen_loader.get_area.side_effect = lambda screen_name, area_name: exit_areas[(screen_name, area_name)]
    ctx.screen_loader.get_screen_route.return_value = route
    pending = list(recognized)

    def fake_get_match_screen_name(_ctx, _image) -> str | None:  # 桩签名对齐被桩的模块级函数
        return pending.pop(0)  # 序列用尽还在识别 → IndexError，当场暴露多跑了一轮

    monkeypatch.setattr(bc.screen_utils, 'get_match_screen_name', fake_get_match_screen_name)
    return SimpleNamespace(backend=ZzzBackendContext(ctx), ctx=ctx, exit_area=exit_area)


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


def test_goto_screen_one_hop_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    """一跳到达：识别 A → 沿边点出口区域 → 下一轮识别到 B。

    画面 A 锁光标而出口区域不单设 pc_alt，点击应带 pc_alt=True。
    """
    scene = _goto_scene(monkeypatch, recognized=['A', 'B'], start_pc_alt=True)
    sleep = _stub_sleep(monkeypatch)

    result = scene.backend.goto_screen('B')

    assert result == GotoScreenResult(
        arrived=True, current_screen='B', steps=[f'A --{_EXIT_AREA_NAME}--> B'], reason=None)
    # Point 没有定义 __eq__，点击坐标按 tuple 比对；关键字参数只有 pc_alt（不传 gamepad_key）
    click = scene.ctx.controller.click
    assert click.call_count == 1
    assert click.call_args.args[0].tuple() == (200, 300)
    assert click.call_args.kwargs == {'pc_alt': True}
    # 每轮回写识别结果，点完出口区域再回写边的终点
    updates = [c.args[0] for c in scene.ctx.screen_loader.update_current_screen_name.call_args_list]
    assert updates == ['A', 'B', 'B']
    sleep.assert_called_once_with(bc._GOTO_SCREEN_TRANSITION_WAIT)


# ===== goto_screen：中断（带现场的业务多态，不抛异常） =====


@pytest.mark.parametrize('route', [ScreenRoute('A', 'B'), None], ids=['路由不可达', '无路由'])
def test_goto_screen_no_route_interrupts(monkeypatch: pytest.MonkeyPatch, route) -> None:
    """无路径（路由不可达 / 路由表里没有这条边）：中断并指向 goto_list 未建档，不点击。"""
    scene = _goto_scene(monkeypatch, recognized=['A'], route=route)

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
    """当前画面无法识别：中断，现场为空（不知道在哪、没走任何一步）。"""
    scene = _goto_scene(monkeypatch, recognized=[None])

    result = scene.backend.goto_screen('B')

    _assert_interrupted(result, current_screen=None, steps=[])
    assert '当前画面无法识别' in result.reason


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
    """每轮都识别成同一非目标画面且路由可达（模拟成环）：点满 max_steps 次后以 max_steps 中断。"""
    max_steps = 3
    scene = _goto_scene(monkeypatch, recognized=['A'] * max_steps)
    _stub_sleep(monkeypatch)

    result = scene.backend.goto_screen('B', max_steps=max_steps)

    _assert_interrupted(result, current_screen='A', steps=[f'A --{_EXIT_AREA_NAME}--> B'] * max_steps)
    assert f'超过 max_steps={max_steps} 步' in result.reason
    assert scene.ctx.controller.click.call_count == max_steps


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


# ===== _find_area_click_point（goto_screen 的出口区域定位） =====

_TEXT_AREA = ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT,
                        pc_rect=Rect(100, 100, 500, 200), text='邮件')
_TEMPLATE_AREA = ScreenArea(area_name='图标', area_type=ScreenAreaType.TEMPLATE,
                            pc_rect=Rect(100, 200, 300, 400), template_sub_dir='zzz_od',
                            template_id='icon', template_match_threshold=0.8)
_PLAIN_AREA = ScreenArea(area_name='按钮-邮件', pc_rect=Rect(100, 200, 300, 400))


def _ocr(x: int, y: int, w: int, h: int, data: str) -> OcrMatchResult:
    return OcrMatchResult(c=0.9, x=x, y=y, w=w, h=h, data=data)


_OCR_MISS = _ocr(110, 110, 40, 20, '设置')
"""与目标文本「邮件」没有公共字符，不命中。"""

_OCR_HIT = _ocr(200, 120, 60, 30, '前往邮件')
"""命中的 OCR 结果，中心 (230, 135)。"""

_OCR_HIT_LATER = _ocr(400, 120, 60, 30, '邮件')
"""第二条命中的 OCR 结果，中心 (430, 135)；只该取第一条。"""


def _template_match(max_result: MatchResult | None) -> MatchResultList:
    """模板匹配结果；max 为 None 表示未命中。"""
    result_list = MatchResultList()
    result_list.max = max_result
    return result_list


@pytest.mark.parametrize(
    ('area', 'ocr_results', 'template_match', 'expected'),
    [
        (_TEXT_AREA, [_OCR_MISS, _OCR_HIT, _OCR_HIT_LATER], None, (230, 135)),
        (_TEXT_AREA, [_OCR_MISS], None, None),
        # 命中中心在裁剪图内是 (15, 12)，加区域左上角 (100, 200) 换算回画面坐标
        (_TEMPLATE_AREA, [], _template_match(MatchResult(0.9, 5, 7, 20, 10)), (115, 212)),
        (_TEMPLATE_AREA, [], _template_match(None), None),
        (_PLAIN_AREA, [], None, (200, 300)),
    ],
    ids=['文本-命中', '文本-未命中', '模板-命中', '模板-未命中', '纯坐标'],
)
def test_find_area_click_point(
    area: ScreenArea, ocr_results: list[OcrMatchResult],
    template_match: MatchResultList | None, expected: tuple[int, int] | None,
) -> None:
    """按区域类型定位可点击点：文本取首个命中的 OCR 结果中心，模板取命中中心加区域偏移，纯坐标取区域中心。"""
    ctx = MagicMock(name='ZContext')
    ctx.ocr_service.get_ocr_result_list.return_value = ocr_results
    ctx.tm.crop_and_match_template.return_value = template_match
    frame = np.zeros((4, 4, 3), dtype=np.uint8)

    point = ZzzBackendContext(ctx)._find_area_click_point(frame, _screen('a', 'A'), area)

    assert (point.tuple() if point is not None else None) == expected
    if area.is_text_area:
        assert ctx.ocr_service.get_ocr_result_list.call_count == 1
        assert ctx.ocr_service.get_ocr_result_list.call_args.kwargs['rect'] == area.rect
    elif area.is_template_area:
        call = ctx.tm.crop_and_match_template.call_args
        assert call.args[0] is frame
        assert call.args[1:] == (area.rect, 'zzz_od', 'icon')
        assert call.kwargs == {'threshold': 0.8}
    else:
        ctx.ocr_service.get_ocr_result_list.assert_not_called()
        ctx.tm.crop_and_match_template.assert_not_called()


# ===== list_screen_names =====


def test_list_screen_names_sorted() -> None:
    """返回全部画面名，按字符排序。"""
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    names = ['邮件', '主界面', '菜单', '战斗画面']
    ctx.screen_loader.screen_info_list = [_screen(f's{i}', name) for i, name in enumerate(names)]

    assert ZzzBackendContext(ctx).list_screen_names() == sorted(names)


def test_list_screen_names_and_create_screen_raise_when_ctx_not_ready(tmp_path: Path) -> None:
    """ctx 未就绪：list_screen_names 不静默返回空列表，create_screen 不写盘，都 raise。"""
    backend = _create_backend(tmp_path, loaded=[], split_files=[], ready=False)

    with pytest.raises(BackendNotReadyError):
        backend.list_screen_names()
    with pytest.raises(BackendNotReadyError):
        backend.create_screen('new_screen', '新画面')
    backend.ctx.screen_loader.save_screen.assert_not_called()


# ===== create_screen =====


def _create_backend(tmp_path: Path, loaded: list[tuple[str, str]], split_files: list[str],
                    *, ready: bool = True) -> ZzzBackendContext:
    """搭 create_screen 的加载器现场：画面目录桩到 tmp_path，加载器里按 loaded 给画面。

    Args:
        loaded: 加载器里的画面，元素是 (screen_id, screen_name)。
        split_files: 在画面目录下建的分档 yml 文件名；建空文件即可，防线只读文件名。
        ready: ctx.ready_for_application 的取值。
    """
    for file_name in split_files:
        (tmp_path / file_name).touch()
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = ready
    ctx.screen_loader.yml_file_dir = tmp_path
    ctx.screen_loader.screen_info_list = [
        _screen(screen_id, screen_name) for screen_id, screen_name in loaded]
    return ZzzBackendContext(ctx)


@pytest.mark.parametrize(
    ('loaded', 'split_files'),
    [
        ([], ['menu.yml', 'mail.yml']),
        ([('plugin_screen', '插件画面')], ['menu.yml']),
    ],
    ids=['合并缓存缺失-加载器为空', '合并缓存缺失-加载器只有插件画面'],
)
def test_create_screen_blocked_when_split_yml_not_loaded(
    tmp_path: Path, loaded: list[tuple[str, str]], split_files: list[str],
) -> None:
    """画面目录下有分档 yml 而加载器里一个分档画面都没有：写盘前拦下并指引重建合并缓存。"""
    backend = _create_backend(tmp_path, loaded, split_files)

    with pytest.raises(BackendNotReadyError, match='更新合并配置文件'):
        backend.create_screen('new_screen', '新画面')

    backend.ctx.screen_loader.save_screen.assert_not_called()


@pytest.mark.parametrize(
    ('loaded', 'split_files'),
    [
        ([], []),
        ([('menu', '菜单')], ['menu.yml', 'mail.yml']),
        ([], ['_od_merged.yml']),
    ],
    ids=['真首次建档-目录无分档', '分档未全部加载也放行', '目录只有合并缓存'],
)
def test_create_screen_passes_empty_loader_guard(
    tmp_path: Path, loaded: list[tuple[str, str]], split_files: list[str],
) -> None:
    """真首次建档、分档只加载到一部分、目录下只有合并缓存：都不拦，正常建画面并写盘。"""
    backend = _create_backend(tmp_path, loaded, split_files)

    result = backend.create_screen('new_screen', '新画面')

    assert result == ScreenCreateResult(screen_id='new_screen', screen_name='新画面')
    backend.ctx.screen_loader.save_screen.assert_called_once()


@pytest.mark.parametrize(
    ('app_id_kwargs', 'expected_app_id'),
    [
        ({}, ''),
        ({'app_id': None}, ''),
        ({'app_id': 'lost_void'}, 'lost_void'),
    ],
    ids=['省略app_id', '传None', '传应用id'],
)
def test_create_screen_saves_app_id(
    tmp_path: Path, app_id_kwargs: dict[str, str | None], expected_app_id: str,
) -> None:
    """合法入参：建出空画面（无 area）交给 save_screen；app_id 省略或传 None 都是全局画面（空串）。"""
    backend = _create_backend(tmp_path, loaded=[('menu', '菜单')], split_files=['menu.yml'])

    result = backend.create_screen('new_screen', '新画面', **app_id_kwargs)

    assert result == ScreenCreateResult(screen_id='new_screen', screen_name='新画面')
    saved = backend.ctx.screen_loader.save_screen.call_args.args[0]
    assert isinstance(saved, ScreenInfo)
    assert saved.area_list == []
    assert saved.app_id == expected_app_id


@pytest.mark.parametrize(
    ('screen_id', 'screen_name', 'msg_part'),
    [
        ('', '新画面', '不能为空'),
        ('new_screen', '', '不能为空'),
        ('../x', '新画面', 'screen_id 格式非法'),
        ('a/b', '新画面', 'screen_id 格式非法'),
        ('中文', '新画面', 'screen_id 格式非法'),
        ('_od_merged', '新画面', 'screen_id 格式非法'),
        ('menu', '菜单', 'screen_id 已存在'),
        ('Menu', '新画面', 'screen_id 已存在'),
        ('new_screen', '菜单', 'screen_name 已存在'),
    ],
    ids=['id为空', 'name为空', 'id含路径穿越', 'id含路径分隔符', 'id非英文数字下划线',
         'id下划线开头', 'id已存在', 'id仅大小写不同', 'name已存在'],
)
def test_create_screen_rejects_invalid_args(
    tmp_path: Path, screen_id: str, screen_name: str, msg_part: str,
) -> None:
    """入参非法：raise ScreenInfoError，不写盘。

    「id已存在」一行 screen_name 也已存在，报的是 screen_id：screen_id 查重排在 screen_name 之前。
    """
    backend = _create_backend(tmp_path, loaded=[('menu', '菜单')], split_files=['menu.yml'])

    with pytest.raises(ScreenInfoError, match=msg_part):
        backend.create_screen(screen_id, screen_name)

    backend.ctx.screen_loader.save_screen.assert_not_called()


# ===== MCP 工具标注 =====


def test_tool_annotations() -> None:
    """list_screen_names 是观察类工具，标 read_only；goto_screen / create_screen 是操作类工具，不标。"""
    tools = create_mcp_server(MagicMock(name='ZzzBackendContext'))._tool_manager._tools

    assert tools['list_screen_names'].annotations.read_only_hint is True
    assert tools['goto_screen'].annotations.read_only_hint is not True
    assert tools['create_screen'].annotations.read_only_hint is not True
