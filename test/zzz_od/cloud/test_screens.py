"""画面编辑器的保存和重载必须保留云校准，且不将它写进原始分档。"""

from types import SimpleNamespace

import yaml

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext
from zzz_od.cloud.context import configure_cloud_screens
from zzz_od.cloud.screens import CloudCvService, CloudScreenContext


def test_editor_round_trip_reapplies_calibration(tmp_path, monkeypatch):
    monkeypatch.setattr(CloudScreenContext, 'yml_file_dir', tmp_path)
    monkeypatch.setattr(CloudScreenContext, 'cloud_screen_dir', tmp_path / 'cloud')
    loader = CloudScreenContext()
    fields = {'area_name': '主区域名称', 'pc_rect': [0, 0, 900, 600]}
    loader.save_screen(ScreenInfo({'screen_id': 'map', 'screen_name': '地图', 'area_list': [fields]}))

    mark = Point(650, 270)
    assert loader.get_area('地图', '主区域名称').matched_click_point(mark).tuple() == (750, 300)
    edit = loader.get_screen('地图', copy=True)
    assert edit.area_list[0].matched_click_point(mark) is mark
    edit.area_list[0].pc_rect = Rect(0, 0, 1200, 900)
    loader.save_screen(edit)
    assert edit.area_list[0].matched_click_point(mark) is mark
    edit.area_list[0].pc_rect = Rect(0, 0, 1500, 900)
    assert loader.get_area('地图', '主区域名称').rect.x2 == 1200
    loader.save_screen(edit)
    for reload_args in ({'from_memory': True}, {}, {'from_separated_files': True}):
        loader.reload(**reload_args)
        area = loader.get_area('地图', '主区域名称')
        assert area.matched_click_point(mark).tuple() == (750, 150)
        assert area is loader.get_screen('地图').area_list[0]
        assert area.to_dict() == edit.area_list[0].to_dict()

    saved = yaml.safe_load((tmp_path / 'map.yml').read_text())
    assert saved == edit.to_dict()
    edit.remove_area_by_name('主区域名称')
    loader.save_screen(edit)
    assert loader.get_area('地图', '主区域名称') is None


def test_plugin_and_cloud_screens_keep_source_and_priority(tmp_path, monkeypatch):
    builtin = tmp_path / 'builtin'
    plugin = tmp_path / 'plugin'
    cloud = tmp_path / 'cloud'
    for folder in (builtin, plugin, cloud):
        folder.mkdir()
    monkeypatch.setattr(CloudScreenContext, 'yml_file_dir', builtin)
    monkeypatch.setattr(CloudScreenContext, 'cloud_screen_dir', cloud)
    for folder, name, screen_id in (
        (plugin, '同名画面', 'plugin_screen'),
        (cloud, '同名画面', 'cloud_fallback'),
        (cloud, '云大厅', 'cloud_home'),
    ):
        path = folder / f'{screen_id}.yml'
        path.write_text(yaml.safe_dump({'screen_id': screen_id, 'screen_name': name}))

    loader = CloudScreenContext(lambda: [(plugin, 'plugin')])
    for reload_args in ({}, {'from_separated_files': True}):
        loader.reload(**reload_args)
        assert loader.get_screen('同名画面').app_id == 'plugin'
        assert loader.get_screen('云大厅').screen_id == 'cloud_home'

    edited = loader.get_screen('云大厅', copy=True)
    edited.screen_id = 'renamed_home'
    loader.save_screen(edited)
    assert (cloud / 'renamed_home.yml').exists()
    assert not (cloud / 'cloud_home.yml').exists()
    assert not (builtin / 'renamed_home.yml').exists()
    loader.delete_screen('renamed_home')
    assert '云大厅' not in loader.screen_info_map
    assert not (cloud / 'renamed_home.yml').exists()

    (plugin / 'plugin_screen.yml').unlink()
    loader.reload(from_separated_files=True)
    assert loader.get_screen('同名画面').screen_id == 'cloud_fallback'
    assert '云大厅' not in loader.screen_info_map


def test_switching_recognition_keeps_live_plugin_order_and_same_mode(tmp_path, monkeypatch):
    builtin, plugin, cloud = (tmp_path / name for name in ('builtin', 'plugin', 'cloud'))
    for folder in (builtin, plugin, cloud):
        folder.mkdir()
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', builtin)
    monkeypatch.setattr(CloudScreenContext, 'cloud_screen_dir', cloud)
    for folder, name in ((plugin, '插件画面'), (cloud, '云大厅')):
        (folder / 'screen.yml').write_text(yaml.safe_dump({'screen_id': name, 'screen_name': name}))

    def plugin_dirs():
        return [(plugin, 'plugin')]

    initial = ScreenContext(plugin_dirs)
    initial.reload()
    custom_cv = object()
    ctx = SimpleNamespace(screen_loader=initial, cv_service=custom_cv, iter_plugin_screen_dirs=plugin_dirs,
                          ocr=None, template_loader=None)
    configure_cloud_screens(ctx, enabled=False)
    assert ctx.screen_loader is initial and ctx.cv_service is custom_cv

    configure_cloud_screens(ctx, enabled=True)
    cloud_loader = ctx.screen_loader
    assert isinstance(ctx.cv_service, CloudCvService)
    assert cloud_loader.get_screen('插件画面').app_id == 'plugin'
    assert cloud_loader.get_screen('云大厅').screen_name == '云大厅'
    configure_cloud_screens(ctx, enabled=True)
    assert ctx.screen_loader is cloud_loader

    configure_cloud_screens(ctx, enabled=False)
    assert type(ctx.screen_loader) is ScreenContext
    assert not isinstance(ctx.cv_service, CloudCvService)
    assert ctx.screen_loader.get_screen('插件画面').app_id == 'plugin'
    assert '云大厅' not in ctx.screen_loader.screen_info_map
