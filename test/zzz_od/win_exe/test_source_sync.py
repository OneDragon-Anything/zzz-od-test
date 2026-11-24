"""集成启动器外部源码同步：各同步状态的处理和失败时的源码完好判断。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.envs.git_service import GitSyncStatus
from one_dragon.launcher.runtime_launcher_bootstrap.profile import SourceSyncError
from zzz_od.win_exe import source_sync


def _make_ctx(
    status: GitSyncStatus,
    first_run: bool = False,
    auto_update: bool = True,
    states: list[tuple[str, tuple] | None] | None = None,
) -> tuple[SimpleNamespace, Mock]:
    fetch = Mock(return_value=(status, 'msg'))
    state_iter = iter(states or [None, None])

    def head() -> str | None:
        state = next(state_iter)
        git_service.current_snapshot = None if state is None else state[1]
        return None if state is None else state[0]

    git_service = SimpleNamespace(
        is_initial_checkout_pending=lambda: first_run,
        fetch_latest_code=fetch,
        check_repo_exists=lambda: True,
        get_head_commit_id=head,
        get_uncommitted_changes_snapshot=lambda: git_service.current_snapshot,
        current_snapshot=None,
    )
    ctx = SimpleNamespace(
        env_config=SimpleNamespace(auto_update_code=auto_update, git_branch='main'),
        git_service=git_service,
    )
    return ctx, fetch


@pytest.mark.parametrize(('version', 'first_run', 'expected_tag'), [
    ('v1.2.3', True, 'v1.2.3'),
    ('v0.0.0', True, None),
    ('development', True, None),
    ('v1.2.3', False, None),
])
def test_only_first_release_run_passes_initial_tag(
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    first_run: bool,
    expected_tag: str | None,
) -> None:
    ctx, fetch = _make_ctx(GitSyncStatus.SUCCESS, first_run=first_run)
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    assert source_sync.sync_external_source(version) is True
    assert fetch.call_args.kwargs['initial_tag'] == expected_tag


@pytest.mark.parametrize('first_run', [False, True])
def test_auto_update_disabled_still_initializes_first_checkout(
    monkeypatch: pytest.MonkeyPatch,
    first_run: bool,
) -> None:
    ctx, fetch = _make_ctx(GitSyncStatus.UP_TO_DATE, first_run=first_run, auto_update=False)
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    assert source_sync.sync_external_source('v1.2.3') is False
    assert fetch.call_count == int(first_run)


@pytest.mark.parametrize('status', [
    GitSyncStatus.UP_TO_DATE,
    GitSyncStatus.RUNTIME_INCOMPATIBLE,
    GitSyncStatus.BUILTIN_TAG_UNAVAILABLE,
    GitSyncStatus.LOCAL_CHANGES,
    GitSyncStatus.REMOTE_UNAVAILABLE,
])
def test_safe_statuses_continue_with_current_source(
    monkeypatch: pytest.MonkeyPatch,
    status: GitSyncStatus,
) -> None:
    ctx, _fetch = _make_ctx(status)
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    assert source_sync.sync_external_source('v1.2.3') is False


def test_first_run_remote_unavailable_reports_intact_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _fetch = _make_ctx(GitSyncStatus.REMOTE_UNAVAILABLE, first_run=True)
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    with pytest.raises(SourceSyncError) as error:
        source_sync.sync_external_source('v1.2.3')
    assert error.value.source_intact
    assert error.value.target == 'v1.2.3'


def test_local_update_failure_with_unchanged_workspace_is_intact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    same = ('abc', ())
    ctx, _fetch = _make_ctx(GitSyncStatus.LOCAL_UPDATE_FAILED, states=[same, same])
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    with pytest.raises(SourceSyncError) as error:
        source_sync.sync_external_source('v1.2.3')
    assert error.value.source_intact
    assert error.value.target == 'main'


def test_local_update_failure_with_changed_workspace_may_be_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _fetch = _make_ctx(
        GitSyncStatus.LOCAL_UPDATE_FAILED,
        states=[('abc', ()), ('abc', (('src/a.py', 256, '', 0, 'x'),))],
    )
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    with pytest.raises(SourceSyncError) as error:
        source_sync.sync_external_source('v1.2.3')
    assert not error.value.source_intact


def test_unreadable_workspace_is_not_treated_as_intact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _fetch = _make_ctx(GitSyncStatus.FAILED, states=[None, None])
    monkeypatch.setattr(source_sync, 'OneDragonEnvContext', lambda: ctx)

    with pytest.raises(SourceSyncError) as error:
        source_sync.sync_external_source('v1.2.3')
    assert not error.value.source_intact
