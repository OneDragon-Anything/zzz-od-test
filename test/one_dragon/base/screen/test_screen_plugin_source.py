"""插件刷新、画面冲突及编辑隔离的回归测试。"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext
from one_dragon.utils.log_utils import log
from one_dragon_qt.view.devtools.devtools_screen_manage_interface import (
    DevtoolsScreenManageInterface,
)


@pytest.fixture
def loader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ScreenContext:
    base = tmp_path / 'base'
    base.mkdir()
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', property(lambda _: base))
    (base / 'home.yml').write_text('screen_id: home\nscreen_name: 首页', encoding='utf-8')
    plugin = tmp_path / 'plugin'
    plugin.mkdir()
    (plugin / 'menu.yml').write_text(
        'screen_id: menu\nscreen_name: 菜单\narea_list:\n'
        '  - {area_name: 返回, pc_rect: [1, 2, 3, 4], goto_list: [首页]}',
        encoding='utf-8',
    )
    ctx = ScreenContext()
    ctx.set_extra_screen_source(lambda: [(plugin, 'demo')])
    assert ctx.reload(from_separated_files=True)
    return ctx


def test_registration_refresh_only_reloads_plugins(loader: ScreenContext, tmp_path: Path) -> None:
    """插件更新、卸载即时生效，基础画面不受磁盘改动影响。"""
    assert loader.save()
    assert loader.reload()
    assert loader.get_screen('菜单').app_id == 'demo'
    assert loader.get_screen_route('菜单', '首页').can_go
    loader.enter_scope('demo')
    loader.merge_yml_file_path.write_text('[]', encoding='utf-8')
    (tmp_path / 'plugin/menu.yml').write_text(
        'screen_id: menu\nscreen_name: 新菜单', encoding='utf-8',
    )
    assert loader.reload(from_memory=True)
    assert loader.get_area('菜单', '返回') is not None

    ctx = MagicMock(screen_loader=loader)
    OneDragonContext.refresh_application_registration(ctx)
    assert loader.active_screen_names == {'首页', '新菜单'}
    assert loader.get_area('菜单', '返回') is None
    assert loader.get_screen_route('菜单', '首页') is None

    loader.set_extra_screen_source(lambda: [])
    OneDragonContext.refresh_application_registration(ctx)
    assert list(loader.screen_info_map) == ['首页']


def test_plugin_conflicts_and_bad_yaml_are_isolated(loader: ScreenContext, tmp_path: Path) -> None:
    plugin = tmp_path / 'plugin'
    for filename, data in {
        'bad': 'screen_id: [',
        'duplicate_id': 'screen_id: home\nscreen_name: 抢占',
        'duplicate_name': 'screen_id: other\nscreen_name: 首页',
        'second': 'screen_id: menu\nscreen_name: 同名插件',
        'valid': 'screen_id: ok\nscreen_name: 其它\napp_id: custom',
    }.items():
        (plugin / f'{filename}.yml').write_text(data, encoding='utf-8')
    assert loader.load_extra_screen_dir(str(plugin), 'manual')
    assert [(s.screen_name, s.app_id) for s in loader.screen_info_list] == [
        ('首页', ''), ('菜单', 'demo'), ('其它', 'custom'),
    ]


def test_same_plugin_directory_loaded_once(
    loader: ScreenContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """手工相对路径和注册表绝对路径指向同一目录时，以注册表为准。"""
    monkeypatch.chdir(tmp_path)
    with patch.object(log, 'warning') as warning:
        assert loader.load_extra_screen_dir('plugin', 'manual')
    warning.assert_not_called()
    assert loader.get_screen('菜单').app_id == 'demo'


def test_bad_base_cannot_overwrite_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """首次加载失败时，刷新插件也不能让空表覆盖缓存。"""
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', property(lambda _: tmp_path))
    loader = ScreenContext()
    loader.merge_yml_file_path.write_bytes(b'- [')
    assert not loader.reload()
    assert loader.reload_extra_screens()
    assert not loader.save()
    assert not loader.save_screen(ScreenInfo({'screen_id': 'new', 'screen_name': '新建'}))
    assert not loader.get_yml_file_path('new').exists()
    assert loader.merge_yml_file_path.read_bytes() == b'- ['


def test_failed_refresh_keeps_loaded_screens_editable(loader: ScreenContext) -> None:
    """分档更新报错后，仍能编辑并保存上次加载的画面。"""
    assert loader.save()
    before = loader.merge_yml_file_path.read_bytes()
    (loader.yml_file_dir / 'bad.yml').write_bytes(b'- [')
    ui = MagicMock()
    ui.ctx.screen_loader = loader
    DevtoolsScreenManageInterface._on_merge_clicked(ui)
    ui.show_info_bar.assert_called_once()
    assert loader.merge_yml_file_path.read_bytes() == before
    draft = loader.get_screen('首页', copy=True)
    draft.screen_name = '新首页'
    assert loader.save_screen(draft)
    assert loader.reload()
    assert loader.get_screen('新首页').screen_id == 'home'


def test_rename_can_retry_after_unlock(loader: ScreenContext) -> None:
    """Windows 占用旧分档时改名失败，关闭文件后可直接重试同一份草稿。"""
    assert loader.save()
    before = loader.merge_yml_file_path.read_bytes()
    draft = loader.get_screen('首页', copy=True)
    draft.screen_id = 'updated'
    old = loader.get_yml_file_path('home')
    with old.open('rb'):
        assert not loader.save_screen(draft)
    assert loader.get_screen('首页').screen_id == 'home'
    assert old.exists() and not loader.get_yml_file_path('updated').exists()
    assert loader.merge_yml_file_path.read_bytes() == before

    assert loader.save_screen(draft)
    assert not old.exists() and loader.get_yml_file_path('updated').exists()
    assert loader.reload()
    assert loader.get_screen('首页').screen_id == 'updated'


def test_rename_keeps_plugin_in_its_own_directory(loader: ScreenContext, tmp_path: Path) -> None:
    assert loader.save()
    cache = loader.merge_yml_file_path.read_bytes()
    assert [item['screen_id'] for item in yaml.safe_load(cache)] == ['home']
    draft = loader.get_screen('菜单', copy=True)
    draft.screen_id = 'updated'
    draft.area_list[0].goto_list.clear()
    assert loader.get_screen_route('菜单', '首页').can_go
    assert loader.get_area('菜单', '返回').goto_list == ['首页']
    assert loader.save_screen(draft)
    draft.screen_name = '未保存'
    assert loader.get_screen('菜单').screen_id == 'updated'
    assert not loader.get_screen_route('菜单', '首页').can_go
    assert not (tmp_path / 'plugin/menu.yml').exists()
    assert (tmp_path / 'plugin/updated.yml').exists()
    assert loader.delete_screen('updated')
    assert loader.reload()
    assert list(loader.screen_info_map) == ['首页']
    assert loader.merge_yml_file_path.read_bytes() == cache


@pytest.mark.parametrize(('name', 'new_id', 'new_name'), [
    ('首页', 'menu', '首页'),
    ('菜单', 'menu', '首页'),
    ('菜单', '../home', '菜单'),
])
def test_edit_rejects_conflicts(loader: ScreenContext, name: str, new_id: str, new_name: str) -> None:
    draft = loader.get_screen(name, copy=True)
    draft.screen_id, draft.screen_name = new_id, new_name
    assert not loader.save_screen(draft)
    assert loader.reload(from_separated_files=True)
    assert [s.screen_id for s in loader.screen_info_list] == ['home', 'menu']


def test_draft_id_cannot_overwrite_or_delete_another_screen(loader: ScreenContext) -> None:
    ui = MagicMock()
    ui.ctx.screen_loader = loader
    ui.chosen_screen = ScreenInfo({'screen_id': 'home', 'screen_name': '新建'})
    assert not loader.save_screen(ui.chosen_screen)
    DevtoolsScreenManageInterface._on_delete_clicked(ui)
    ui.chosen_screen = loader.get_screen('菜单', copy=True)
    ui.chosen_screen.screen_id = 'home'
    DevtoolsScreenManageInterface._on_delete_clicked(ui)
    assert loader.reload(from_separated_files=True)
    assert list(loader.screen_info_map) == ['首页']
