from __future__ import annotations

import inspect
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from one_dragon.envs.recovery_repair_service import (
    RecoveryRepairEvent,
    RecoveryRepairService,
    RecoveryRepairStage,
)
from one_dragon_qt.view.recovery_repair_interface import RecoveryRepairInterface

from one_dragon.base.web.common_downloader import CommonDownloaderParam
from one_dragon.envs.update_service import UpdateService
from one_dragon_qt.view.resource_management_interface import (
    ResourceManagementInterface,
)


def test_resource_management_interface_has_no_recovery_mode() -> None:
    parameters = inspect.signature(ResourceManagementInterface.__init__).parameters

    assert 'recovery_mode' not in parameters
    assert 'launcher_version' not in parameters
    assert 'recovery_adapter' not in parameters


@pytest.mark.parametrize('active', [False, True])
def test_recovery_interface_only_tracks_repair_task(active: bool) -> None:
    adapter = SimpleNamespace(is_active=lambda: active)
    interface = SimpleNamespace(recovery_adapter=adapter)

    assert RecoveryRepairInterface.has_recovery_active_task(interface) is active


def test_cancel_after_git_checkout_starts_still_applies_staged_launcher(
    tmp_path: Path,
) -> None:
    events: list[RecoveryRepairEvent] = []
    applied: list[Path] = []
    service: RecoveryRepairService
    staging_dir = tmp_path / 'staging'

    checkouts: list[tuple[str, bool]] = []

    class GitServiceStub:
        @staticmethod
        def get_version_tags_list() -> list[str]:
            return ['v1.2.3']

        @staticmethod
        def fetch_tag(_tag: str, progress_callback=None) -> str:
            return 'commit'

        @staticmethod
        def get_head_commit_id() -> str:
            return 'head'

        @staticmethod
        def checkout_commit(commit_id: str, force: bool) -> None:
            # 进入不可取消阶段后再请求取消，不能中断后续启动器替换
            service.cancel()
            checkouts.append((commit_id, force))

    class UpdateServiceStub:
        @staticmethod
        def check_launcher_asset(
            _launcher_type: str,
            _tag: str,
        ) -> dict[str, str]:
            return {'github': 'https://example.com/runtime.zip'}

        @staticmethod
        def get_launcher_staging_dir(_launcher_type: str, _tag: str) -> Path:
            return staging_dir

        @staticmethod
        def get_launcher_download_param(
            _launcher_type: str,
            _tag: str,
            staging: bool,
            download_urls: dict[str, str],
        ) -> CommonDownloaderParam:
            return CommonDownloaderParam(
                str(staging_dir),
                'runtime.zip',
                download_urls,
            )

        @staticmethod
        def validate_staged_launcher(_launcher_type: str, _staging_dir: Path) -> None:
            pass

        @staticmethod
        def ensure_launcher_replaceable(_launcher_type: str, _staging_dir: Path) -> None:
            pass

        @staticmethod
        def apply_staged_launcher_update(
            _launcher_type: str,
            selected_staging_dir: Path,
        ) -> None:
            applied.append(selected_staging_dir)

    service = RecoveryRepairService(
        SimpleNamespace(
            git_service=GitServiceStub(),
            update_service=UpdateServiceStub(),
        ),
        event_callback=events.append,
    )
    service._worker = threading.current_thread()
    service._target = 'stable'
    service._get_workspace_snapshot = lambda: ()
    service._download = lambda _param: None
    service._run()

    assert checkouts == [('commit', False)]
    assert applied == [staging_dir]
    assert any(event.stage is RecoveryRepairStage.SUCCEEDED for event in events)
    assert not any(event.stage is RecoveryRepairStage.CANCELLED for event in events)
    committing_events = [
        event for event in events if event.stage is RecoveryRepairStage.COMMITTING
    ]
    assert all(event.progress >= 0.8 for event in committing_events)


def test_unborn_head_recovery_overwrites_prebundled_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WithRuntime.zip 等尚无 HEAD 的目录，恢复重装应直接强制检出覆盖预置源码。"""
    import pygit2
    from test.one_dragon.envs.test_git_service import (
        GITHUB_REPOSITORY,
        create_repo_config,
    )

    from one_dragon.envs.git_service import GitService, GitSyncStatus

    source_path = tmp_path / 'remote'
    target_path = tmp_path / 'install'
    staging_dir = tmp_path / 'staging'
    target_path.mkdir()
    staging_dir.mkdir()

    source_repo = pygit2.init_repository(str(source_path), bare=True)
    blob_id = source_repo.create_blob(b'print("fixed")\n')
    tree_builder = source_repo.TreeBuilder()
    tree_builder.insert('entry.py', blob_id, pygit2.GIT_FILEMODE_BLOB)
    sig = pygit2.Signature('test', 'test@example.com')
    commit_id = source_repo.create_commit(
        'refs/heads/main', sig, sig, 'release', tree_builder.write(), [],
    )
    source_repo.create_tag(
        'v1.2.3', commit_id, pygit2.enums.ObjectType.COMMIT, sig, 'v1.2.3',
    )
    # 模拟 WithRuntime.zip 已有预置文件但尚未初始化 .git
    (target_path / 'entry.py').write_text('broken syntax ((\n', encoding='utf-8')

    env_config = SimpleNamespace(
        git_branch='main',
        git_remote='origin',
        repository_url=GITHUB_REPOSITORY.url,
        last_repository_url='',
        is_gh_proxy=False,
        gh_proxy_url='',
        is_personal_proxy=False,
        personal_proxy='',
    )
    git_service = GitService(
        env_config,
        create_repo_config(),
        repo_dir=str(target_path),
        check_runtime_manifest=False,
    )
    monkeypatch.setattr(git_service, 'get_version_tags_list', lambda: ['v1.2.3'])

    def fake_fetch_remote(_cb, _start, _end, tag_name):
        git_service._import_fetch_result(str(source_path), None, 0.0, 1.0, tag_name)
        return GitSyncStatus.SUCCESS, 'ok'

    monkeypatch.setattr(git_service, '_fetch_remote', fake_fetch_remote)

    applied: list[Path] = []
    events: list[RecoveryRepairEvent] = []
    update_service = SimpleNamespace(
        check_launcher_asset=lambda _t, _tag: {'github': 'https://example.com/r.zip'},
        get_launcher_staging_dir=lambda _t, _tag: staging_dir,
        get_launcher_download_param=lambda _t, _tag, staging, download_urls: CommonDownloaderParam(
            str(staging_dir), 'r.zip', download_urls,
        ),
        validate_staged_launcher=lambda _t, _dir: None,
        ensure_launcher_replaceable=lambda _t, _dir: None,
        apply_staged_launcher_update=lambda _t, selected: applied.append(selected),
    )
    service = RecoveryRepairService(
        SimpleNamespace(git_service=git_service, update_service=update_service),
        event_callback=events.append,
    )
    service._worker = threading.current_thread()
    service._target = 'stable'
    service._download = lambda _param: None
    service._run()

    assert not any(
        event.stage is RecoveryRepairStage.WAITING_FORCE_CONFIRM for event in events
    )
    assert any(event.stage is RecoveryRepairStage.SUCCEEDED for event in events)
    assert (target_path / 'entry.py').read_text(encoding='utf-8') == 'print("fixed")\n'
    assert applied == [staging_dir]


def test_cleanup_failure_keeps_new_launcher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from one_dragon.envs.launcher_update_transaction import LauncherUpdateTransaction

    work_dir = tmp_path / 'work'
    staging_dir = tmp_path / 'staging'
    work_dir.mkdir()
    (staging_dir / 'OneDragon-RuntimeLauncher.exe').parent.mkdir(parents=True)
    (staging_dir / 'OneDragon-RuntimeLauncher.exe').write_bytes(b'new')
    (staging_dir / '.runtime' / 'builtin_src' / 'src').mkdir(parents=True)
    (staging_dir / '.runtime' / 'builtin_src' / 'manifest.json').write_text(
        '{}',
        encoding='utf-8',
    )
    (work_dir / 'OneDragon-RuntimeLauncher.exe').write_bytes(b'old')
    (work_dir / '.runtime').mkdir()
    monkeypatch.setattr(
        'one_dragon.envs.update_service.os_utils.get_work_dir',
        lambda: work_dir,
    )
    monkeypatch.setattr(
        'one_dragon.envs.launcher_update_transaction.os_utils.get_work_dir',
        lambda: work_dir,
    )

    service = UpdateService.__new__(UpdateService)
    service._launcher_transaction = LauncherUpdateTransaction()

    def fail_cleanup(_launcher_type: str, success: bool) -> None:
        assert success is True
        raise OSError('cleanup failed')

    service._launcher_transaction._finish = fail_cleanup

    with pytest.raises(OSError, match='cleanup failed'):
        service.apply_staged_launcher_update('runtime', staging_dir)

    assert (work_dir / 'OneDragon-RuntimeLauncher.exe').read_bytes() == b'new'
    assert (work_dir / '.runtime.bak').is_dir()
    assert (work_dir / '.runtime.update.pending').read_text(
        encoding='utf-8'
    ) == 'runtime:cleanup'


def test_validate_staged_runtime_launcher_is_public(tmp_path: Path) -> None:
    service = UpdateService.__new__(UpdateService)
    staging_dir = tmp_path / 'staging'
    executable = staging_dir / 'OneDragon-RuntimeLauncher.exe'
    builtin_root = staging_dir / '.runtime' / 'builtin_src'
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b'executable')
    (builtin_root / 'src').mkdir(parents=True)
    manifest = builtin_root / 'manifest.json'
    manifest.write_text('{}', encoding='utf-8')

    service.validate_staged_launcher('runtime', staging_dir)
    manifest.unlink()

    with pytest.raises(RuntimeError, match='缺少内置源码清单'):
        service.validate_staged_launcher('runtime', staging_dir)
