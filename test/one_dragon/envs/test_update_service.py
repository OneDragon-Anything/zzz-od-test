from pathlib import Path
from types import SimpleNamespace

import pytest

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
    service = _create_service()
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
    monkeypatch.setattr('one_dragon.envs.update_service.time.sleep', lambda _seconds: None)

    service._rename_runtime_dir(source, target)

    assert calls == {'rename': 2, 'released': 1}
    assert target.is_dir()
    assert not source.exists()


@pytest.mark.parametrize('supported', [False, True])
def test_launcher_capability_controls_update_check_and_backup_recovery(monkeypatch, tmp_path, supported):
    from unittest.mock import Mock

    service = _create_service()
    monkeypatch.setattr(service, 'supports_launcher_updates', supported)
    check = Mock(return_value=('v1.0.0', 'v2.0.0', 'v2.0.0'))
    monkeypatch.setattr(service, 'get_launcher_version_info', check)
    monkeypatch.setattr('one_dragon.envs.update_service.detect_running_launcher_type', lambda: 'launcher')
    monkeypatch.setattr('one_dragon.envs.update_service.os_utils.get_work_dir', lambda: str(tmp_path))
    backup = tmp_path / 'OneDragon-Launcher.bak.exe'
    launcher = tmp_path / service.get_launcher_exe_name('launcher')
    backup.write_bytes(b'windows launcher backup')

    assert service.is_launcher_update_available() is supported
    assert check.call_count == int(supported)
    service.restore_interrupted_launcher_update()
    assert (launcher if supported else backup).read_bytes() == b'windows launcher backup'
    assert not (backup if supported else launcher).exists()
