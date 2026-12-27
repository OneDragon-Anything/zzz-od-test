from unittest.mock import MagicMock

from zzz_od.gui.view.world_patrol.world_patrol_route_recorder_interface import (
    DebugRouteRunner,
)


def test_debug_runner_rejected_start_keeps_other_run_alive() -> None:
    """启动被拒绝（如已有其它运行）时不执行调试 op，也不收口，避免停掉正在运行的应用。"""
    ctx = MagicMock()
    ctx.run_context.start_running.return_value = False
    runner = DebugRouteRunner(ctx)
    runner.op = MagicMock()

    runner.run()

    runner.op.execute.assert_not_called()
    ctx.run_context.stop_running.assert_not_called()


def test_debug_runner_stops_context_after_op_finished() -> None:
    """启动成功后，调试 op 即使抛异常也会收口运行上下文。"""
    ctx = MagicMock()
    ctx.run_context.start_running.return_value = True
    runner = DebugRouteRunner(ctx)
    runner.op = MagicMock()
    runner.op.execute.side_effect = RuntimeError('boom')

    runner.run()

    runner.op.execute.assert_called_once_with()
    ctx.run_context.stop_running.assert_called_once_with()
