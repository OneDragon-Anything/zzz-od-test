"""启动器附件探测与恢复重装选版本的异常边界。"""

from __future__ import annotations

import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from one_dragon.envs import launcher_asset_probe
from one_dragon.envs.launcher_asset_probe import (
    LauncherAssetNotFoundError,
    probe_launcher_asset_urls,
)
from one_dragon.envs.recovery_repair_service import (
    RecoveryRepairService,
    RecoveryTargetUnavailableError,
)

ENV_CONFIG = SimpleNamespace(
    personal_proxy='',
    is_personal_proxy=False,
    is_gh_proxy=False,
    gh_proxy_url='',
)


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError('https://example.com', code, 'error', {}, None)


def test_get_404_after_head_error_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """HEAD 被拒绝但 Range GET 明确 404 时，判定为附件不存在。"""

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> None:
        del timeout
        if request.get_method() == 'HEAD':
            raise _http_error(403)
        raise _http_error(404)

    monkeypatch.setattr(launcher_asset_probe.urllib.request, 'urlopen', fake_urlopen)

    with pytest.raises(LauncherAssetNotFoundError):
        probe_launcher_asset_urls({'github': 'https://example.com/a.zip'}, ENV_CONFIG)


def test_network_error_is_not_reported_as_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(request: urllib.request.Request, timeout: float) -> None:
        del request, timeout
        raise _http_error(500)

    monkeypatch.setattr(launcher_asset_probe.urllib.request, 'urlopen', fake_urlopen)

    with pytest.raises(RuntimeError) as error:
        probe_launcher_asset_urls({'github': 'https://example.com/a.zip'}, ENV_CONFIG)
    assert not isinstance(error.value, LauncherAssetNotFoundError)


def _service_with_assets(results: dict[str, object]) -> RecoveryRepairService:
    def check_launcher_asset(_launcher_type: str, tag: str) -> dict[str, str]:
        result = results[tag]
        if isinstance(result, Exception):
            raise result
        return result

    ctx = SimpleNamespace(
        update_service=SimpleNamespace(check_launcher_asset=check_launcher_asset),
    )
    return RecoveryRepairService(ctx)


def test_select_tag_skips_only_missing_assets() -> None:
    service = _service_with_assets({
        'v2.0.0': LauncherAssetNotFoundError('missing'),
        'v1.0.0': {'github': 'url'},
    })

    assert service._select_available_tag(['v2.0.0', 'v1.0.0']) == (
        'v1.0.0',
        {'github': 'url'},
    )


def test_select_tag_stops_on_unconfirmed_asset() -> None:
    service = _service_with_assets({
        'v2.0.0': RuntimeError('network'),
        'v1.0.0': {'github': 'url'},
    })

    with pytest.raises(RuntimeError, match='network'):
        service._select_available_tag(['v2.0.0', 'v1.0.0'])


def test_select_tag_reports_no_target_when_all_missing() -> None:
    service = _service_with_assets({
        'v1.0.0': LauncherAssetNotFoundError('missing'),
    })

    with pytest.raises(RecoveryTargetUnavailableError):
        service._select_available_tag(['v1.0.0'])
