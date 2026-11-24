"""GitService 按版本标签拉取与检出的原语。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pygit2
import pytest

from one_dragon.envs.git_service import GitService, GitSyncStatus, GitTagError
from test.one_dragon.envs.test_git_service import GITHUB_REPOSITORY, create_repo_config


def _create_source(path: Path) -> pygit2.Oid:
    source_repo = pygit2.init_repository(str(path), bare=True)
    blob_id = source_repo.create_blob(b'release\n')
    tree_builder = source_repo.TreeBuilder()
    tree_builder.insert('README.md', blob_id, pygit2.GIT_FILEMODE_BLOB)
    signature = pygit2.Signature('test', 'test@example.com')
    commit_id = source_repo.create_commit(
        'refs/heads/main', signature, signature, 'release', tree_builder.write(), [],
    )
    source_repo.create_tag(
        'v1.0.0', commit_id, pygit2.enums.ObjectType.COMMIT, signature, 'v1.0.0',
    )
    return commit_id


@pytest.fixture
def services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[GitService, Path, pygit2.Oid]:
    source_path = tmp_path / 'source'
    target_path = tmp_path / 'target'
    target_path.mkdir()
    commit_id = _create_source(source_path)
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
    service = GitService(env_config, create_repo_config(), repo_dir=str(target_path))

    def fake_fetch_remote(progress_callback, stage_start, stage_end, tag_name):
        del progress_callback, stage_start, stage_end
        service._import_fetch_result(str(source_path), None, 0.0, 1.0, tag_name)
        return GitSyncStatus.SUCCESS, 'ok'

    monkeypatch.setattr(service, '_fetch_remote', fake_fetch_remote)
    return service, target_path, commit_id


def test_fetch_tag_initializes_repo_and_keeps_worktree(
    services: tuple[GitService, Path, pygit2.Oid],
) -> None:
    service, target_path, commit_id = services
    (target_path / 'README.md').write_text('local\n', encoding='utf-8')

    assert service.fetch_tag('v1.0.0') == str(commit_id)
    assert (target_path / 'README.md').read_text(encoding='utf-8') == 'local\n'
    repo = pygit2.Repository(str(target_path))
    assert 'refs/remotes/origin/main' not in repo.references
    assert repo.head_is_unborn


def test_checkout_commit_detaches_head_at_tag_commit(
    services: tuple[GitService, Path, pygit2.Oid],
) -> None:
    service, target_path, commit_id = services
    commit = service.fetch_tag('v1.0.0')

    service.checkout_commit(commit, force=False)

    repo = pygit2.Repository(str(target_path))
    assert repo.head_is_detached
    assert repo.head.target == commit_id
    assert (target_path / 'README.md').read_text(encoding='utf-8') == 'release\n'


def test_checkout_commit_without_force_keeps_conflicting_file(
    services: tuple[GitService, Path, pygit2.Oid],
) -> None:
    service, target_path, _commit_id = services
    commit = service.fetch_tag('v1.0.0')
    (target_path / 'README.md').write_text('local\n', encoding='utf-8')

    with pytest.raises(GitTagError):
        service.checkout_commit(commit, force=False)
    assert (target_path / 'README.md').read_text(encoding='utf-8') == 'local\n'

    service.checkout_commit(commit, force=True)
    assert (target_path / 'README.md').read_text(encoding='utf-8') == 'release\n'


def test_fetch_tag_reports_missing_tag(
    services: tuple[GitService, Path, pygit2.Oid],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _target_path, _commit_id = services
    monkeypatch.setattr(
        service,
        '_fetch_remote',
        lambda *_args: (GitSyncStatus.REMOTE_UNAVAILABLE, '暂时无法获取更新'),
    )

    with pytest.raises(GitTagError) as error:
        service.fetch_tag('v9.9.9')
    assert error.value.status is GitSyncStatus.REMOTE_UNAVAILABLE


def test_runtime_manifest_check_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('sys.frozen', True, raising=False)
    service = GitService(
        SimpleNamespace(),
        create_repo_config(),
        repo_dir='.',
        check_runtime_manifest=False,
    )

    assert service._check_manifest_compatible(pygit2.Oid(hex='0' * 40)) == (True, '')
