"""create_screen 的单元测试（ZzzBackendContext 直调）；另含 ctx 未就绪时 list_screen_names 一并 raise 的用例。

搭景与 mock 面见 screen_scene.py。本方法只认加载器内存里的画面表（查重不读盘），加载器现场由
_create_backend 搭。

校验顺序（失败走异常通道）：就绪 → 非空 → screen_id 格式 → screen_id 查重 → screen_name 查重。
"""

from unittest.mock import MagicMock

import pytest
from screen_scene import make_screen

from one_dragon.base.screen.screen_info import ScreenInfo
from zzz_od.backend.backend_context import (
    BackendNotReadyError,
    ScreenInfoError,
    ZzzBackendContext,
)
from zzz_od.backend.schemas import ScreenCreateResult


def _create_backend(loaded: list[tuple[str, str]], *, ready: bool = True) -> ZzzBackendContext:
    """搭 create_screen 的加载器现场：加载器里按 loaded 给画面。

    Args:
        loaded: 加载器里的画面，元素是 (screen_id, screen_name)。
        ready: ctx.ready_for_application 的取值。
    """
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = ready
    ctx.screen_loader.screen_info_list = [
        make_screen(screen_id, screen_name) for screen_id, screen_name in loaded]
    return ZzzBackendContext(ctx)


def test_list_screen_names_and_create_screen_raise_when_ctx_not_ready() -> None:
    """ctx 未就绪：list_screen_names 不静默返回空列表，create_screen 不写盘，都 raise。"""
    backend = _create_backend(loaded=[], ready=False)

    with pytest.raises(BackendNotReadyError):
        backend.list_screen_names()
    with pytest.raises(BackendNotReadyError):
        backend.create_screen('new_screen', '新画面')
    backend.ctx.screen_loader.save_screen.assert_not_called()


def test_create_screen_on_empty_loader() -> None:
    """加载器里一个画面都没有（真首次建档）：正常建画面并写盘。"""
    backend = _create_backend(loaded=[])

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
def test_create_screen_saves_screen_level_attributes(
    app_id_kwargs: dict[str, str | None], expected_app_id: str,
) -> None:
    """合法入参：建出空画面（无 area）交给 save_screen；app_id 省略或传 None 都是全局画面（空串），pc_alt 原样落盘。"""
    backend = _create_backend(loaded=[('menu', '菜单')])

    result = backend.create_screen('new_screen', '新画面', pc_alt=True, **app_id_kwargs)

    assert result == ScreenCreateResult(screen_id='new_screen', screen_name='新画面')
    saved = backend.ctx.screen_loader.save_screen.call_args.args[0]
    assert isinstance(saved, ScreenInfo)
    assert saved.area_list == []
    assert saved.app_id == expected_app_id
    assert saved.pc_alt is True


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
def test_create_screen_rejects_invalid_args(screen_id: str, screen_name: str, msg_part: str) -> None:
    """入参非法：raise ScreenInfoError，不写盘。

    「id已存在」两行入参 menu 与 Menu 都报「screen_id 已存在」：查重按小写比较，Windows 文件名不区分
    大小写，仅大小写不同的两个 id 会落成同一个分档文件。其中一行 screen_name 也已存在，报的仍是
    screen_id：screen_id 查重排在 screen_name 查重之前。
    """
    backend = _create_backend(loaded=[('Menu', '菜单')])

    with pytest.raises(ScreenInfoError, match=msg_part):
        backend.create_screen(screen_id, screen_name)

    backend.ctx.screen_loader.save_screen.assert_not_called()
