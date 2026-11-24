from types import SimpleNamespace

import pytest

from one_dragon.envs.recovery_repair_service import (
    RecoveryRepairChannel,
    RecoveryRepairService,
    RecoveryTargetUnavailableError,
)


def _candidates(tags: list[str], target: str) -> list[str]:
    service = RecoveryRepairService.__new__(RecoveryRepairService)
    service.ctx = SimpleNamespace(
        git_service=SimpleNamespace(get_version_tags_list=lambda: tags),
    )
    service._target = target
    return service._get_candidate_tags()


def test_beta_newer_than_stable_is_allowed_with_stable_fallback():
    tags = ['v2.7.0-beta.2', 'v2.7.0-beta.1', 'v2.6.1', 'v2.6.0']

    assert _candidates(tags, RecoveryRepairChannel.BETA.value) == tags


def test_beta_lower_than_latest_stable_is_rejected():
    tags = ['v2.4.0-beta.4', 'v2.6.1', 'v2.6.0']

    with pytest.raises(RecoveryTargetUnavailableError):
        _candidates(tags, RecoveryRepairChannel.BETA.value)


def test_beta_same_base_as_stable_is_rejected():
    tags = ['v2.6.1-beta.3', 'v2.6.1']

    with pytest.raises(RecoveryTargetUnavailableError):
        _candidates(tags, RecoveryRepairChannel.BETA.value)


def test_beta_without_any_stable_is_allowed():
    assert _candidates(
        ['v2.7.0-beta.1'], RecoveryRepairChannel.BETA.value,
    ) == ['v2.7.0-beta.1']


def test_stable_channel_ignores_beta():
    assert _candidates(
        ['v2.7.0-beta.1', 'v2.6.1'], RecoveryRepairChannel.STABLE.value,
    ) == ['v2.6.1']


def _channel_versions(tags: list[str]):
    service = RecoveryRepairService.__new__(RecoveryRepairService)
    service.ctx = SimpleNamespace(
        git_service=SimpleNamespace(get_version_tags_list=lambda: tags),
    )
    return service.query_channel_versions()


def test_channel_versions_show_latest_stable_and_usable_beta():
    versions = _channel_versions(['v2.7.0-beta.2', 'v2.7.0-beta.1', 'v2.6.1', 'v2.6.0'])

    assert versions.stable == 'v2.6.1'
    assert versions.beta == 'v2.7.0-beta.2'


def test_channel_versions_hide_beta_lower_than_stable():
    versions = _channel_versions(['v2.4.0-beta.4', 'v2.6.1'])

    assert versions.stable == 'v2.6.1'
    assert versions.beta == ''
