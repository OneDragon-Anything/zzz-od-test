from unittest.mock import MagicMock

import pytest

from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.utils import i18_utils, log_utils


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """隔离初始化时的语言、日志和外部服务。"""
    ctx = MagicMock()
    ctx._init_lock.acquire.return_value = True
    ctx._application_registered = True
    ctx.custom_config.ui_language = 'zh_CN'
    ctx.env_config.is_debug = False
    ctx.current_instance_idx = 0
    monkeypatch.setattr(i18_utils, 'update_default_lang', MagicMock())
    monkeypatch.setattr(log_utils, 'set_log_level', MagicMock())
    return ctx


def test_run_record_refresh_failure_keeps_context_not_ready(ctx: MagicMock) -> None:
    """运行记录初始化失败时不能对外暴露为已就绪。"""
    ctx.run_context.check_and_update_all_run_record.side_effect = RuntimeError(
        'record broken'
    )

    OneDragonContext.init(ctx)

    assert ctx.ready_for_application is False
    ctx.push_service.init_push_channels.assert_not_called()
    ctx._init_lock.release.assert_called_once_with()


@pytest.mark.parametrize(
    ('is_gh_proxy', 'auto_fetch', 'expected_updates'),
    [(False, True, 0), (True, False, 0), (True, True, 1)],
)
def test_init_respects_gh_proxy_auto_fetch(
    ctx: MagicMock, is_gh_proxy: bool, auto_fetch: bool, expected_updates: int
) -> None:
    """只有选择 GitHub 代理且开启自动获取时，初始化才可更新手填地址。"""
    ctx.env_config.is_gh_proxy = is_gh_proxy
    ctx.env_config.auto_fetch_gh_proxy_url = auto_fetch

    OneDragonContext.init(ctx)

    ctx.init_others.assert_called_once_with()
    assert ctx.gh_proxy_service.update_proxy_url.call_count == expected_updates
