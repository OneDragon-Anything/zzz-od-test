"""启动器替换事务的启动期恢复和预检。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from one_dragon.envs.launcher_update_transaction import LauncherUpdateTransaction
from one_dragon.launcher.runtime_launcher_bootstrap.runtime_layout import (
    RUNTIME_DIR,
    RUNTIME_DIR_BACKUP,
    RUNTIME_LAUNCHER_BACKUP,
    RUNTIME_LAUNCHER_EXE,
    RUNTIME_UPDATE_MARKER,
)

from one_dragon.envs import launcher_update_transaction as module


@pytest.fixture
def work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(module.os_utils, 'get_work_dir', lambda: str(tmp_path))
    return tmp_path


def _install_current(work_dir: Path) -> None:
    (work_dir / RUNTIME_LAUNCHER_EXE).write_bytes(b'new')
    (work_dir / RUNTIME_DIR).mkdir()
    (work_dir / RUNTIME_DIR / 'current.txt').write_text('new')


def _install_backup(work_dir: Path) -> None:
    (work_dir / RUNTIME_LAUNCHER_BACKUP).write_bytes(b'old')
    (work_dir / RUNTIME_DIR_BACKUP).mkdir()
    (work_dir / RUNTIME_DIR_BACKUP / 'old.txt').write_text('old')


def test_unmarked_backup_is_removed_when_current_launcher_is_valid(work_dir: Path) -> None:
    _install_current(work_dir)
    _install_backup(work_dir)

    LauncherUpdateTransaction().restore_interrupted()

    assert not (work_dir / RUNTIME_LAUNCHER_BACKUP).exists()
    assert not (work_dir / RUNTIME_DIR_BACKUP).exists()
    assert (work_dir / RUNTIME_LAUNCHER_EXE).read_bytes() == b'new'
    assert (work_dir / RUNTIME_DIR / 'current.txt').is_file()


def test_unmarked_backup_is_kept_when_current_launcher_is_incomplete(work_dir: Path) -> None:
    _install_backup(work_dir)

    LauncherUpdateTransaction().restore_interrupted()

    assert (work_dir / RUNTIME_LAUNCHER_BACKUP).exists()
    assert (work_dir / RUNTIME_DIR_BACKUP).exists()


def test_rollback_marker_restores_old_launcher(work_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (work_dir / RUNTIME_DIR).mkdir()
    (work_dir / RUNTIME_DIR / 'half.txt').write_text('half')
    _install_backup(work_dir)
    (work_dir / RUNTIME_UPDATE_MARKER).write_text('runtime:rollback')
    monkeypatch.setattr(sys, 'frozen', False, raising=False)

    LauncherUpdateTransaction().restore_interrupted()

    assert (work_dir / RUNTIME_LAUNCHER_EXE).read_bytes() == b'old'
    assert (work_dir / RUNTIME_DIR / 'old.txt').is_file()
    assert not (work_dir / RUNTIME_UPDATE_MARKER).exists()


def test_rollback_marker_never_deletes_runtime_in_use(
    work_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新启动器已就位并正在运行时，rollback 标记按清理处理。"""
    _install_current(work_dir)
    _install_backup(work_dir)
    (work_dir / RUNTIME_UPDATE_MARKER).write_text('runtime:rollback')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(work_dir / RUNTIME_DIR), raising=False)

    LauncherUpdateTransaction().restore_interrupted()

    assert (work_dir / RUNTIME_LAUNCHER_EXE).read_bytes() == b'new'
    assert (work_dir / RUNTIME_DIR / 'current.txt').is_file()
    assert not (work_dir / RUNTIME_LAUNCHER_BACKUP).exists()
    assert not (work_dir / RUNTIME_DIR_BACKUP).exists()
    assert not (work_dir / RUNTIME_UPDATE_MARKER).exists()


def test_ensure_replaceable_clears_legacy_backup(work_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    _install_current(work_dir)
    _install_backup(work_dir)
    staging = work_dir / 'staging'
    staging.mkdir()

    LauncherUpdateTransaction().ensure_replaceable('runtime', staging)

    assert not (work_dir / RUNTIME_LAUNCHER_BACKUP).exists()


def test_ensure_replaceable_fails_when_backup_cannot_be_confirmed(work_dir: Path) -> None:
    _install_backup(work_dir)
    staging = work_dir / 'staging'
    staging.mkdir()

    with pytest.raises(RuntimeError):
        LauncherUpdateTransaction().ensure_replaceable('runtime', staging)


def test_ensure_replaceable_rejects_cross_volume_staging(
    work_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_current(work_dir)
    staging = work_dir / 'staging'
    staging.mkdir()
    real_stat = module.os.stat

    def fake_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if Path(path) == staging:
            return type('S', (), {'st_dev': result.st_dev + 1})()
        return result

    monkeypatch.setattr(module.os, 'stat', fake_stat)

    with pytest.raises(RuntimeError):
        LauncherUpdateTransaction().ensure_replaceable('runtime', staging)


def test_cleanup_backup_retries_on_permission_error(
    work_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启后旧进程短暂占用备份文件时，清理应短重试并成功删除。"""
    _install_current(work_dir)
    _install_backup(work_dir)
    (work_dir / RUNTIME_UPDATE_MARKER).write_text('runtime:cleanup', encoding='utf-8')
    attempts = {'unlink': 0, 'rmtree': 0}
    real_unlink = Path.unlink
    real_rmtree = module.shutil.rmtree

    def flaky_unlink(self: Path, *args, **kwargs) -> None:
        if self.name == RUNTIME_LAUNCHER_BACKUP:
            attempts['unlink'] += 1
            if attempts['unlink'] == 1:
                raise PermissionError('locked by exiting process')
        real_unlink(self, *args, **kwargs)

    def flaky_rmtree(path, *args, **kwargs) -> None:
        if Path(path).name == RUNTIME_DIR_BACKUP:
            attempts['rmtree'] += 1
            if attempts['rmtree'] == 1:
                raise PermissionError('locked by exiting process')
        real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', flaky_unlink)
    monkeypatch.setattr(module.shutil, 'rmtree', flaky_rmtree)
    monkeypatch.setattr(module.time, 'sleep', lambda _s: None)

    LauncherUpdateTransaction().restore_interrupted()

    assert attempts == {'unlink': 2, 'rmtree': 2}
    assert not (work_dir / RUNTIME_LAUNCHER_BACKUP).exists()
    assert not (work_dir / RUNTIME_DIR_BACKUP).exists()
    assert not (work_dir / RUNTIME_UPDATE_MARKER).exists()
