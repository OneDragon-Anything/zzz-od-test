"""ScreenContext 插件画面来源、from_memory 语义与 SCREEN_INFO_DIR 的回归测试。

不依赖 TestContext/镜像资源：直接构造 ScreenContext + tmp_path 假 yml + 假来源回调。
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml

from one_dragon.base.operation.application.application_factory_manager import (
    ApplicationFactoryManager,
)
from one_dragon.base.operation.application.plugin_info import PluginInfo, PluginSource
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext
from one_dragon.utils import os_utils

WorkDir = tuple[Path, Path]


@pytest.fixture()
def work_dir(tmp_path: Path) -> Iterator[WorkDir]:
    original = os_utils.get_work_dir()
    os_utils.set_work_dir(tmp_path)
    screen_dir = tmp_path / 'assets' / 'game_data' / 'screen_info'
    screen_dir.mkdir(parents=True)
    try:
        yield tmp_path, screen_dir
    finally:
        os_utils.set_work_dir(original)


def _screen(screen_id: str, screen_name: str, app_id: str | None = None,
            area_list: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        'screen_id': screen_id,
        'screen_name': screen_name,
        'area_list': area_list if area_list is not None else [],
    }
    if app_id is not None:
        data['app_id'] = app_id
    return data


def _dump(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')


def _make_ctx(screen_dir: Path, plugin_dirs: list[tuple[Path, str]]) -> ScreenContext:
    _dump(screen_dir / 'global.yml', _screen('id_global', 'global_screen'))
    ctx = ScreenContext()
    sources = list(plugin_dirs)
    ctx.set_extra_screen_source(lambda: list(sources))
    return ctx


def test_plugin_screens_survive_all_reload_modes(work_dir: WorkDir) -> None:
    """① 四种 reload（init/from_memory/from_separated_files/refresh）后插件画面保留、app_id 正确。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    _dump(plugin_dir / 'plugin.yml', _screen('id_plugin', 'plugin_screen'))
    ctx = _make_ctx(screen_dir, [(plugin_dir, 'bagel')])

    assert ctx.reload(from_separated_files=True) is True
    assert ctx.screen_info_map['plugin_screen'].app_id == 'bagel'

    ctx.save(reload_after_save=False)  # 生成 _od_merged.yml
    # init 默认走合并文件 reload，必须真正执行并成功
    assert ctx.reload() is True
    assert ctx.screen_info_map['plugin_screen'].app_id == 'bagel'
    assert 'global_screen' in ctx.screen_info_map

    assert ctx.reload(from_memory=True) is True
    assert ctx.screen_info_map['plugin_screen'].app_id == 'bagel'
    assert ctx._extra_screen_ids == {'id_plugin'}

    assert ctx.reload_extra_screens() is True  # refresh
    assert ctx.screen_info_map['plugin_screen'].app_id == 'bagel'


def test_plugin_uninstall_disappears_after_non_memory_reload(work_dir: WorkDir) -> None:
    """② 回调不再返回插件目录 → 非内存重建后插件画面消失，base 保留。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    _dump(plugin_dir / 'plugin.yml', _screen('id_plugin', 'plugin_screen'))
    sources: list[tuple[Path, str]] = [(plugin_dir, 'bagel')]
    ctx = ScreenContext()
    ctx.set_extra_screen_source(lambda: list(sources))
    _dump(screen_dir / 'global.yml', _screen('id_global', 'global_screen'))
    assert ctx.reload(from_separated_files=True) is True
    assert 'plugin_screen' in ctx.screen_info_map

    sources.clear()
    assert ctx.reload_extra_screens() is True
    assert 'plugin_screen' not in ctx.screen_info_map
    assert 'global_screen' in ctx.screen_info_map
    assert ctx._extra_screen_ids == set()

    assert ctx.reload(from_separated_files=True) is True
    assert 'plugin_screen' not in ctx.screen_info_map


def test_conflicts_and_bad_plugin_yaml_are_skipped(work_dir: WorkDir) -> None:
    """③ base 同名/同 id 跳过，坏 YAML / 缺 pc_rect 跳过，其它画面正常。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    _dump(screen_dir / 'base_name.yml', _screen('base_1', 'base_screen'))
    _dump(screen_dir / 'base_id.yml', _screen('dup_id', 'base_screen_2'))
    _dump(plugin_dir / 'name_conflict.yml', _screen('plugin_1', 'base_screen'))
    _dump(plugin_dir / 'id_conflict.yml', _screen('dup_id', 'plugin_screen_2'))
    (plugin_dir / 'bad_syntax.yml').write_text('screen_id: [unclosed\n', encoding='utf-8')
    _dump(plugin_dir / 'bad_area.yml', _screen(
        'bad_area', 'bad_area_screen',
        area_list=[{'area_name': 'broken'}],
    ))
    (plugin_dir / 'bad_date.yml').write_text('screen_id: !!timestamp xxx', encoding='utf-8')
    (plugin_dir / 'bad_int.yml').write_text('screen_id: !!int ""', encoding='utf-8')
    _dump(plugin_dir / 'bad_name.yml', {'screen_id': 'bad', 'screen_name': ['bad']})
    _dump(plugin_dir / 'bad_id.yml', {'screen_id': {}, 'screen_name': 'broken'})
    _dump(plugin_dir / 'empty.yml', {'screen_id': 'empty', 'screen_name': ' '})
    _dump(plugin_dir / 'good.yml', _screen('good_id', 'good_screen'))
    ctx = _make_ctx(screen_dir, [(plugin_dir, 'bagel')])

    assert ctx.reload(from_separated_files=True) is True
    assert 'base_screen' in ctx.screen_info_map
    assert 'base_screen_2' in ctx.screen_info_map
    assert 'good_screen' in ctx.screen_info_map
    assert ctx.screen_info_map['good_screen'].app_id == 'bagel'
    assert 'plugin_screen_2' not in ctx.screen_info_map
    assert 'bad_area_screen' not in ctx.screen_info_map
    assert set(ctx.screen_info_map) == {'base_screen', 'base_screen_2', 'good_screen', 'global_screen'}


def test_from_memory_keeps_save_edit_without_reading_disk(work_dir: WorkDir, monkeypatch: pytest.MonkeyPatch) -> None:
    """④ 改插件画面名后 save_screen → from_memory 不重读磁盘也生效。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    plugin_file = plugin_dir / 'plugin.yml'
    _dump(plugin_file, _screen('id_plugin', 'plugin_screen'))
    ctx = _make_ctx(screen_dir, [(plugin_dir, 'bagel')])
    assert ctx.reload(from_separated_files=True) is True

    edited = ctx.get_screen('plugin_screen', copy=True)
    edited.screen_name = 'plugin_screen_renamed'
    ctx.save_screen(edited)

    def _must_not_call(*args: Any, **kwargs: Any) -> None:
        raise AssertionError('from_memory 不应重读插件目录')

    monkeypatch.setattr(ctx, '_build_extras', _must_not_call)
    assert ctx.reload(from_memory=True) is True
    assert 'plugin_screen_renamed' in ctx.screen_info_map
    assert 'plugin_screen' not in ctx.screen_info_map
    assert ctx._extra_screen_ids == {'id_plugin'}


def test_from_memory_never_reads_plugin_dirs(work_dir: WorkDir, monkeypatch: pytest.MonkeyPatch) -> None:
    """⑤ from_memory 全程不读插件目录（_build_extras 计数为 0）。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    _dump(plugin_dir / 'plugin.yml', _screen('id_plugin', 'plugin_screen'))
    ctx = _make_ctx(screen_dir, [(plugin_dir, 'bagel')])
    assert ctx.reload(from_separated_files=True) is True

    calls: list[int] = []
    original = ctx._build_extras

    def _counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(ctx, '_build_extras', _counting)
    assert ctx.reload(from_memory=True) is True
    assert calls == []


def _make_plugin_ctx(work_dir: WorkDir) -> tuple[ScreenContext, Path, Path, Path]:
    tmp, screen_dir = work_dir
    _dump(screen_dir / 'base.yml', _screen('id_base', 'base_screen'))
    dir_a = tmp / 'plugin_a'
    dir_b = tmp / 'plugin_b'
    _dump(dir_a / 'plugin_a.yml', _screen('id_plugin_a', 'plugin_a'))
    _dump(dir_b / 'plugin_b.yml', _screen('id_plugin_b', 'plugin_b'))
    ctx = ScreenContext()
    ctx.set_extra_screen_source(lambda: [(dir_a, 'app_a'), (dir_b, 'app_b')])
    assert ctx.reload(from_separated_files=True) is True
    return ctx, dir_a, dir_b, screen_dir


@pytest.mark.parametrize(('new_id', 'new_name'), [
    ('id_base', 'plugin_a'),        # F1: 插件 id 改成 base 的 id
    ('id_plugin_a', 'base_screen'),  # F2: 插件 name 改成 base 的 name
    ('id_plugin_b', 'plugin_a'),     # F3: 改成另一个插件的 id
])
def test_plugin_screen_edit_cannot_steal_other_screen(work_dir: WorkDir, monkeypatch: pytest.MonkeyPatch, new_id: str, new_name: str) -> None:
    """P1 F1/F2/F3：插件画面改成 base/其它插件的 id 或 name → warning + 拒绝保存。"""
    from one_dragon.base.screen import screen_loader as loader_module

    ctx, dir_a, _dir_b, _screen_dir = _make_plugin_ctx(work_dir)
    warnings: list[str] = []
    monkeypatch.setattr(
        loader_module.log, 'warning',
        lambda message, *args, **kwargs: warnings.append(message % args),
    )

    edited = ctx.get_screen('plugin_a', copy=True)
    edited.screen_id = new_id
    edited.screen_name = new_name
    ctx.save_screen(edited)

    assert any('不能改成其它画面' in message for message in warnings), warnings
    assert ctx.screen_info_map['base_screen'].screen_id == 'id_base'
    assert ctx.screen_info_map['plugin_a'].screen_id == 'id_plugin_a'
    assert ctx.screen_info_map['plugin_b'].screen_id == 'id_plugin_b'
    assert any(path.suffix == '.yml' for path in dir_a.iterdir())
    saved = yaml.safe_load((dir_a / 'plugin_a.yml').read_text(encoding='utf-8'))
    assert saved['screen_id'] == 'id_plugin_a'
    assert saved['screen_name'] == 'plugin_a'


def test_reload_logs_external_caller_and_internal_debug(work_dir: WorkDir) -> None:
    """维护者第 5 点：外部调用 info 带模块名，save 内部 from_memory 重载走 debug。"""
    import logging

    from one_dragon.base.screen import screen_loader as loader_module

    _tmp, screen_dir = work_dir
    _dump(screen_dir / 'global.yml', _screen('id_global', 'global_screen'))
    ctx = ScreenContext()
    records: list[logging.LogRecord] = []

    class CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = CaptureHandler()
    logger = loader_module.log
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        assert ctx.reload(from_separated_files=True) is True
        reload_records = [r for r in records if '画面重载 caller=' in r.getMessage()]
        assert any(
            r.levelno == logging.INFO and __name__ in r.getMessage()
            for r in reload_records
        ), [r.getMessage() for r in reload_records]

        records.clear()
        ctx.save(reload_after_save=True)  # save 内部触发 from_memory 重载
        reload_records = [r for r in records if '画面重载 caller=' in r.getMessage()]
        assert any(
            r.levelno == logging.DEBUG and 'caller=screen_loader.save' in r.getMessage()
            for r in reload_records
        ), [r.getMessage() for r in reload_records]
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)


def _read_dir(const: Any, attr: str, default: str = 'screen_info') -> str:
    return ApplicationFactoryManager._read_relative_dir(const, 'app', attr, default)


def test_screen_info_dir_const_validation(tmp_path: Path) -> None:
    """⑥ SCREEN_INFO_DIR：默认/自定义/空串/.. /绝对路径/C:foo/非 str/'.' 校验。"""
    assert _read_dir(SimpleNamespace(), 'SCREEN_INFO_DIR', PluginInfo.screen_info_dir) == 'screen_info'
    assert _read_dir(SimpleNamespace(SCREEN_INFO_DIR='custom_screens'), 'SCREEN_INFO_DIR') == 'custom_screens'
    assert _read_dir(SimpleNamespace(SCREEN_INFO_DIR=''), 'SCREEN_INFO_DIR') == ''
    assert _read_dir(SimpleNamespace(SCREEN_INFO_DIR='  screens  '), 'SCREEN_INFO_DIR') == 'screens'

    bad_values = ['..', '../outside', '.', './', str(tmp_path / 'absolute')]
    if os.name == 'nt':
        bad_values.extend(['C:foo', '\\outside'])
    for bad in bad_values:
        with pytest.raises(ImportError):
            _read_dir(SimpleNamespace(SCREEN_INFO_DIR=bad), 'SCREEN_INFO_DIR')

    with pytest.raises(ImportError):
        _read_dir(SimpleNamespace(SCREEN_INFO_DIR=123), 'SCREEN_INFO_DIR')

    # KEY_SIM_DIR 共用同一套校验
    assert _read_dir(SimpleNamespace(KEY_SIM_DIR='key_sim'), 'KEY_SIM_DIR', '') == 'key_sim'
    with pytest.raises(ImportError):
        _read_dir(SimpleNamespace(KEY_SIM_DIR='..'), 'KEY_SIM_DIR', '')


_FACTORY_SOURCE = '''
from one_dragon.base.operation.application.application_factory import ApplicationFactory
from . import const


class PluginFactory(ApplicationFactory):
    def __init__(self, ctx):
        ApplicationFactory.__init__(self, const)

    def create_application(self, instance_idx, group_id):
        return None

    def create_config(self, instance_idx, group_id):
        return None
'''


def _write_plugin(plugins_dir: Path, app_id: str, extra_const: str = '') -> Path:
    plugin_dir = plugins_dir / app_id
    plugin_dir.mkdir(parents=True)
    (plugin_dir / '__init__.py').write_text('', encoding='utf-8')
    (plugin_dir / 'const.py').write_text(
        f'APP_ID = "{app_id}"\nAPP_NAME = "{app_id}"\n'
        f'DEFAULT_GROUP = False\nNEED_NOTIFY = False\n{extra_const}',
        encoding='utf-8',
    )
    (plugin_dir / 'factory.py').write_text(_FACTORY_SOURCE, encoding='utf-8')
    return plugin_dir


def _discover(plugins_dir: Path) -> ApplicationFactoryManager:
    manager = ApplicationFactoryManager(
        cast(Any, object()), [(plugins_dir, PluginSource.THIRD_PARTY)],
    )
    manager.discover_factories()
    return manager


def test_bad_screen_info_dir_marks_scan_failure_but_others_load(tmp_path: Path) -> None:
    """⑥续 非法 SCREEN_INFO_DIR 只记 scan_failures，不中断其它插件扫描。"""
    plugins_dir = tmp_path / 'plugins'
    _write_plugin(plugins_dir, 'bad_screen_dir', extra_const='SCREEN_INFO_DIR = ".."\n')
    _write_plugin(plugins_dir, 'good_plugin')

    manager = _discover(plugins_dir)
    assert manager.get_plugin_info('bad_screen_dir') is None
    assert manager.get_plugin_info('good_plugin') is not None
    good_info = manager.get_plugin_info('good_plugin')
    assert good_info is not None and good_info.screen_info_dir == 'screen_info'
    assert len(manager.scan_failures) == 1
    assert 'SCREEN_INFO_DIR' in manager.scan_failures[0][1]


def test_manual_and_callback_same_dir_loads_once(work_dir: WorkDir) -> None:
    """⑦ 手工注入与回调同目录 → 只加载一份，app_id 以回调为准。"""
    tmp, screen_dir = work_dir
    plugin_dir = tmp / 'plugin_screens'
    _dump(plugin_dir / 'plugin.yml', _screen('id_plugin', 'plugin_screen'))
    ctx = _make_ctx(screen_dir, [(plugin_dir, 'callback_app')])

    assert ctx.load_extra_screen_dir(str(plugin_dir), 'manual_app') is True
    assert ctx.reload(from_separated_files=True) is True

    screens = [s for s in ctx.screen_info_list if s.screen_id == 'id_plugin']
    assert len(screens) == 1
    assert screens[0].app_id == 'callback_app'
    assert ctx._extra_screen_ids == {'id_plugin'}


@pytest.mark.parametrize('bad_value', ['..', '.', './', 'C:outside'])
def test_bad_relative_dir_values_raise(bad_value: str) -> None:
    """⑥续2 参数化覆盖几类越界目录名。"""
    if os.name != 'nt' and bad_value.startswith('C:'):
        pytest.skip('盘符形态仅 Windows 可构造')
    with pytest.raises(ImportError):
        _read_dir(SimpleNamespace(SCREEN_INFO_DIR=bad_value), 'SCREEN_INFO_DIR')


def test_plugin_info_default_screen_info_dir(tmp_path: Path) -> None:
    """PluginInfo 默认 screen_info_dir 为 'screen_info'。"""
    info = PluginInfo(app_id='a', app_name='a', default_group=False)
    assert info.screen_info_dir == 'screen_info'
    assert info.plugin_dir is None or isinstance(info.plugin_dir, Path)



def test_goto_list_filters_invalid_elements() -> None:
    """goto_list 非 str / 空串元素被过滤，正常元素保留且 to_dict 不变。"""
    area = ScreenArea(
        area_name='a', screen_name='s',
        goto_list=['ok', 1, '', None],  # type: ignore[list-item]
    )
    assert area.goto_list == ['ok']
    assert area.to_dict()['goto_list'] == ['ok']


@pytest.mark.parametrize('bad_value', ['not-a-list', 1, {'a': 1}, None])
def test_goto_list_invalid_container_becomes_empty(bad_value: Any) -> None:
    area = ScreenArea(area_name='a', screen_name='s', goto_list=bad_value)
    assert area.goto_list == []


def test_init_screen_route_skips_bad_goto_elements(work_dir: WorkDir) -> None:
    """init_screen_route 对运行时塞入的坏 goto 元素不抛错。"""
    _tmp, screen_dir = work_dir
    _dump(screen_dir / 'global.yml', _screen(
        'id_global', 'global_screen',
        area_list=[{
            'area_name': 'a', 'pc_rect': [1, 2, 3, 4], 'text': 'x',
            'goto_list': ['global_screen'],
        }],
    ))
    ctx = ScreenContext()
    assert ctx.reload(from_separated_files=True) is True
    area = ctx.get_screen('global_screen').area_list[0]
    area.goto_list = [123, 'global_screen']  # type: ignore[list-item]
    ctx.init_screen_route()  # 不应抛错
    assert ctx.screen_route_map['global_screen']['global_screen'].can_go



def test_plugin_screen_rename_success(work_dir: WorkDir) -> None:
    """正常唯一改名：新文件写成功、旧文件删除、内存更新。"""
    ctx, dir_a, _dir_b, _tmp = _make_plugin_ctx(work_dir)
    edited = ctx.get_screen('plugin_a', copy=True)
    edited.screen_id = 'id_plugin_a2'
    edited.screen_name = 'plugin_a2'

    assert ctx.save_screen(edited) is True
    assert (dir_a / 'id_plugin_a2.yml').exists()
    assert not (dir_a / 'plugin_a.yml').exists()
    assert ctx.screen_info_map['plugin_a2'].screen_id == 'id_plugin_a2'
    assert ctx._extra_screen_paths['id_plugin_a2'] == dir_a / 'id_plugin_a2.yml'


@pytest.mark.parametrize('invalid', ['bad/id', '', ' ', '_od_merged', 'bad\\id'])
def test_plugin_screen_rename_invalid_id_keeps_old_file(work_dir: WorkDir, invalid: str) -> None:
    """非法 id（含路径分隔符）→ False，旧 yml 与内存都保留。"""
    ctx, dir_a, _dir_b, _tmp = _make_plugin_ctx(work_dir)
    edited = ctx.get_screen('plugin_a', copy=True)
    edited.screen_id = invalid

    assert ctx.save_screen(edited) is False
    assert (dir_a / 'plugin_a.yml').exists()
    assert ctx.screen_info_map['plugin_a'].screen_id == 'id_plugin_a'
    saved = yaml.safe_load((dir_a / 'plugin_a.yml').read_text(encoding='utf-8'))
    assert saved['screen_id'] == 'id_plugin_a'


def test_plugin_screen_write_oserror_keeps_old_state(work_dir: WorkDir, monkeypatch: pytest.MonkeyPatch) -> None:
    """写盘 OSError → False，旧文件与内存保持原样，临时文件清理。"""
    from one_dragon.base.screen import screen_loader as loader_module

    ctx, dir_a, _dir_b, _tmp = _make_plugin_ctx(work_dir)
    before = (dir_a / 'plugin_a.yml').read_text(encoding='utf-8')
    edited = ctx.get_screen('plugin_a', copy=True)
    edited.screen_name = 'plugin_a_renamed'

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(loader_module.os, 'replace', _boom)
    assert ctx.save_screen(edited) is False
    assert (dir_a / 'plugin_a.yml').read_text(encoding='utf-8') == before
    assert ctx.screen_info_map['plugin_a'].screen_name == 'plugin_a'
    assert list(dir_a.glob('*.tmp')) == []


def test_delete_screen_failure_keeps_memory(work_dir: WorkDir) -> None:
    """删除插件文件失败（只读）→ False，内存与路由不变。"""
    ctx, dir_a, _dir_b, _tmp = _make_plugin_ctx(work_dir)
    file_path = dir_a / 'plugin_a.yml'
    before_names = set(ctx.screen_info_map)
    file_path.chmod(stat.S_IREAD)
    try:
        assert ctx.delete_screen('id_plugin_a') is False
    finally:
        file_path.chmod(stat.S_IWRITE)
    assert file_path.exists()
    assert set(ctx.screen_info_map) == before_names
    assert 'id_plugin_a' in ctx._extra_screen_ids


def test_failed_area_changes_do_not_leak_into_next_save(work_dir: WorkDir) -> None:
    """失败的增删不得污染查询，也不能随下次成功的编辑落盘。"""
    from zzz_od.backend.backend_context import ScreenInfoError, ZzzBackendContext

    loader, directory = _make_base_pair_ctx(work_dir)
    ctx = MagicMock(ready_for_application=True, screen_loader=loader)
    backend = ZzzBackendContext(ctx)
    backend.upsert_screen_area('base_a', 'keep', [1, 2, 3, 4], text='x')
    with patch.object(loader, 'save_screen', return_value=False):
        with pytest.raises(ScreenInfoError, match='保存失败'):
            backend.upsert_screen_area('base_a', 'failed', [1, 2, 3, 4], text='x')
        with pytest.raises(ScreenInfoError, match='保存失败'):
            backend.delete_screen_area('base_a', 'keep')
    assert [a.area_name for a in loader.get_screen('base_a').area_list] == ['keep']
    backend.upsert_screen_area('base_a', 'other', [1, 2, 3, 4], text='x')
    saved = yaml.safe_load((directory / 'id_a.yml').read_bytes())
    assert [a['area_name'] for a in saved['area_list']] == ['keep', 'other']


@pytest.mark.parametrize('invalid', ['- [', 'screen_id: a', '- {}', ''])
def test_failed_init_blocks_writes_until_base_recovers(work_dir: WorkDir, invalid: str) -> None:
    """首次加载失败后，刷新插件或重算内存都不能赋予写权限。"""
    from one_dragon.base.operation import one_dragon_context as od
    from zzz_od.backend.backend_context import ScreenInfoError, ZzzBackendContext

    _, directory = work_dir
    loader = ScreenContext()
    _dump(directory / 'a.yml', _screen('a', 'A'))
    loader.merge_yml_file_path.write_text(invalid, encoding='utf-8')
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    ctx = MagicMock(screen_loader=loader, _application_registered=True)
    ctx.custom_config.ui_language = 'zh_CN'
    ctx.env_config.is_gh_proxy = False
    with patch.object(od.i18_utils, 'update_default_lang'), patch.object(od.log_utils, 'set_log_level'):
        od.OneDragonContext.init(ctx)
    ctx.dispatch_event.assert_called_once()
    assert ctx.dispatch_event.call_args.args[0] == od.ContextNotifyEvent.EVENT_ID
    assert ctx.ready_for_application
    loader.reload_extra_screens()
    loader.reload(from_memory=True)
    backend = ZzzBackendContext(ctx)
    with pytest.raises(ScreenInfoError):
        backend.create_screen('new', 'N')
    assert not loader.save()
    assert not loader.delete_screen('a')
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    assert loader.reload(from_separated_files=True)
    backend.create_screen('new', 'N')
    assert {item['screen_id'] for item in yaml.safe_load(loader.merge_yml_file_path.read_bytes())} == {'a', 'new'}


def _make_base_pair_ctx(work_dir: WorkDir) -> tuple[ScreenContext, Path]:
    _tmp, screen_dir = work_dir
    _dump(screen_dir / 'id_a.yml', _screen('id_a', 'base_a'))
    _dump(screen_dir / 'id_b.yml', _screen('id_b', 'base_b'))
    ctx = ScreenContext()
    assert ctx.reload(from_separated_files=True) is True
    return ctx, screen_dir


@pytest.mark.parametrize(('new_id', 'new_name'), [
    ('id_b', 'base_a'),  # 改 id 撞 B
    ('id_a', 'base_b'),  # 改 name 撞 B
])
def test_base_rename_conflicts_with_other_base(work_dir: WorkDir, monkeypatch: pytest.MonkeyPatch, new_id: str, new_name: str) -> None:
    """base 画面改名撞另一 base 的 id/name → False，A/B 与文件都保持原样。"""
    from one_dragon.base.screen import screen_loader as loader_module

    ctx, screen_dir = _make_base_pair_ctx(work_dir)
    file_a_before = (screen_dir / 'id_a.yml').read_bytes()
    file_b_before = (screen_dir / 'id_b.yml').read_bytes()
    warnings: list[str] = []
    monkeypatch.setattr(
        loader_module.log, 'warning',
        lambda message, *args, **kwargs: warnings.append(message % args),
    )

    edited = ctx.get_screen('base_a', copy=True)
    edited.screen_id = new_id
    edited.screen_name = new_name
    assert ctx.save_screen(edited) is False

    assert any('不能改成其它基础画面' in message for message in warnings), warnings
    assert ctx.screen_info_map['base_a'].screen_id == 'id_a'
    assert ctx.screen_info_map['base_b'].screen_id == 'id_b'
    assert (screen_dir / 'id_a.yml').read_bytes() == file_a_before
    assert (screen_dir / 'id_b.yml').read_bytes() == file_b_before


def test_new_base_screen_conflicts_with_other_base(work_dir: WorkDir) -> None:
    """新建 base 撞已有 base 的 id/name → False，已有画面不受影响。"""
    ctx, _screen_dir = _make_base_pair_ctx(work_dir)

    for new_id, new_name in (('id_b', 'new_screen'), ('id_new', 'base_b')):
        new_info = ScreenInfo({})  # 与 devtools 新建一致：old_screen_id 为空
        new_info.screen_id = new_id
        new_info.screen_name = new_name
        assert ctx.save_screen(new_info) is False

    assert ctx.screen_info_map['base_a'].screen_id == 'id_a'
    assert ctx.screen_info_map['base_b'].screen_id == 'id_b'
    assert 'new_screen' not in ctx.screen_info_map
    assert not ctx.save_screen(ScreenInfo(_screen('id_b', 'new_screen')))


def test_base_rename_success_regression(work_dir: WorkDir) -> None:
    """base 正常唯一改名仍成功：新文件写入、旧文件删除、内存更新。"""
    ctx, screen_dir = _make_base_pair_ctx(work_dir)
    edited = ctx.get_screen('base_a', copy=True)
    edited.screen_id = 'id_a2'
    edited.screen_name = 'base_a2'

    assert ctx.save_screen(edited) is True
    assert (screen_dir / 'id_a2.yml').exists()
    assert not (screen_dir / 'id_a.yml').exists()
    edited.screen_id = 'uncommitted'
    edited.screen_name = 'draft'
    assert ctx.get_screen('base_a2').screen_id == 'id_a2'
    assert ctx.get_screen('base_a2').screen_name == 'base_a2'
    assert ctx.screen_info_map['base_b'].screen_id == 'id_b'


def test_plugin_rename_target_file_occupied(work_dir: WorkDir) -> None:
    """插件画面改成 other（other.yml 已存在）→ False，两个 yml 内容都不变。"""
    tmp, screen_dir = work_dir
    _dump(screen_dir / 'global.yml', _screen('id_global', 'global_screen'))
    plugin_dir = tmp / 'plugin_screens'
    p_file = plugin_dir / 'p.yml'
    other_file = plugin_dir / 'other.yml'
    _dump(p_file, _screen('id_plugin', 'plugin_screen'))
    _dump(other_file, _screen('id_other', 'other_screen'))
    ctx = ScreenContext()
    ctx.set_extra_screen_source(lambda: [(plugin_dir, 'app')])
    assert ctx.reload(from_separated_files=True) is True

    p_before = p_file.read_bytes()
    other_before = other_file.read_bytes()
    edited = ctx.get_screen('plugin_screen', copy=True)
    edited.screen_id = 'other'  # 目标 other.yml 已被 id_other 使用
    assert ctx.save_screen(edited) is False

    assert p_file.read_bytes() == p_before
    assert other_file.read_bytes() == other_before
    assert ctx.screen_info_map['plugin_screen'].screen_id == 'id_plugin'
    assert ctx.screen_info_map['other_screen'].screen_id == 'id_other'
    assert ctx._extra_screen_ids == {'id_plugin', 'id_other'}


def test_base_new_screen_target_file_occupied(work_dir: WorkDir) -> None:
    """新建 base 时目标 yml 已存在（未被加载的孤儿文件）→ False，孤儿文件不变。"""
    ctx, screen_dir = _make_base_pair_ctx(work_dir)
    orphan = screen_dir / 'id_new.yml'
    _dump(orphan, _screen('id_other', 'orphan_screen'))
    orphan_before = orphan.read_bytes()

    new_info = ScreenInfo({'screen_id': 'id_new', 'screen_name': 'new_screen'})
    assert ctx.save_screen(new_info) is False

    assert orphan.read_bytes() == orphan_before
    assert 'new_screen' not in ctx.screen_info_map
    assert ctx.screen_info_map['base_a'].screen_id == 'id_a'


def test_merge_clicked_rejects_broken_source(work_dir: WorkDir) -> None:
    """更新按钮应报告重载失败，保留原缓存和选择状态。"""
    from one_dragon_qt.view.devtools.devtools_screen_manage_interface import (
        DevtoolsScreenManageInterface,
    )

    loader, directory = _make_base_pair_ctx(work_dir)
    loader.save()
    before = loader.merge_yml_file_path.read_bytes()
    (directory / 'bad.yml').write_text('- [', encoding='utf-8')
    ui = MagicMock()
    ui.ctx.screen_loader = loader
    DevtoolsScreenManageInterface._on_merge_clicked(ui)
    ui.show_info_bar.assert_called_once()
    ui._existed_yml_update.signal.emit.assert_not_called()
    assert loader.merge_yml_file_path.read_bytes() == before
    assert loader.get_screen('base_a').screen_id == 'id_a'
    assert not loader.delete_screen('id_a')
    assert not loader.save()
    assert loader.merge_yml_file_path.read_bytes() == before


def test_delete_uses_loaded_identity_only(work_dir: WorkDir) -> None:
    """草稿不能删除未登记分档，编辑中的新 ID 也不能指定另一个删除目标。"""
    from one_dragon_qt.view.devtools.devtools_screen_manage_interface import (
        DevtoolsScreenManageInterface,
    )

    loader, directory = _make_base_pair_ctx(work_dir)
    orphan = directory / 'orphan.yml'
    _dump(orphan, _screen('orphan', 'orphan'))
    assert not loader.delete_screen('orphan')
    assert not loader.merge_yml_file_path.exists()
    ui = MagicMock()
    ui.ctx.screen_loader = loader
    ui.chosen_screen = ScreenInfo({})
    ui.chosen_screen.screen_id = 'orphan'
    DevtoolsScreenManageInterface._on_delete_clicked(ui)
    assert orphan.exists()
    ui.chosen_screen = loader.get_screen('base_a', copy=True)
    ui.chosen_screen.screen_id = 'id_b'
    DevtoolsScreenManageInterface._on_delete_clicked(ui)
    assert (directory / 'id_b.yml').exists()
    assert not (directory / 'id_a.yml').exists()


@pytest.mark.parametrize('plugin', [True, False])
def test_rename_retries_after_old_file_unlock(work_dir: WorkDir, plugin: bool) -> None:
    """旧文件无法删除时保留原始身份，解除占用后重试应能从磁盘重建。"""
    if plugin:
        loader, directory, _, _ = _make_plugin_ctx(work_dir)
        old, name = directory / 'plugin_a.yml', 'plugin_a'
    else:
        loader, directory = _make_base_pair_ctx(work_dir)
        old, name = directory / 'id_a.yml', 'base_a'
    loader.save()
    before = loader.merge_yml_file_path.read_bytes()
    edit = loader.get_screen(name, copy=True)
    original = edit.screen_id
    edit.screen_id = 'z'
    old.chmod(stat.S_IREAD)
    try:
        assert not loader.save_screen(edit)
    finally:
        old.chmod(stat.S_IWRITE)
    assert edit.old_screen_id == loader.get_screen(name).screen_id == original
    assert loader.merge_yml_file_path.read_bytes() == before
    assert not (directory / 'z.yml').exists()
    assert loader.save_screen(edit)
    assert not old.exists()
    assert loader.reload(from_separated_files=True)
    assert loader.get_screen(name).screen_id == 'z'


@pytest.mark.parametrize('action', ['edit', 'delete', 'rename', 'create'])
def test_cache_write_failure_keeps_files_and_indexes(work_dir: WorkDir, action: str) -> None:
    """只读合并缓存不能留下半次编辑、删除、改名或新建。"""
    loader, directory = _make_base_pair_ctx(work_dir)
    loader.save()
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    edit = loader.get_screen('base_a', copy=True)
    edit.screen_name = 'changed'
    if action == 'rename':
        edit.screen_id = 'z'
    elif action == 'create':
        edit = ScreenInfo(_screen('z', 'new'))
    loader.merge_yml_file_path.chmod(stat.S_IREAD)
    try:
        result = loader.delete_screen('id_a') if action == 'delete' else loader.save_screen(edit)
        assert result is False
    finally:
        loader.merge_yml_file_path.chmod(stat.S_IWRITE)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    assert loader._id_2_screen['id_a'] is loader.get_screen('base_a')
    assert set(loader.screen_route_map) == {'base_a', 'base_b'}
    assert [s.screen_id for s in loader.screen_info_list] == ['id_a', 'id_b']


def test_memory_and_fallback_preserve_plugin_order(work_dir: WorkDir) -> None:
    """精准识别取第一个命中，插件顺序必须与磁盘加载一致。"""
    tmp, directory = work_dir
    plugin = tmp / 'screens'
    for i in range(12):
        _dump(plugin / f'{i:02}.yml', _screen(f'p{i}', f'P{i}'))
    loader = _make_ctx(directory, [(plugin, 'app')])
    assert loader.reload(from_separated_files=True)
    expected = [s.screen_id for s in loader.screen_info_list]
    assert loader.reload(from_memory=True)
    assert [s.screen_id for s in loader.screen_info_list] == expected
    loader.set_extra_screen_source(MagicMock(side_effect=OSError))
    assert loader.reload(from_separated_files=True)
    assert [s.screen_id for s in loader.screen_info_list] == expected


@pytest.mark.parametrize('plugin', [True, False])
def test_rename_does_not_replace_another_hardlink(work_dir: WorkDir, plugin: bool) -> None:
    """两个目录项可指向相同的物理文件，改名仍需拒绝占用目标。"""
    if plugin:
        loader, directory, _, _ = _make_plugin_ctx(work_dir)
        old, name = directory / 'plugin_a.yml', 'plugin_a'
    else:
        loader, directory = _make_base_pair_ctx(work_dir)
        old, name = directory / 'id_a.yml', 'base_a'
    target = directory / 'z.yml'
    target.hardlink_to(old)
    edit = loader.get_screen(name, copy=True)
    edit.screen_id = 'z'
    assert not loader.save_screen(edit)
    assert target.samefile(old)


def test_replaced_file_cannot_be_deleted_or_edited(work_dir: WorkDir) -> None:
    loader, directory = _make_base_pair_ctx(work_dir)
    path = directory / 'id_a.yml'
    _dump(path, _screen('different', 'replacement'))
    before = path.read_bytes()
    assert not loader.delete_screen('id_a')
    assert not loader.save_screen(loader.get_screen('base_a', copy=True))
    assert path.read_bytes() == before


def test_case_only_rename_survives_disk_reload(work_dir: WorkDir) -> None:
    loader, directory = _make_base_pair_ctx(work_dir)
    edit = loader.get_screen('base_a', copy=True)
    edit.screen_id = 'ID_A'
    assert loader.save_screen(edit)
    assert sorted(p.name for p in directory.glob('*.yml')) == ['ID_A.yml', '_od_merged.yml', 'id_b.yml']
    assert loader.reload(from_separated_files=True)
    assert loader.get_screen('base_a').screen_id == 'ID_A'
