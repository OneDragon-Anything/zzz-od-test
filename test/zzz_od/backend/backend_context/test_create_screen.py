"""create_screen 的单元测试（ZzzBackendContext 直调）；另含 ctx 未就绪时 list_screen_names 一并 raise 的用例。

搭景与 mock 面见 screen_scene.py。本方法的加载器现场由 _create_backend 搭：画面目录桩到 pytest 的
tmp_path，需要「有分档」的用例在 tmp_path 下建空的 yml 文件（防线与查重只读文件名）。

校验顺序（失败走异常通道）：就绪 → 空加载器防线 → 非空 → screen_id 格式 → screen_id 内存查重 →
screen_id 磁盘查重 → screen_name 查重。
"""

from pathlib import Path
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


def _create_backend(tmp_path: Path, loaded: list[tuple[str, str]], split_files: list[str],
                    *, ready: bool = True) -> ZzzBackendContext:
    """搭 create_screen 的加载器现场：画面目录桩到 tmp_path，加载器里按 loaded 给画面。

    Args:
        loaded: 加载器里的画面，元素是 (screen_id, screen_name)。
        split_files: 在画面目录下建的分档 yml 文件名；建空文件即可，防线与查重只读文件名。
        ready: ctx.ready_for_application 的取值。
    """
    for file_name in split_files:
        (tmp_path / file_name).touch()
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = ready
    ctx.screen_loader.yml_file_dir = tmp_path
    ctx.screen_loader.screen_info_list = [
        make_screen(screen_id, screen_name) for screen_id, screen_name in loaded]
    return ZzzBackendContext(ctx)


def test_list_screen_names_and_create_screen_raise_when_ctx_not_ready(tmp_path: Path) -> None:
    """ctx 未就绪：list_screen_names 不静默返回空列表，create_screen 不写盘，都 raise。"""
    backend = _create_backend(tmp_path, loaded=[], split_files=[], ready=False)

    with pytest.raises(BackendNotReadyError):
        backend.list_screen_names()
    with pytest.raises(BackendNotReadyError):
        backend.create_screen('new_screen', '新画面')
    backend.ctx.screen_loader.save_screen.assert_not_called()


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
        ([('Menu', '菜单')], ['menu.yml', 'mail.yml']),
        ([], ['_od_merged.yml']),
    ],
    ids=['真首次建档-目录无分档', '分档未全部加载也放行-完全同名', '分档未全部加载也放行-仅大小写不同',
         '目录只有合并缓存'],
)
def test_create_screen_passes_empty_loader_guard(
    tmp_path: Path, loaded: list[tuple[str, str]], split_files: list[str],
) -> None:
    """真首次建档、分档只加载到一部分、目录下只有合并缓存：都不拦，正常建画面并写盘。

    「仅大小写不同」一例：防线比较时分档主名一侧与已加载 screen_id 一侧是两处各自的小写归一，
    少任何一处两个原样集合就没有交集，防线误拦，拿到的异常类型就不对（BackendNotReadyError）。
    """
    backend = _create_backend(tmp_path, loaded, split_files)

    result = backend.create_screen('new_screen', '新画面')

    assert result == ScreenCreateResult(screen_id='new_screen', screen_name='新画面')
    backend.ctx.screen_loader.save_screen.assert_called_once()


@pytest.mark.parametrize('screen_id', ['mail', 'Mail'], ids=['与分档主名同大小写', '仅大小写不同'])
def test_create_screen_rejects_existing_unloaded_split_yml(tmp_path: Path, screen_id: str) -> None:
    """磁盘查重：画面目录下有该 screen_id 的分档 yml 而加载器里没有这个画面——写盘前拦下，不写盘。

    同大小写一例锁「磁盘上有就拦」；仅大小写不同一例锁按小写比较（Windows 文件名不区分大小写）。
    """
    backend = _create_backend(tmp_path, loaded=[('Menu', '菜单')], split_files=['Menu.yml', 'mail.yml'])

    with pytest.raises(ScreenInfoError, match='已存在分档文件'):
        backend.create_screen(screen_id, '新画面')

    backend.ctx.screen_loader.save_screen.assert_not_called()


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
    tmp_path: Path, app_id_kwargs: dict[str, str | None], expected_app_id: str,
) -> None:
    """合法入参：建出空画面（无 area）交给 save_screen；app_id 省略或传 None 都是全局画面（空串），pc_alt 原样落盘。"""
    backend = _create_backend(tmp_path, loaded=[('menu', '菜单')], split_files=['menu.yml'])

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
def test_create_screen_rejects_invalid_args(
    tmp_path: Path, screen_id: str, screen_name: str, msg_part: str,
) -> None:
    """入参非法：raise ScreenInfoError，不写盘。

    「id已存在」两行入参 menu 与 Menu，画面目录下也有 Menu.yml：都报内存查重的「screen_id 已存在」，
    锁住内存查重排在磁盘查重之前。其中一行 screen_name 也已存在，报的仍是 screen_id：screen_id
    查重排在 screen_name 查重之前。
    """
    backend = _create_backend(tmp_path, loaded=[('Menu', '菜单')], split_files=['Menu.yml', 'mail.yml'])

    with pytest.raises(ScreenInfoError, match=msg_part):
        backend.create_screen(screen_id, screen_name)

    backend.ctx.screen_loader.save_screen.assert_not_called()
