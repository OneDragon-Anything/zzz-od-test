from functools import partial
from types import SimpleNamespace

import yaml

from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.base.screen.screen_loader import ScreenContext


def test_disk_reload_follows_current_plugin_registration_order(tmp_path, monkeypatch):
    builtin, first, second = (tmp_path / name for name in ('builtin', 'first', 'second'))
    builtin.mkdir()
    for directory in (first, second):
        screen_dir = directory / 'screen_info'
        screen_dir.mkdir(parents=True)
        for name in ('原始画面', '插件画面'):
            (screen_dir / f'{name}.yml').write_text(yaml.safe_dump({'screen_id': name, 'screen_name': name}))
    (builtin / 'main.yml').write_text(yaml.safe_dump({'screen_id': 'builtin', 'screen_name': '原始画面'}))
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', builtin)
    registry = SimpleNamespace(plugin_infos=[
        SimpleNamespace(plugin_dir=None, app_id='没有目录'),
        SimpleNamespace(plugin_dir=first, app_id='first'),
        SimpleNamespace(plugin_dir=second, app_id='second'),
    ])
    loader = ScreenContext(partial(OneDragonContext.iter_plugin_screen_dirs, SimpleNamespace(factory_manager=registry)))
    loader.reload(from_separated_files=True)
    assert loader.get_screen('原始画面').screen_id == 'builtin'
    assert loader.get_screen('插件画面').app_id == 'first'
    loader.save(reload_after_save=False)

    registry.plugin_infos.pop(1)
    loader.reload(from_memory=True)
    assert loader.get_screen('插件画面').app_id == 'first'
    loader.reload()
    assert loader.get_screen('原始画面').screen_id == 'builtin'
    assert loader.get_screen('插件画面').app_id == 'second'
    assert [entry['screen_id'] for entry in yaml.safe_load(loader.merge_yml_file_path.read_text())] == ['builtin']
