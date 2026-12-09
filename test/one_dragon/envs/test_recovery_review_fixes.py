"""恢复模式审查修复：快照、标签查询失败、内置源码校验、运行时标识。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from one_dragon.envs.recovery_repair_service import (
    RecoveryRepairError,
    RecoveryRepairService,
)

from one_dragon.envs.git_service import GitService, GitTagError
from one_dragon.launcher.runtime_launcher_bootstrap import runtime_identity


def test_unborn_head_snapshot_is_empty_without_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    service = GitService.__new__(GitService)
    repo = SimpleNamespace(head_is_unborn=True, status=Mock(side_effect=AssertionError('不应扫描')))
    monkeypatch.setattr(service, 'check_repo_exists', lambda: True)
    monkeypatch.setattr(service, '_open_repo', lambda: repo)

    assert service.get_uncommitted_changes_snapshot() == ()


def test_version_tag_query_raises_when_all_sources_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    service = GitService.__new__(GitService)
    monkeypatch.setattr(service, '_get_repository_candidates', lambda: [('github', 'https://example.com/a.git')])
    monkeypatch.setattr(service, '_get_repository_item', lambda _r: SimpleNamespace(ui_text='github'))
    monkeypatch.setattr(service, '_list_remote_tag_heads', Mock(side_effect=OSError('network')))

    with pytest.raises(GitTagError):
        service.get_version_tags_list()


def test_version_tag_query_never_touches_main_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    service = GitService.__new__(GitService)
    heads = [SimpleNamespace(name='refs/tags/v1.0.0'), SimpleNamespace(name='refs/tags/v1.1.0')]
    monkeypatch.setattr(service, '_get_repository_candidates', lambda: [('github', 'https://example.com/a.git')])
    monkeypatch.setattr(service, '_get_repository_item', lambda _r: SimpleNamespace(ui_text='github'))
    monkeypatch.setattr(service, '_list_remote_tag_heads', lambda _url: heads)
    monkeypatch.setattr(service, '_ensure_remote', Mock(side_effect=AssertionError('不应改正式仓库')))
    monkeypatch.setattr(service, '_restore_origin', Mock(side_effect=AssertionError('不应改正式仓库')))

    assert service.get_version_tags_list() == ['v1.1.0', 'v1.0.0']


def test_candidate_query_failure_is_reported_as_network_error() -> None:
    git_service = SimpleNamespace(
        get_version_tags_list=Mock(side_effect=GitTagError(None, '获取版本列表失败，请检查网络')),
    )
    service = RecoveryRepairService(SimpleNamespace(git_service=git_service))
    service._target = 'stable'

    with pytest.raises(RecoveryRepairError, match='网络'):
        service._get_candidate_tags()


def test_runtime_id_uses_interpreter_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_identity.sysconfig, 'get_platform', lambda: 'win-amd64')

    assert runtime_identity.get_runtime_id().endswith('-win-amd64')


def test_builtin_validator_ignores_pycache(tmp_path: Path) -> None:
    from one_dragon.launcher.runtime_launcher_bootstrap.builtin_source_validator import (
        BuiltinSourceValidator,
    )

    root = tmp_path / 'src'
    (root / 'pkg' / '__pycache__').mkdir(parents=True)
    (root / 'pkg' / '__pycache__' / 'a.cpython-311.pyc').write_bytes(b'x')
    validator = BuiltinSourceValidator.__new__(BuiltinSourceValidator)
    validator.source_root = root

    validator._validate_directory_matches_records(set())


def test_builtin_validator_rejects_bool_size(tmp_path: Path) -> None:
    from one_dragon.launcher.runtime_launcher_bootstrap.builtin_source_validator import (
        BuiltinSourceValidator,
    )

    validator = BuiltinSourceValidator.__new__(BuiltinSourceValidator)
    validator.source_root = tmp_path
    with pytest.raises(ValueError, match='大小无效'):
        validator._validate_file_record(
            {'path': 'a.py', 'size': True, 'sha256': '0' * 64},
            set(),
        )
