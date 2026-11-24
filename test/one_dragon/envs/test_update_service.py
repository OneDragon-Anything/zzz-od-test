from pathlib import Path
from types import SimpleNamespace

import pytest

from one_dragon.envs.launcher_update_transaction import LauncherUpdateTransaction
from one_dragon.envs.update_service import UpdateService


def _create_service() -> UpdateService:
    project_config = SimpleNamespace(project_name='TestProject')
    env_config = SimpleNamespace(repo_config=SimpleNamespace())
    git_service = SimpleNamespace()
    return UpdateService(project_config, env_config, git_service)


def test_runtime_dir_rename_retries_after_releasing_handles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = LauncherUpdateTransaction()
    source = tmp_path / '.runtime'
    target = tmp_path / '.runtime.bak'
    source.mkdir()
    calls = {'rename': 0, 'released': 0}
    original_rename = Path.rename

    def rename_once(path: Path, destination: Path) -> Path:
        if path == source:
            calls['rename'] += 1
            if calls['rename'] == 1:
                raise OSError('directory is locked')
        return original_rename(path, destination)

    def release_handles() -> None:
        calls['released'] += 1

    monkeypatch.setattr(Path, 'rename', rename_once)
    monkeypatch.setattr(service, '_release_runtime_dir_handles', release_handles)
    monkeypatch.setattr(
        'one_dragon.envs.launcher_update_transaction.time.sleep',
        lambda _seconds: None,
    )

    service._rename_runtime_dir(source, target)

    assert calls == {'rename': 2, 'released': 1}
    assert target.is_dir()
    assert not source.exists()


def _prepare_runtime_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    work_dir = tmp_path / 'work'
    staging_dir = tmp_path / 'staging'
    work_dir.mkdir()
    (staging_dir / '.runtime' / 'builtin_src' / 'src').mkdir(parents=True)
    (staging_dir / '.runtime' / 'builtin_src' / 'manifest.json').write_text('{}', encoding='utf-8')
    (staging_dir / 'OneDragon-RuntimeLauncher.exe').write_bytes(b'new')
    (work_dir / 'OneDragon-RuntimeLauncher.exe').write_bytes(b'old')
    (work_dir / '.runtime').mkdir()
    (work_dir / '.runtime' / 'old.txt').write_text('old', encoding='utf-8')
    for module in ('update_service', 'launcher_update_transaction'):
        monkeypatch.setattr(
            f'one_dragon.envs.{module}.os_utils.get_work_dir',
            lambda: str(work_dir),
        )
    return work_dir, staging_dir


def test_apply_staged_runtime_launcher_keeps_backup_for_next_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work_dir, staging_dir = _prepare_runtime_dirs(tmp_path, monkeypatch)
    service = _create_service()

    service.apply_staged_launcher_update('runtime', staging_dir)

    assert (work_dir / 'OneDragon-RuntimeLauncher.exe').read_bytes() == b'new'
    assert (work_dir / '.runtime' / 'builtin_src' / 'manifest.json').is_file()
    assert (work_dir / '.runtime.bak' / 'old.txt').is_file()
    assert (work_dir / '.runtime.update.pending').read_text(encoding='utf-8') == 'runtime:cleanup'
    assert not staging_dir.exists()

    LauncherUpdateTransaction().restore_interrupted()

    assert not (work_dir / '.runtime.bak').exists()
    assert not (work_dir / 'OneDragon-RuntimeLauncher.bak.exe').exists()
    assert not (work_dir / '.runtime.update.pending').exists()


def test_apply_rolls_back_when_moving_new_runtime_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work_dir, staging_dir = _prepare_runtime_dirs(tmp_path, monkeypatch)
    service = _create_service()
    original_rename = Path.rename

    def fail_staged_runtime(path: Path, destination: Path) -> Path:
        if path == staging_dir / '.runtime':
            raise OSError('locked')
        return original_rename(path, destination)

    monkeypatch.setattr(Path, 'rename', fail_staged_runtime)

    with pytest.raises(OSError, match='locked'):
        service.apply_staged_launcher_update('runtime', staging_dir)

    assert (work_dir / 'OneDragon-RuntimeLauncher.exe').read_bytes() == b'old'
    assert (work_dir / '.runtime' / 'old.txt').is_file()
    assert not (work_dir / '.runtime.bak').exists()
    assert not (work_dir / '.runtime.update.pending').exists()


def test_old_runtime_launcher_package_without_builtin_source_is_rejected(tmp_path: Path) -> None:
    service = _create_service()
    staging_dir = tmp_path / 'staging'
    (staging_dir / '.runtime').mkdir(parents=True)
    (staging_dir / 'OneDragon-RuntimeLauncher.exe').write_bytes(b'exe')

    with pytest.raises(RuntimeError, match='版本过旧、缺少内置源码，不支持安装'):
        service.validate_staged_launcher('runtime', staging_dir)
