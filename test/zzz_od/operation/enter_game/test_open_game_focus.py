"""窗口存在但没有拿到前台时，打开并登录游戏不能提前进入登录识别。"""
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.operation.enter_game import auto_hdr, open_game
from zzz_od.operation.enter_game.enter_game import EnterGame
from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame


class _WindowController(FixtureController):
    def __init__(self, ctx: TestContext):
        super().__init__(ctx)
        self.set_phases([{'frame': ('大世界', '普通')}])
        self.game_win = SimpleNamespace(is_win_active=False, win_title='测试窗口')
        self.ready = True
        self.background_mode = False
        self.attempts = 0
        self.focus_on: int | None = None
        self.lose_first_window = False
        self.can_rebind = True

    @property
    def is_game_window_ready(self) -> bool:
        return self.ready

    def init_game_win(self) -> bool:
        self.ready = self.ready or self.can_rebind
        return self.ready

    def active_window(self) -> None:
        if self.background_mode:
            return
        assert self.ready
        self.attempts += 1
        if self.lose_first_window and self.attempts == 1:
            self.ready = False
        if self.attempts == self.focus_on:
            self.game_win.is_win_active = True


@pytest.fixture
def window(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> _WindowController:
    ctrl = _WindowController(test_context)
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(type(test_context.game_account_config), 'game_path', property(lambda _: 'mock/game.exe'))
    monkeypatch.setattr(type(test_context.game_config), 'launch_argument', property(lambda _: False))
    saved = SimpleNamespace(value='saved')
    monkeypatch.setattr(
        type(test_context.game_config), 'original_hdr_value',
        property(lambda _: saved.value, lambda _, value: setattr(saved, 'value', value)),
    )
    return ctrl


def _launch(ctx: TestContext, disabled: bool = True, stop: bool = False) -> tuple[OperationResult, int]:
    """真实父子节点流转，以假进程和内存中的注册表记录验证恢复次数。"""
    parent = OpenAndEnterGame(ctx)
    fake_process = Mock()
    if stop:
        fake_process.Popen.side_effect = lambda *a, **kw: reset_running_state(ctx, parent)
    registry = MagicMock()
    completed = OperationResult(True)
    enter_running_state(ctx)
    try:
        with (
            patch.object(open_game, 'subprocess', fake_process),
            patch.object(auto_hdr, 'winreg', registry),
            patch.object(open_game.DisableAutoHDR, 'execute', return_value=OperationResult(disabled)) as disable,
            patch.object(EnterGame, 'execute', return_value=completed) as login,
            fast_sleep(parent),
        ):
            result = parent.execute()
            fake_process.Popen.assert_called_once()
            disable.assert_called_once()
            assert registry.SetValueEx.call_count == int(disabled)
            if disabled:
                assert registry.SetValueEx.call_args.args[-1] == 'saved'
            registry.DeleteValue.assert_not_called()
            return result, login.call_count
    finally:
        reset_running_state(ctx, parent)


def test_failed_foreground_activation_stops_before_login(
    test_context: TestContext, window: _WindowController,
) -> None:
    result, login_count = _launch(test_context)
    assert not result.success and result.status == '游戏窗口未激活'
    assert login_count == 0
    assert 1 < window.attempts <= 6


@pytest.mark.parametrize(('focus_on', 'lose_first'), [(1, False), (3, False), (2, True)])
def test_login_waits_for_focus(
    test_context: TestContext, window: _WindowController, focus_on: int, lose_first: bool,
) -> None:
    window.focus_on = focus_on
    window.lose_first_window = lose_first
    result, login_count = _launch(test_context)
    assert result.success and login_count == 1
    assert window.game_win.is_win_active and window.attempts == focus_on


def test_background_launch_does_not_require_focus(
    test_context: TestContext, window: _WindowController,
) -> None:
    window.background_mode = True
    result, login_count = _launch(test_context)
    assert result.success and login_count == 1
    assert not window.game_win.is_win_active and window.attempts == 0


@pytest.mark.parametrize('initially_ready', [True, False])
def test_missing_window_restores_hdr_without_login(
    test_context: TestContext, window: _WindowController, initially_ready: bool,
) -> None:
    window.ready = initially_ready
    window.lose_first_window = True
    window.can_rebind = False
    result, login_count = _launch(test_context)
    assert not result.success and login_count == 0
    assert window.attempts == int(initially_ready)


def test_no_hdr_restore_if_disable_failed(test_context: TestContext, window: _WindowController) -> None:
    window.focus_on = 1
    result, login_count = _launch(test_context, disabled=False)
    assert result.success and login_count == 1


def test_stopped_launch_still_restores_hdr(test_context: TestContext, window: _WindowController) -> None:
    result, login_count = _launch(test_context, stop=True)
    assert not result.success and login_count == 0
    assert window.attempts == 0


def test_stop_during_hdr_dispatch_still_restores_once(
    test_context: TestContext, window: _WindowController,
) -> None:
    """在决定调度恢复操作之后、其首个节点执行之前停止。"""
    execute = auto_hdr.EnableAutoHDR.execute

    def stop_before_first_node(restore: auto_hdr.EnableAutoHDR) -> OperationResult:
        reset_running_state(test_context, restore)
        return execute(restore)

    with patch.object(auto_hdr.EnableAutoHDR, 'execute', stop_before_first_node):
        result, login_count = _launch(test_context)
    assert not result.success and login_count == 0
    assert window.attempts == 0


def test_failed_hdr_write_is_retried_on_finish(
    test_context: TestContext, window: _WindowController,
) -> None:
    op = open_game.OpenGame(test_context)
    op._hdr_pending = True
    registry = MagicMock()
    registry.SetValueEx.side_effect = [PermissionError(), None]
    enter_running_state(test_context)
    try:
        with patch.object(auto_hdr, 'winreg', registry), fast_sleep(op):
            op._restore_hdr_if_needed()
            assert op._hdr_pending
            op.after_operation_done(OperationResult(False))
            assert not op._hdr_pending
            op._restore_hdr_if_needed()
        assert [call.args[-1] for call in registry.SetValueEx.call_args_list] == ['saved', 'saved']
    finally:
        reset_running_state(test_context, op)


def test_unreadable_hdr_is_not_overwritten(test_context: TestContext, window: _WindowController) -> None:
    """没有读取权限不能被当成从未设置过 HDR。"""
    registry = MagicMock()
    registry.QueryValueEx.side_effect = PermissionError('denied')
    with patch.object(auto_hdr, 'winreg', registry), fast_sleep():
        result = auto_hdr.DisableAutoHDR(test_context).disable_auto_hdr()
    assert not result.is_success
    assert test_context.game_config.original_hdr_value == 'saved'
    registry.CreateKeyEx.assert_not_called()
    registry.SetValueEx.assert_not_called()


@pytest.mark.parametrize('saved', [None, '', 'AutoHDREnable=1;'])
def test_hdr_restores_original_value(
    test_context: TestContext, window: _WindowController, saved: str | None,
) -> None:
    """空字符串仍是已存在的值，只有原本没有设置时才移除临时值。"""
    registry = MagicMock()
    if saved is None:
        registry.QueryValueEx.side_effect = FileNotFoundError
    else:
        registry.QueryValueEx.return_value = (saved, registry.REG_SZ)
    with patch.object(auto_hdr, 'winreg', registry), fast_sleep():
        assert auto_hdr.DisableAutoHDR(test_context).disable_auto_hdr().is_success
        assert auto_hdr.EnableAutoHDR(test_context).enable_auto_hdr().is_success
    if saved is None:
        registry.DeleteValue.assert_called_once()
    else:
        registry.DeleteValue.assert_not_called()
        assert registry.SetValueEx.call_args.args[-1] == saved
