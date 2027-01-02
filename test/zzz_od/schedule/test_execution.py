from __future__ import annotations

from dataclasses import replace
from threading import Event, Thread
from time import monotonic, sleep
from typing import TYPE_CHECKING
from unittest.mock import Mock, call

import pytest

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.schedule import execution
from zzz_od.schedule.effects import ExecutionEffects, ExternalProcess
from zzz_od.schedule.execution import ExecutionEngine
from zzz_od.schedule.history import RunHistory
from zzz_od.schedule.model import Plan

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _until(done: Callable[[], bool]) -> None:
    """等待后台线程到达可观察状态，不以固定休眠推断完成。"""
    deadline = monotonic() + 3
    while not done():
        assert monotonic() < deadline, '等待执行线程超时'
        sleep(0.005)


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    """真实调度和应用上下文，控制器、应用本身、外部操作均为桩。"""
    monkeypatch.setattr(ExecutionEngine, '_POLL', 0.005)
    ctx = Mock(ready_for_application=True, current_instance_idx=99)
    ctx.run_context = ApplicationRunContext(ctx)
    ctx.controller.init_before_context_run.return_value = True
    ctx.run_context.is_app_registered = Mock(return_value=True)
    ctx.run_context.is_app_standalone_available = Mock(return_value=True)
    ctx.run_context.get_application_name = Mock(side_effect=lambda app_id: app_id)
    ctx.run_context.get_application = Mock()
    yield ctx
    ctx.run_context.after_app_shutdown()


@pytest.fixture
def history(ctx: Mock) -> Iterator[RunHistory]:
    records = RunHistory(ctx)
    yield records
    records.shutdown()


@pytest.mark.parametrize('keep_going', [False, True])
def test_manual_branching_and_failure_policy(
    ctx: Mock,
    history: RunHistory,
    keep_going: bool,
) -> None:
    a = Plan(name='A')
    b = Plan(name='B', parent_id=a.id)
    c = Plan(name='C', parent_id=a.id)
    d = Plan(name='D', parent_id=b.id)
    disabled = Plan(parent_id=a.id, enabled=False)
    app = Mock(
        side_effect=[
            RunFinishReason.COMPLETED,
            RunFinishReason.FAILED,
            RunFinishReason.COMPLETED,
            RunFinishReason.COMPLETED,
        ]
    )
    engine = ExecutionEngine(ctx, history, ExecutionEffects(run_app=app))
    try:
        assert engine.run(a, '手动', (a, b, disabled, c, d), False, keep_going)
        _until(lambda: not engine.running)
        expected = [('A', '手动', 'success'), ('B', '链式', 'failed')]
        if keep_going:
            expected.extend([('D', '链式', 'success'), ('C', '链式', 'success')])
        assert [
            (r.name, r.source, r.status) for r in reversed(history.records)
        ] == expected
    finally:
        engine.shutdown()


def test_failed_step_blocks_next_plan_even_if_group_finishes(ctx: Mock, history: RunHistory) -> None:
    root = Plan()
    child = Plan(parent_id=root.id)

    def run_group(app_id: str) -> RunFinishReason:
        history.on_step('daily', '日常', 'run', None)
        history.on_step('daily', '日常', 'run', 'fail')
        return RunFinishReason.COMPLETED

    engine = ExecutionEngine(ctx, history, ExecutionEffects(run_app=run_group))
    try:
        assert engine.run(root, '手动', (root, child), False, False)
        _until(lambda: not engine.running)
        assert [(r.plan_id, r.status) for r in history.records] == [(root.id, 'failed')]
    finally:
        engine.shutdown()


def test_original_run_conflict_and_preemption(ctx: Mock, history: RunHistory) -> None:
    """原页面任务即使已收到停止信号，控制器清理完成之前也不能启动后继。"""
    active, cleanup = Event(), Event()

    def previous() -> OperationResult:
        active.set()
        _until(lambda: ctx.run_context.is_context_stop)
        assert cleanup.wait(3)
        return OperationResult(False)

    ctx.run_context.get_application.return_value.execute.side_effect = previous
    first = Thread(
        target=ctx.run_context.run_application, args=('old', 99, 'one_dragon')
    )
    first.start()
    incoming = Mock(return_value=RunFinishReason.COMPLETED)
    engine = ExecutionEngine(ctx, history, ExecutionEffects(run_app=incoming))
    try:
        assert active.wait(3)
        assert engine.running
        assert not engine.run(Plan(), '按时', (), False, True)
        assert history.records[0].status == 'skipped'
        assert engine.run(Plan(), '按时', (), True, True)
        _until(lambda: ctx.run_context.is_context_stop)
        incoming.assert_not_called()
        cleanup.set()
        _until(lambda: not engine.running)
        incoming.assert_called_once_with('one_dragon')
        assert [r.status for r in history.records] == ['success', 'stopped', 'skipped']
    finally:
        cleanup.set()
        engine.shutdown()
        first.join(3)


@pytest.mark.parametrize('mode', ['timeout', 'manual', 'shortcut', 'replace'])
def test_builtin_stop_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
    ctx: Mock,
    history: RunHistory,
    mode: str,
) -> None:
    """用框架真实状态流转区分超时、手动停止、热键停止和冲突替换。"""
    active = Event()
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(execution, 'monotonic', clock)

    def execute() -> OperationResult:
        if ctx.run_context.current_app_id == 'starter':
            active.set()
            _until(lambda: ctx.run_context.is_context_stop)
        return OperationResult(True)

    ctx.run_context.get_application.return_value.execute.side_effect = execute
    a = Plan(name='A', app_id='starter', timeout=1, notify=True)
    b = Plan(name='B', parent_id=a.id)
    notify = Mock(return_value=True)
    live = ExecutionEffects.live(ctx)
    engine = ExecutionEngine(
        ctx, history, ExecutionEffects(run_app=live.run_app, notify=notify)
    )
    try:
        assert engine.run(a, '按时', (a, b), False, True)
        assert active.wait(3)
        engine.pause_resume()
        assert engine.paused
        engine.pause_resume()
        assert not engine.paused
        if mode == 'timeout':
            clock.return_value = 60
        elif mode == 'manual':
            engine.stop()
        elif mode == 'shortcut':
            ctx.run_context.stop_running(by_user=True)
        else:
            assert engine.run(Plan(name='C'), '手动', (), True, True)
        _until(lambda: not engine.running)
        expected = [('A', 'stopped')]
        if mode == 'timeout':
            expected = [('A', 'timeout'), ('B', 'success')]
            notify.assert_called_once_with('A', '超时')
        else:
            notify.assert_not_called()
            if mode == 'replace':
                expected.append(('C', 'success'))
        assert [(r.name, r.status) for r in reversed(history.records)] == expected
    finally:
        engine.shutdown()


def test_post_actions_before_next_task(ctx: Mock, history: RunHistory) -> None:
    """电源动作立即执行。未启动、用户停止均不允许执行结束操作。"""
    plan = Plan(name='A', after='sleep', notify=True, terminate=('Game.exe',))
    child = Plan(parent_id=plan.id)
    ops = Mock()
    ops.run.side_effect = [
        RunFinishReason.NOT_STARTED,
        RunFinishReason.STOPPED,
        RunFinishReason.COMPLETED,
    ]
    engine = ExecutionEngine(
        ctx,
        history,
        ExecutionEffects(
            run_app=ops.run,
            notify=ops.notify,
            terminate=ops.terminate,
            power=ops.power,
        ),
    )
    try:
        for _ in range(3):
            assert engine.run(plan, '手动', (plan, child), False, False)
            _until(lambda: not engine.running)
        assert ops.mock_calls == [
            call.run('one_dragon'),
            call.run('one_dragon'),
            call.run('one_dragon'),
            call.terminate(('Game.exe',)),
            call.notify('A', '成功'),
            call.power('sleep'),
        ]
    finally:
        engine.shutdown()


def test_external_wait_and_launch_only(ctx: Mock, history: RunHistory) -> None:
    process = Mock(spec=ExternalProcess)
    launch = Mock(return_value=process)
    plan = Plan(program=r'C:\Program Files\demo.exe', wait_exit=False)
    engine = ExecutionEngine(ctx, history, ExecutionEffects(launch=launch))
    try:
        assert engine.run(plan, '手动', (), False, True)
        _until(lambda: not engine.running)
        process.poll.assert_not_called()
        assert history.records[0].status == 'success'
        process.poll.return_value = None
        waiting = replace(plan, wait_exit=True)
        assert engine.run(waiting, '按时', (), False, True)
        _until(lambda: process.poll.called)
        engine.pause_resume()
        _until(lambda: engine.paused)
        engine.pause_resume()
        _until(lambda: not engine.paused)
        engine.stop()
        _until(lambda: not engine.running)
        process.stop.assert_called_once()
        assert history.records[0].status == 'stopped'
        process.poll.return_value = 2
        assert engine.run(waiting, '按时', (), False, True)
        _until(lambda: not engine.running)
        assert history.records[0].status == 'failed'
    finally:
        engine.shutdown()


@pytest.mark.parametrize('can_stop', [True, False])
def test_external_timeout_while_paused(
    monkeypatch: pytest.MonkeyPatch,
    ctx: Mock,
    history: RunHistory,
    can_stop: bool,
) -> None:
    """暂停不延后截止时间，无法终止外部任务时不能让后继与其并行。"""
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(execution, 'monotonic', clock)
    process = Mock(spec=ExternalProcess)
    process.poll.return_value = None
    if not can_stop:
        process.stop.side_effect = RuntimeError('无法停止')
    run = Mock(return_value=RunFinishReason.COMPLETED)
    root = Plan(name='A', program=r'C:\Apps\demo.exe', timeout=1)
    child = Plan(name='B', parent_id=root.id)
    engine = ExecutionEngine(
        ctx,
        history,
        ExecutionEffects(
            run_app=run,
            launch=Mock(return_value=process),
        ),
    )
    try:
        assert engine.run(root, '按时', (root, child), False, True)
        _until(lambda: process.poll.called)
        engine.pause_resume()
        _until(lambda: engine.paused)
        clock.return_value = 60
        _until(lambda: not engine.running)
        process.stop.assert_called_once()
        if can_stop:
            run.assert_called_once()
            assert [r.status for r in history.records] == ['success', 'timeout']
        else:
            run.assert_not_called()
            assert history.records[0].status == 'failed'
    finally:
        engine.shutdown()
