from unittest.mock import MagicMock, patch

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunResult,
    RunFinishReason,
)
from one_dragon.base.operation.one_dragon_finalizer import (
    AfterDoneRequest,
    execute_after_done,
)


def _run_result(finish_reason: RunFinishReason) -> ApplicationRunResult:
    return ApplicationRunResult(
        finish_reason=finish_reason,
        app_id='one_dragon',
        instance_idx=0,
        group_id='default',
    )


def test_execute_after_done_runs_both_requested_actions() -> None:
    ctx = MagicMock()
    request = AfterDoneRequest(close_game=True, shutdown_seconds=60)

    with patch('one_dragon.base.operation.one_dragon_finalizer.cmd_utils.shutdown_sys') as shutdown_sys:
        execute_after_done(ctx, _run_result(RunFinishReason.COMPLETED), request)

    ctx.controller.close_game.assert_called_once_with()
    shutdown_sys.assert_called_once_with(60)


def test_execute_after_done_runs_on_failed_run() -> None:
    """FAILED 也执行结束后动作(#3025):关游戏与关机都照常触发。"""
    ctx = MagicMock()
    request = AfterDoneRequest(close_game=True, shutdown_seconds=60)

    with patch('one_dragon.base.operation.one_dragon_finalizer.cmd_utils.shutdown_sys') as shutdown_sys:
        execute_after_done(ctx, _run_result(RunFinishReason.FAILED), request)

    ctx.controller.close_game.assert_called_once_with()
    shutdown_sys.assert_called_once_with(60)


def test_execute_after_done_skips_manual_stop_and_not_started() -> None:
    """STOPPED(手动停止)与 NOT_STARTED 不执行结束后动作:手动停不能把机器关了。"""
    ctx = MagicMock()
    request = AfterDoneRequest(close_game=True, shutdown_seconds=60)

    for reason in (RunFinishReason.STOPPED, RunFinishReason.NOT_STARTED):
        with patch('one_dragon.base.operation.one_dragon_finalizer.cmd_utils.shutdown_sys') as shutdown_sys:
            execute_after_done(ctx, _run_result(reason), request)

        ctx.controller.close_game.assert_not_called()
        shutdown_sys.assert_not_called()
