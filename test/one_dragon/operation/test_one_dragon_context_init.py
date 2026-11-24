"""OneDragonContext.init 的返回值、异常和 ready 标记位置。"""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest

from one_dragon.base.operation import one_dragon_context
from one_dragon.base.operation.one_dragon_context import OneDragonContext


@pytest.fixture(autouse=True)
def _no_global_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(one_dragon_context.i18_utils, 'update_default_lang', lambda _lang: None)
    monkeypatch.setattr(one_dragon_context.i18_utils, 'detect_and_set_default_language', lambda: None)
    monkeypatch.setattr(one_dragon_context.log_utils, 'set_log_level', lambda _level: None)


def _make_ctx() -> MagicMock:
    ctx = MagicMock()
    ctx._init_lock = threading.Lock()
    ctx._application_registered = True
    ctx.custom_config.ui_language = 'zh'
    ctx.env_config.is_debug = False
    ctx.env_config.is_gh_proxy = False
    ctx.ready_for_application = False
    return ctx


def test_init_returns_true_after_full_success() -> None:
    ctx = _make_ctx()

    assert OneDragonContext.init(ctx) is True
    assert ctx.ready_for_application is True
    ctx._start_btn_listener.assert_called_once()


def test_ready_is_set_right_after_init_for_application() -> None:
    """ready 在 init_for_application 和运行记录刷新之后设置，其后的步骤失败不撤销 ready。"""
    ctx = _make_ctx()
    ctx.push_service.init_push_channels.side_effect = RuntimeError('push')

    assert OneDragonContext.init(ctx) is False
    assert ctx.ready_for_application is True


def test_raise_on_error_propagates_failure() -> None:
    ctx = _make_ctx()
    ctx.init_for_application.side_effect = RuntimeError('boom')

    with pytest.raises(RuntimeError, match='boom'):
        OneDragonContext.init(ctx, raise_on_error=True)
    assert ctx.ready_for_application is False
    assert not ctx._init_lock.locked()


def test_busy_lock_skips_without_raise_on_error() -> None:
    ctx = _make_ctx()
    ctx._init_lock.acquire()
    try:
        assert OneDragonContext.init(ctx) is False
        ctx.init_for_application.assert_not_called()
    finally:
        ctx._init_lock.release()


def test_busy_lock_waits_with_raise_on_error() -> None:
    """集成启动器需要完整初始化结果，其他线程正在初始化时等待而不是跳过。"""
    ctx = _make_ctx()
    ctx._init_lock.acquire()
    results: list[bool] = []
    worker = threading.Thread(
        target=lambda: results.append(OneDragonContext.init(ctx, raise_on_error=True)),
    )
    worker.start()
    worker.join(0.2)
    assert worker.is_alive()
    ctx._init_lock.release()
    worker.join(5)

    assert results == [True]


def test_run_record_refresh_failure_keeps_context_not_ready() -> None:
    """运行记录初始化失败时不能对外暴露为已就绪。"""
    ctx = MagicMock()
    ctx._init_lock.acquire.return_value = True
    ctx._application_registered = True
    ctx.custom_config.ui_language = 'zh_CN'
    ctx.env_config.is_debug = False
    ctx.current_instance_idx = 0
    ctx.run_context.check_and_update_all_run_record.side_effect = RuntimeError(
        'record broken'
    )

    with (
        patch(
            'one_dragon.base.operation.one_dragon_context.i18_utils.update_default_lang'
        ),
        patch(
            'one_dragon.base.operation.one_dragon_context.log_utils.set_log_level'
        ),
    ):
        OneDragonContext.init(ctx)

    assert ctx.ready_for_application is False
    ctx.push_service.init_push_channels.assert_not_called()
    ctx._init_lock.release.assert_called_once_with()
