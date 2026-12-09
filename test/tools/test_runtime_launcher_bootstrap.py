# ruff: noqa: E402

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

import one_dragon

PROJECT_ROOT = Path(one_dragon.__file__).resolve().parents[2]
DEPLOY_DIR = PROJECT_ROOT / 'deploy'
SRC_DIR = PROJECT_ROOT / 'src'
CI_TOOLS_DIR = PROJECT_ROOT / 'tools' / 'ci'
for path in (DEPLOY_DIR, SRC_DIR, CI_TOOLS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from generate_builtin_source import generate_builtin_source
from one_dragon.launcher.runtime_launcher_bootstrap.launcher import (
    LauncherOptions,
    RuntimeLauncherSupervisor,
    RuntimePaths,
    _parse_args,
)
from one_dragon.launcher.runtime_launcher_bootstrap.profile import (
    RuntimeLauncherProfile,
)
from prepare_release_assets import _validate_runtime_launcher_dir
from zzz_od.win_exe.runtime_launcher_profile import ZRuntimeLauncherProfile


class StubRuntimeLauncherProfile(RuntimeLauncherProfile):
    """测试使用的项目配置。"""

    def __init__(
        self,
        external_files: tuple[str, ...] = ('project/runtime_entry.py',),
        builtin_files: tuple[str, ...] = ('project/recovery_entry.py',),
    ) -> None:
        self._external_files: tuple[str, ...] = external_files
        self._builtin_files: tuple[str, ...] = builtin_files

    @property
    def application_name(self) -> str:
        return '测试应用启动器'

    @property
    def runtime_entry_module(self) -> str:
        return 'project.runtime_entry'

    @property
    def recovery_entry_module(self) -> str:
        return 'project.recovery_entry'

    @property
    def required_external_files(self) -> tuple[str, ...]:
        return self._external_files

    @property
    def required_builtin_files(self) -> tuple[str, ...]:
        return self._builtin_files


def _make_paths(root: Path) -> RuntimePaths:
    builtin_root = root / '.runtime' / 'builtin_src'
    return RuntimePaths(
        install_root=root,
        external_src=root / 'src',
        builtin_src=builtin_root / 'src',
        builtin_manifest=builtin_root / 'manifest.json',
        failure_log=root / '.log' / 'runtime_launcher_startup_error.log',
    )


def test_bootstrap_is_nested_under_launcher_and_has_no_project_dependency() -> None:
    old_package = SRC_DIR / 'one_dragon' / 'runtime_launcher_bootstrap'
    package = SRC_DIR / 'one_dragon' / 'launcher' / 'runtime_launcher_bootstrap'

    assert not list(old_package.glob('*.py'))
    assert (package / 'launcher.py').is_file()
    source = '\n'.join(
        path.read_text(encoding='utf-8')
        for path in sorted(package.glob('*.py'))
    )
    assert 'zzz_od' not in source
    assert '绝区零' not in source


def test_runtime_launcher_profile_is_abstract() -> None:
    with pytest.raises(TypeError):
        RuntimeLauncherProfile()


def test_project_profile_owns_runtime_entries_and_required_files() -> None:
    profile = ZRuntimeLauncherProfile()

    assert profile.runtime_entry_module == 'zzz_od.win_exe.runtime_launcher'
    assert profile.recovery_entry_module == 'zzz_od.win_exe.recovery_app'
    assert 'zzz_od/gui/app.py' in profile.required_external_files
    assert 'zzz_od/win_exe/recovery_app.py' in profile.required_builtin_files
    assert 'zzz_od/win_exe/source_sync.py' in profile.required_external_files
    assert profile.frozen_module_trees == (
        'one_dragon.launcher.runtime_launcher_bootstrap',
        'one_dragon.launcher.launch_options',
        'one_dragon.version',
        'zzz_od.win_exe.runtime_launcher_bootstrap',
        'zzz_od.win_exe.runtime_launcher_profile',
    )


def test_project_profile_import_does_not_load_business_modules() -> None:
    """profile 进入冻结白名单，顶层只能依赖标准库和启动内核。"""
    import subprocess

    code = (
        'import sys\n'
        'import zzz_od.win_exe.runtime_launcher_bootstrap\n'
        'loaded = sorted(n for n in sys.modules '
        "if n.split('.')[0] in ('one_dragon', 'one_dragon_qt', 'zzz_od', 'onnxocr'))\n"
        'print(chr(10).join(loaded))\n'
    )
    result = subprocess.run(
        [sys.executable, '-c', code],
        cwd=SRC_DIR,
        capture_output=True,
        text=True,
        check=True,
    )
    profile = ZRuntimeLauncherProfile()
    loaded = result.stdout.split()
    outside = [
        name for name in loaded
        if not any(
            name == tree or name.startswith(f'{tree}.') or tree.startswith(f'{name}.')
            for tree in profile.frozen_module_trees
        )
    ]
    assert outside == []


def test_activate_source_updates_all_entry_parent_packages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = _make_paths(tmp_path)
    profile = ZRuntimeLauncherProfile()
    package_names = (
        'one_dragon',
        'one_dragon.launcher',
        'zzz_od',
        'zzz_od.win_exe',
    )
    frozen_root = tmp_path / 'frozen'
    packages: dict[str, ModuleType] = {}
    for package_name in package_names:
        selected_package_root = paths.external_src / Path(*package_name.split('.'))
        selected_package_root.mkdir(parents=True, exist_ok=True)
        package = ModuleType(package_name)
        package.__path__ = [str(frozen_root / Path(*package_name.split('.')))]
        packages[package_name] = package
        monkeypatch.setitem(sys.modules, package_name, package)
    runtime_entry = paths.external_src / 'zzz_od' / 'win_exe' / 'runtime_launcher.py'
    runtime_entry.write_text("SOURCE = 'external'\n", encoding='utf-8')
    monkeypatch.delitem(sys.modules, profile.runtime_entry_module, raising=False)
    supervisor = RuntimeLauncherSupervisor(paths, 'v1.2.3', profile)

    supervisor._activate_source(paths.external_src, 'external')

    for package_name, package in packages.items():
        expected_root = paths.external_src / Path(*package_name.split('.'))
        assert package.__path__[0] == str(frozen_root / Path(*package_name.split('.')))
        assert Path(package.__path__[-1]).resolve() == expected_root.resolve()
    runtime_module = importlib.import_module(profile.runtime_entry_module)
    assert runtime_module.SOURCE == 'external'
    sys.modules.pop(profile.runtime_entry_module, None)


def test_external_validation_uses_project_profile(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    profile = StubRuntimeLauncherProfile()
    required_file = paths.external_src / profile.required_external_files[0]
    required_file.parent.mkdir(parents=True)
    required_file.write_text('entry\n', encoding='utf-8')
    supervisor = RuntimeLauncherSupervisor(paths, 'v1.2.3', profile)

    supervisor._validate_external_source()
    required_file.unlink()

    with pytest.raises(FileNotFoundError, match='project/runtime_entry.py'):
        supervisor._validate_external_source()


def test_builtin_manifest_uses_project_profile(tmp_path: Path) -> None:
    source_root = tmp_path / 'source'
    output_root = tmp_path / 'install' / '.runtime' / 'builtin_src'
    profile = StubRuntimeLauncherProfile()
    required_file = source_root / profile.required_builtin_files[0]
    required_file.parent.mkdir(parents=True)
    required_file.write_text('entry\n', encoding='utf-8')

    manifest_path = generate_builtin_source(
        source_root,
        output_root,
        'v1.2.3',
        profile=profile,
    )
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    paths = _make_paths(tmp_path / 'install')
    supervisor = RuntimeLauncherSupervisor(paths, 'v1.2.3', profile)

    assert manifest['required_files'] == list(profile.required_builtin_files)
    supervisor._validate_builtin_source()


def test_release_validation_uses_project_profile(tmp_path: Path) -> None:
    runtime_root = tmp_path / 'runtime-launcher'
    profile = StubRuntimeLauncherProfile()
    executable = runtime_root / 'OneDragon-RuntimeLauncher.exe'
    manifest = runtime_root / '.runtime' / 'builtin_src' / 'manifest.json'
    external_file = runtime_root / 'src' / profile.required_external_files[0]
    builtin_file = (
        runtime_root
        / '.runtime'
        / 'builtin_src'
        / 'src'
        / profile.required_builtin_files[0]
    )
    for path in (executable, external_file, builtin_file):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'content')
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps({'release_version': 'v1.2.3'}),
        encoding='utf-8',
    )

    _validate_runtime_launcher_dir(runtime_root, 'v1.2.3', profile)
    builtin_file.unlink()

    with pytest.raises(SystemExit, match='build is incomplete'):
        _validate_runtime_launcher_dir(runtime_root, 'v1.2.3', profile)


def test_exit_after_ready_reports_runtime_failure_without_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[tuple[str, str]] = []
    recoveries: list[str] = []
    supervisor = RuntimeLauncherSupervisor.__new__(RuntimeLauncherSupervisor)
    supervisor.paths = RuntimePaths(
        install_root=tmp_path,
        external_src=tmp_path / 'src',
        builtin_src=tmp_path / 'builtin' / 'src',
        builtin_manifest=tmp_path / 'builtin' / 'manifest.json',
        failure_log=tmp_path / 'error.log',
    )
    supervisor.version = 'v1.2.3'
    supervisor.profile = StubRuntimeLauncherProfile()
    supervisor.ready = False
    supervisor._show_fatal_error = lambda title, detail: shown.append((title, detail))
    supervisor._start_recovery_process = lambda detail: recoveries.append(detail) or 7

    class EntryStub:
        @staticmethod
        def run_onedragon(_args: list[str], on_ready) -> int:
            on_ready()
            raise SystemExit(3)

    monkeypatch.setattr(
        'one_dragon.launcher.runtime_launcher_bootstrap.launcher.importlib.import_module',
        lambda _name: EntryStub,
    )
    monkeypatch.setattr(supervisor, '_validate_external_source', lambda: None)
    monkeypatch.setattr(supervisor, '_activate_source', lambda *_args: None)
    monkeypatch.setattr(supervisor.profile, 'sync_source', lambda _version: False)

    result = supervisor.run_normal(
        LauncherOptions(
            show_version=False,
            onedragon=True,
            recovery=False,
            launch_args=('--instance', '1'),
        )
    )

    assert result == 3
    assert recoveries == []
    assert shown == []


def test_runtime_launcher_spec_uses_project_bootstrap_without_json() -> None:
    spec = (DEPLOY_DIR / 'OneDragon-RuntimeLauncher.spec').read_text(
        encoding='utf-8'
    )
    build_config = (DEPLOY_DIR / 'runtime_launcher_build.py').read_text(
        encoding='utf-8'
    )

    assert "'zzz_od' / 'win_exe' / 'runtime_launcher_bootstrap.py'" in build_config
    assert 'load_runtime_launcher_build' in spec
    assert 'project_profile.frozen_module_trees' in spec
    assert 'excludes=excludes' in spec
    assert 'analysis.pure' in spec
    assert 'runtime_launcher_profile.json' not in spec
    assert "'one_dragon' / 'runtime_launcher_bootstrap'" not in spec


def test_parse_args_matches_exe_launcher_options() -> None:
    """集成启动器与 exe 启动器共用一条龙参数，包括休眠、睡眠和电源参数互斥。"""
    options = _parse_args(['-o', '-c', '-i', '1,2', '--hibernate'])
    assert options is not None
    assert options.onedragon
    assert options.launch_args == ('--instance', '1,2', '--close-game', '--hibernate')

    options = _parse_args(['-o', '--sleep'])
    assert options is not None
    assert options.launch_args == ('--sleep',)

    options = _parse_args(['-o', '-s'])
    assert options is not None
    assert options.launch_args == ('--shutdown', '60')

    with pytest.raises(SystemExit):
        _parse_args(['-o', '-s', '30', '--sleep'])


def test_parse_args_rejects_onedragon_only_arguments_without_onedragon(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _parse_args(['--sleep']) is None
    assert '--onedragon' in capsys.readouterr().out


def test_parse_args_keeps_recovery_hidden(capsys: pytest.CaptureFixture[str]) -> None:
    options = _parse_args(['--runtime-recovery'])
    assert options is not None
    assert options.recovery
    with pytest.raises(SystemExit):
        _parse_args(['--help'])
    assert '--runtime-recovery' not in capsys.readouterr().out


def test_interrupted_update_is_restored_once_after_activation_before_sync(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """一条龙模式同样在激活源码后、同步和导入业务入口前处理中断的替换事务。"""
    paths = _make_paths(tmp_path)
    supervisor = RuntimeLauncherSupervisor(paths, 'v1.2.3', StubRuntimeLauncherProfile())
    calls: list[str] = []

    class EntryStub:
        @staticmethod
        def run_onedragon(_args: list[str], on_ready) -> int:
            on_ready()
            return 0

    monkeypatch.setattr(supervisor, '_validate_external_source', lambda: None)
    monkeypatch.setattr(supervisor, '_activate_source', lambda *_args: calls.append('activate'))
    monkeypatch.setattr(
        supervisor, '_restore_interrupted_update', lambda: calls.append('restore'),
    )
    monkeypatch.setattr(
        supervisor.profile, 'sync_source', lambda _version: calls.append('sync') or False,
    )
    monkeypatch.setattr(
        'one_dragon.launcher.runtime_launcher_bootstrap.launcher.importlib.import_module',
        lambda _name: calls.append('entry') or EntryStub,
    )

    result = supervisor.run_normal(
        LauncherOptions(show_version=False, onedragon=True, recovery=False)
    )

    assert result == 0
    assert calls == ['activate', 'restore', 'sync', 'entry']


def _run_with_sync_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    error: Exception,
    entry_valid: bool = True,
) -> tuple[int, list[str], RuntimeLauncherSupervisor]:
    import os

    from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout

    paths = _make_paths(tmp_path)
    supervisor = RuntimeLauncherSupervisor(paths, 'v1.2.3', StubRuntimeLauncherProfile())
    calls: list[str] = []

    class EntryStub:
        @staticmethod
        def run_onedragon(_args: list[str], on_ready) -> int:
            calls.append(os.environ.get(runtime_layout.SOURCE_SYNC_FAILURE_ENV, ''))
            on_ready()
            return 0

    def validate() -> None:
        if not entry_valid and 'sync' in calls:
            raise FileNotFoundError('外部源码入口不完整')

    def sync(_version: str) -> bool:
        calls.append('sync')
        raise error

    monkeypatch.setenv(runtime_layout.SOURCE_SYNC_FAILURE_ENV, 'stale')
    monkeypatch.setattr(supervisor, '_validate_external_source', validate)
    monkeypatch.setattr(supervisor, '_activate_source', lambda *_args: None)
    monkeypatch.setattr(supervisor, '_restore_interrupted_update', lambda: None)
    monkeypatch.setattr(supervisor.profile, 'sync_source', sync)
    monkeypatch.setattr(
        supervisor, '_start_recovery_process', lambda _info: calls.append('recovery') or 1,
    )
    monkeypatch.setattr(
        'one_dragon.launcher.runtime_launcher_bootstrap.launcher.importlib.import_module',
        lambda _name: EntryStub,
    )
    result = supervisor.run_normal(
        LauncherOptions(show_version=False, onedragon=True, recovery=False)
    )
    return result, calls, supervisor


def test_sync_failure_with_intact_source_continues_and_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from one_dragon.launcher.runtime_launcher_bootstrap.profile import SourceSyncError

    result, calls, _supervisor = _run_with_sync_error(
        monkeypatch,
        tmp_path,
        SourceSyncError('暂时无法获取更新\n详细', stage='检查代码更新', target='main', source_intact=True),
    )

    assert result == 0
    assert calls[0] == 'sync'
    assert json.loads(calls[1]) == {
        'stage': '检查代码更新',
        'reason': '暂时无法获取更新',
        'target': 'main',
    }


def test_sync_failure_that_may_change_source_enters_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from one_dragon.launcher.runtime_launcher_bootstrap.profile import SourceSyncError

    result, calls, _supervisor = _run_with_sync_error(
        monkeypatch, tmp_path, SourceSyncError('本地更新失败', target='main'),
    )

    assert result == 1
    assert calls == ['sync', 'recovery']


def test_unknown_sync_exception_enters_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    result, calls, _supervisor = _run_with_sync_error(
        monkeypatch, tmp_path, ImportError('broken source'),
    )

    assert result == 1
    assert calls == ['sync', 'recovery']


def test_sync_failure_with_broken_entry_enters_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from one_dragon.launcher.runtime_launcher_bootstrap.profile import SourceSyncError

    result, calls, _supervisor = _run_with_sync_error(
        monkeypatch,
        tmp_path,
        SourceSyncError('暂时无法获取更新', source_intact=True),
        entry_valid=False,
    )

    assert result == 1
    assert calls == ['sync', 'recovery']


def test_clear_source_modules_removes_parent_attr_and_namespace_pkg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """源码更新清模块时，同时移除父包上的旧子模块属性与命名空间包。"""
    source_root = tmp_path / 'src'
    parent_pkg = ModuleType('_test_frozen_pkg')
    child_mod = ModuleType('_test_frozen_pkg.child')
    child_mod.__file__ = str(source_root / '_test_frozen_pkg' / 'child.py')
    parent_pkg.child = child_mod  # type: ignore[attr-defined]
    ns_pkg = ModuleType('_test_ns_pkg')
    ns_pkg.__path__ = [str(source_root / '_test_ns_pkg')]

    monkeypatch.setitem(sys.modules, '_test_frozen_pkg', parent_pkg)
    pre_modules = set(sys.modules)
    monkeypatch.setitem(sys.modules, '_test_frozen_pkg.child', child_mod)
    monkeypatch.setitem(sys.modules, '_test_ns_pkg', ns_pkg)

    RuntimeLauncherSupervisor._clear_source_modules(pre_modules, source_root)

    assert '_test_frozen_pkg.child' not in sys.modules
    assert '_test_ns_pkg' not in sys.modules
    assert not hasattr(parent_pkg, 'child')


def test_recovery_and_restart_spawn_with_clean_pyinstaller_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """拉起恢复进程和重启应用都应重置 PyInstaller 环境并清除旧源码环境变量。"""
    from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout
    from one_dragon.utils import app_utils, runtime_source

    monkeypatch.setenv(runtime_layout.SOURCE_ROOT_ENV, 'old_src')
    monkeypatch.setenv(runtime_layout.RUNTIME_MODE_ENV, 'recovery')
    monkeypatch.setenv(runtime_layout.SOURCE_SYNC_FAILURE_ENV, '{}')

    captured_envs: list[dict[str, str]] = []

    def fake_popen(_cmd, **kwargs):
        captured_envs.append(kwargs['env'])
        return None

    monkeypatch.setattr(
        'one_dragon.launcher.runtime_launcher_bootstrap.launcher.subprocess.Popen',
        fake_popen,
    )
    monkeypatch.setattr(runtime_source.subprocess, 'Popen', fake_popen)
    monkeypatch.setattr(app_utils.subprocess, 'Popen', fake_popen)

    supervisor = RuntimeLauncherSupervisor(
        _make_paths(tmp_path), 'v1.2.3', StubRuntimeLauncherProfile(),
    )
    supervisor._start_recovery_process('err')
    runtime_source.start_recovery_mode()
    app_utils.start_one_dragon(restart=False)

    assert len(captured_envs) == 3
    for env in captured_envs:
        assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
        assert runtime_layout.SOURCE_ROOT_ENV not in env
        assert runtime_layout.RUNTIME_MODE_ENV not in env
        assert runtime_layout.SOURCE_SYNC_FAILURE_ENV not in env
