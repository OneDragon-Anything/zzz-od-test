"""条件指令提交时，工作线程可能在注册完成回调前就执行完毕。"""
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.base.conditional_operation import operator as operator_module
from one_dragon.base.conditional_operation.execution_info import ExecutionInfo
from one_dragon.base.conditional_operation.operation_executor import OperationExecutor
from one_dragon.base.conditional_operation.operator import ConditionalOperator


@pytest.mark.parametrize('triggered', [False, True], ids=['normal', 'trigger'])
@pytest.mark.parametrize('timing', ['already_done', 'later', 'interrupted'])
def test_completion_is_counted_once_without_blocking(
    monkeypatch: pytest.MonkeyPatch, triggered: bool, timing: str,
) -> None:
    op = ConditionalOperator([], 'test', [], [], Mock())
    op.is_running = True
    scene = Mock(priority=1, interval_seconds=0)
    scene.match_execution.return_value = ExecutionInfo([Mock()])
    future = Future()
    callbacks = []
    on_done = op._on_task_done

    def observe(finished: Future) -> None:
        # Future 已完成时在注册线程同步回调。先无阻塞地探测同一把锁，避免回归时卡死测试。
        acquired = op._task_lock.acquire(blocking=False)
        callbacks.append(acquired)
        if acquired:
            op._task_lock.release()
            on_done(finished)

    def submit(executor: OperationExecutor) -> Future:
        executor.running = timing != 'already_done'
        if not executor.running:
            future.set_result(True)
        return future

    monkeypatch.setattr(op, '_on_task_done', observe)
    monkeypatch.setattr(OperationExecutor, 'run_async', submit)
    if triggered:
        op.trigger_2_scene['触发'] = scene
        op._trigger_scene('触发')
    else:
        op.normal_scene = scene
        # 只执行一轮，不更改其他模块使用的时钟。
        clock = SimpleNamespace(time=lambda: 1.0, sleep=lambda _: setattr(op, 'is_running', False))
        monkeypatch.setattr(operator_module, 'time', clock)
        op._normal_scene_loop()

    scene.match_execution.assert_called_once()
    if timing != 'already_done':
        assert op.running_executor_cnt.get() == 1
        if timing == 'interrupted':
            op.stop_running()
            assert op.running_executor_cnt.get() == 0
            future.set_result(False)
        else:
            op.running_executor.running = False
            future.set_result(True)

    assert callbacks == [True]
    assert op.running_executor_cnt.get() == 0
    op.stop_running()
    assert op.running_executor_cnt.get() == 0
