"""get_screen_detail 的单元测试（ZzzBackendContext 直调）；另含 ctx 未就绪时 get_screen_detail 与
delete_screen 一并 raise 的用例。

搭景与 mock 面见 screen_scene.py。本文件的加载器现场：get_screen 按画面名返回真实画面档，
screen_route_map 给真实的 ScreenRoute 字典（节点数由用例指定，不依赖 test_goto_screen.py 的搭景函数）。

返回口径：就绪校验失败 raise BackendNotReadyError，画面名未找到 raise ScreenInfoError（未找到的包装
在 test_mcp_error_channel.py 经工具层锁），成功返回 ScreenDetailResult。
"""

from unittest.mock import MagicMock

import pytest
from screen_scene import make_screen

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea, ScreenAreaType
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenRoute, ScreenRouteNode
from zzz_od.backend.backend_context import (
    BackendNotReadyError,
    ZzzBackendContext,
)
from zzz_od.backend.schemas import ScreenAreaDetail, ScreenDetailResult


def _detail_backend(screen: ScreenInfo,
                    route_map: dict[str, ScreenRoute] | None = None) -> ZzzBackendContext:
    """搭 get_screen_detail 的加载器现场：画面表只有 screen，路由图里只有它出发的边（route_map）。"""
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    ctx.screen_loader.screen_info_list = [screen]
    ctx.screen_loader.get_screen.side_effect = {screen.screen_name: screen}.__getitem__
    ctx.screen_loader.screen_route_map = {screen.screen_name: route_map or {}}
    return ZzzBackendContext(ctx)


def _route(to_screen: str, *, hop_count: int) -> ScreenRoute:
    """从画面 A 出发到 to_screen 的一条路由，节点数由 hop_count 指定（0 = 不可达）。"""
    route = ScreenRoute('A', to_screen)
    for i in range(hop_count):
        route.node_list.append(
            ScreenRouteNode(from_screen='A', from_area=f'按钮-{i}', to_screen=to_screen))
    return route


def test_get_screen_detail_and_delete_screen_raise_when_ctx_not_ready() -> None:
    """ctx 未就绪（初始化在画面加载之前失败）：get_screen_detail 与 delete_screen 都 raise，不动加载器。

    就绪校验排在画面名查找之前：不校验的话，空加载器上的查找失败会被包装成「画面名未找到」，
    文案把人引向画面名写错了，实际是上下文没起来。
    """
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = False
    ctx.screen_loader.screen_info_list = []  # 画面还没加载
    ctx.screen_loader.get_screen.side_effect = Exception('未找到画面: 邮件')  # 空加载器上 get_screen 抛的裸异常
    backend = ZzzBackendContext(ctx)

    with pytest.raises(BackendNotReadyError):
        backend.get_screen_detail('邮件')
    with pytest.raises(BackendNotReadyError):
        backend.delete_screen('邮件')

    ctx.screen_loader.get_screen.assert_not_called()
    ctx.screen_loader.delete_screen.assert_not_called()


def test_get_screen_detail_returns_full_screen_archive() -> None:
    """数据正确性：画面级属性、按建档顺序的全部 area（文本 / 模板 / 带跳转边 / 全缺省各一个）、空路由图。

    整对象相等：area_type 取枚举值、pc_rect 是 4 个整数的列表、没设的字段是构造缺省值
    （'' / 缺省阈值 / None / []），area_count 等于 area 数。
    可变容器另锁身份（is not 活区域的原对象）：整对象相等分不出副本与原对象，
    拷贝保护被去掉时用例必须红——返回值若直接引用加载器里的活区域，改返回值会穿透改档。
    """
    title_area = ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT, pc_rect=Rect(10, 10, 200, 60),
                            text='邮件', id_mark=True, lcs_percent=0.6,
                            color_range=[[0, 0, 0], [255, 255, 255]])
    edge_area = ScreenArea(area_name='按钮-菜单', pc_rect=Rect(100, 200, 300, 400),
                           goto_list=['菜单'], gamepad_key='menu')
    screen = make_screen('email', '邮件', pc_alt=True, app_id='email', areas=[
        title_area,
        ScreenArea(area_name='图标', area_type=ScreenAreaType.TEMPLATE, pc_rect=Rect(500, 500, 560, 560),
                   template_sub_dir='email', template_id='icon', template_match_threshold=0.8),
        edge_area,
        ScreenArea(area_name='空白点位', pc_rect=Rect(1, 2, 3, 4)),
    ])

    result = _detail_backend(screen).get_screen_detail('邮件')

    assert result.areas[0].color_range is not title_area.color_range
    assert result.areas[2].goto_list is not edge_area.goto_list

    assert result == ScreenDetailResult(
        screen_name='邮件', screen_id='email', app_id='email', pc_alt=True, area_count=4, areas=[
            ScreenAreaDetail(
                area_name='标题', area_type='text', id_mark=True, pc_rect=[10, 10, 200, 60], text='邮件',
                lcs_percent=0.6, template_id='', template_sub_dir='', template_match_threshold=0.7,
                color_range=[[0, 0, 0], [255, 255, 255]], goto_list=[], gamepad_key=None),
            ScreenAreaDetail(
                area_name='图标', area_type='template', id_mark=False, pc_rect=[500, 500, 560, 560], text='',
                lcs_percent=0.5, template_id='icon', template_sub_dir='email', template_match_threshold=0.8,
                color_range=None, goto_list=[], gamepad_key=None),
            ScreenAreaDetail(
                area_name='按钮-菜单', area_type='none', id_mark=False, pc_rect=[100, 200, 300, 400], text='',
                lcs_percent=0.5, template_id='', template_sub_dir='', template_match_threshold=0.7,
                color_range=None, goto_list=['菜单'], gamepad_key='menu'),
            ScreenAreaDetail(
                area_name='空白点位', area_type='none', id_mark=False, pc_rect=[1, 2, 3, 4], text='',
                lcs_percent=0.5, template_id='', template_sub_dir='', template_match_threshold=0.7,
                color_range=None, goto_list=[], gamepad_key=None),
        ],
        goto_neighbors=[])


def test_get_screen_detail_goto_neighbors_sorted_and_multi_hop() -> None:
    """可达名单：路由图上从本画面可达的全部画面（含多跳），排除不可达与自身，结果排序。"""
    screen = make_screen('a', 'A')
    route_map = {  # 故意乱序：结果靠排序，不是沿用路由表的顺序
        'C': _route('C', hop_count=2),  # 两跳也算可达：只看 can_go，不按节点数过滤
        'A': _route('A', hop_count=1),  # 自指路由节点非空：靠画面名排除自身，不是碰巧 can_go 为假
        'D': _route('D', hop_count=0),  # 不可达
        'B': _route('B', hop_count=1),
    }

    result = _detail_backend(screen, route_map).get_screen_detail('A')

    assert result.goto_neighbors == ['B', 'C']
