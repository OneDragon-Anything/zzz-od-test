"""卡死监测核心约定测试：三类判据、排除项、单次上报与恢复后重新布防。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np
import pytest

from one_dragon.base.debug import fault_records as faults
from one_dragon.base.debug.stall_monitor import (
    CATEGORY_LONG_WAIT,
    CATEGORY_LOOP_NO_PROGRESS,
    CATEGORY_THREAD_BLOCKED,
    OperationProbe,
    OperationStallSession,
    StallMonitor,
)
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult


class FakeClock:
    """假单调时钟，直接推进时间，避免测试真实等待。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.now: float = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _Harness:
    """把探针、假时钟与假上报器组装成被测监视器。"""

    def __init__(self, *, run_id: str = 'run-1', **monitor_kwargs: object) -> None:
        self.clock: FakeClock = FakeClock()
        self.probe: OperationProbe = OperationProbe()
        self.reports: list[tuple[str, str, str]] = []
        self.monitor: StallMonitor = StallMonitor(
            self.probe,
            clock=self.clock,
            run_id_getter=lambda: run_id,
            stall_reporter=self._report,
            **monitor_kwargs,
        )

    def _report(self, run_id: str, node: str, reason: str) -> None:
        self.reports.append((run_id, node, reason))

    def session(self, name: str = '指令[ 测试 ]', run_id: str = 'run-1') -> OperationStallSession:
        return OperationStallSession(self.probe, name, run_id=run_id, clock=self.clock)


def test_thread_blocked_reports_once_and_rearms_after_heartbeat_resumes() -> None:
    h = _Harness(heartbeat_timeout=60.0, wait_timeout=1000.0, loop_timeout=1000.0)
    session = h.session()
    session.begin_round('节点A', None)

    h.clock.advance(59.0)
    assert h.monitor.check_once() is None

    h.clock.advance(2.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_THREAD_BLOCKED
    assert judgement.node == '节点A'
    assert '阈值 60.0s' in judgement.detail
    assert len(h.reports) == 1
    assert h.reports[0][0] == 'run-1'
    assert h.reports[0][1] == '节点A'
    assert '线程阻塞' in h.reports[0][2]

    # 卡死持续期间只触发一次归档
    h.clock.advance(30.0)
    assert h.monitor.check_once() is None
    assert len(h.reports) == 1

    # 心跳恢复后重新布防
    session.begin_round('节点A', None)
    assert h.monitor.check_once() is None
    h.clock.advance(61.0)
    assert h.monitor.check_once() is not None
    assert len(h.reports) == 2


def test_expected_wait_is_excluded_from_blocked_check() -> None:
    h = _Harness(heartbeat_timeout=60.0, wait_timeout=1000.0, loop_timeout=1000.0)
    session = h.session()
    session.begin_round('节点等待', None)
    session.record_expected_wait(90.0)

    h.clock.advance(80.0)
    assert h.monitor.check_once() is None
    h.clock.advance(29.0)
    assert h.monitor.check_once() is None
    h.clock.advance(2.0)
    # 主动等待刚结束，阻塞时长从等待截止时刻起算
    assert h.monitor.check_once() is None

    h.clock.advance(60.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_THREAD_BLOCKED


def test_long_wait_reports_after_threshold_with_rounds_and_status() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=120.0, loop_timeout=1000.0)
    session = h.session()
    for _ in range(4):
        session.begin_round('节点W', None)
        session.record_round_result('WAIT', '等待目标画面')
        h.clock.advance(30.0)

    h.clock.advance(1.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_LONG_WAIT
    assert judgement.node == '节点W'
    assert '4 轮' in judgement.detail
    assert '等待目标画面' in judgement.detail
    assert '阈值 120.0s' in judgement.detail


def test_node_timeout_defers_long_wait_for_legal_long_battle() -> None:
    h = _Harness(
        heartbeat_timeout=60.0,
        wait_timeout=120.0,
        loop_timeout=120.0,
        node_timeout_grace=5.0,
    )
    session = h.session()
    session.begin_round('自动战斗', 600.0)
    for _ in range(12):
        session.record_round_result('WAIT', '等待战斗结束')
        h.clock.advance(50.0)
        session.begin_round('自动战斗', 600.0)

    # 600s 已远超默认 300s 阈值，但节点自带 600s 超时且处于宽限内，不误报
    assert h.monitor.check_once() is None

    h.clock.advance(6.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_LONG_WAIT
    assert '阈值 605.0s' in judgement.detail


@pytest.mark.parametrize('period', [5, 6])
def test_long_cycle_needs_three_full_repeats(period: int) -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=1000.0, loop_timeout=100.0)
    session = h.session()
    for i in range(period * 3):
        assert h.monitor.check_once() is None
        session.begin_round(f'节点{i % period}', None)
        session.record_round_result('SUCCESS', '已点击')
        h.clock.advance(20.0)
    judgement = h.monitor.check_once()
    assert judgement is not None and judgement.category == CATEGORY_LOOP_NO_PROGRESS


def test_loop_no_progress_needs_cycle_and_elapsed_then_rearms_on_progress() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=1000.0, loop_timeout=100.0)
    session = h.session()
    for _ in range(4):
        for node in ('节点A', '节点B'):
            session.begin_round(node, None)
            session.record_round_result('SUCCESS', '已点击')
            h.clock.advance(10.0)

    # 已重复 4 个周期，但最近一次进展后仅 70s，未到阈值
    assert h.monitor.check_once() is None

    h.clock.advance(40.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_LOOP_NO_PROGRESS
    assert '节点A -> 节点B' in judgement.detail
    assert '阈值 100.0s' in judgement.detail
    assert len(h.reports) == 1

    # 业务声明进展后重新布防，下次超过阈值可再次上报
    session.mark_progress()
    assert h.monitor.check_once() is None
    h.clock.advance(101.0)
    assert h.monitor.check_once() is not None
    assert len(h.reports) == 2


def test_repeated_node_below_repeat_threshold_is_not_stalled() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=1000.0, loop_timeout=100.0)
    session = h.session()
    for _ in range(2):
        session.begin_round('节点A', None)
        session.record_round_result('SUCCESS', '已点击')

    h.clock.advance(500.0)
    session.begin_round('节点A', None)
    # 仅重复两次不足以构成循环判据，即使时间超过阈值
    assert h.monitor.check_once() is None


def test_pause_excludes_duration_and_rearms_after_resume() -> None:
    h = _Harness(heartbeat_timeout=60.0, wait_timeout=60.0, loop_timeout=60.0)
    session = h.session()
    session.begin_round('节点A', None)
    session.record_round_result('WAIT', '等待')
    h.clock.advance(61.0)
    assert h.monitor.check_once() is not None
    assert len(h.reports) == 1

    session.record_pause()
    h.clock.advance(600.0)
    assert h.monitor.check_once() is None
    assert len(h.reports) == 1

    session.record_resume()
    h.clock.advance(30.0)
    assert h.monitor.check_once() is None
    h.clock.advance(31.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_THREAD_BLOCKED
    assert len(h.reports) == 2


def test_nested_child_activity_keeps_parent_from_false_block() -> None:
    h = _Harness(heartbeat_timeout=60.0, wait_timeout=1000.0, loop_timeout=1000.0)
    parent = h.session('指令[ 外层 ]')
    parent.begin_round('子操作节点', None)
    h.clock.advance(10.0)

    child = h.session('指令[ 内层 ]')
    for _ in range(20):
        child.begin_round('内层节点', None)
        child.record_round_result('SUCCESS', '子步骤')
        h.clock.advance(10.0)
        # 子操作持续推进，外层节点耗时再久也不算父操作阻塞
        assert h.monitor.check_once() is None

    child.end()
    activity = h.probe.activity
    assert activity is not None
    assert activity.operation_name == '指令[ 外层 ]'
    assert h.monitor.check_once() is None

    h.clock.advance(61.0)
    judgement = h.monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_THREAD_BLOCKED
    assert judgement.node == '子操作节点'


def test_parent_wait_baseline_resets_after_nested_child_exits() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=100.0, loop_timeout=1000.0)
    parent = h.session('指令[ 外层 ]')
    parent.begin_round('父节点', None)
    parent.record_round_result('WAIT', '等待子操作')
    h.clock.advance(80.0)

    child = h.session('指令[ 内层 ]')
    for _ in range(5):
        child.begin_round('子节点', None)
        child.record_round_result('SUCCESS', '推进')
        h.clock.advance(20.0)
    assert h.monitor.check_once() is None

    child.end()
    activity = h.probe.activity
    assert activity is not None
    assert activity.operation_name == '指令[ 外层 ]'
    assert activity.wait_started_at is None
    assert activity.wait_rounds == 0
    progress = activity.progress_at
    parent.record_round_result('WAIT', '等待子操作')
    activity = h.probe.activity
    assert activity is not None and activity.wait_rounds == 1
    assert activity.progress_at == progress
    # 父操作继续 WAIT 也不能带回切出前的起点。
    assert h.monitor.check_once() is None


def test_late_callbacks_after_end_do_not_revive_snapshot() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=1000.0, loop_timeout=1000.0)
    session = h.session()
    session.begin_round('节点A', None)
    session.end()
    assert h.probe.activity is None

    session.record_pause()
    session.record_resume()
    session.mark_progress()
    session.record_expected_wait(30.0)
    session.record_round_result('SUCCESS', '迟到结果')
    session.end()

    assert h.probe.activity is None
    assert h.monitor.check_once() is None


def test_concurrent_pause_resume_and_end_never_revive_snapshot() -> None:
    h = _Harness(heartbeat_timeout=1000.0, wait_timeout=1000.0, loop_timeout=1000.0)
    session = h.session()
    session.begin_round('节点A', None)

    barrier = threading.Barrier(2)

    def chaos() -> None:
        barrier.wait(timeout=5.0)
        for _ in range(200):
            session.record_pause()
            session.record_resume()
            session.mark_progress()

    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(chaos)
        barrier.wait(timeout=5.0)
        for _ in range(100):
            session.begin_round('节点A', None)
            session.record_round_result('SUCCESS', '已点击')
        session.end()
        worker.result(timeout=5.0)

    assert h.probe.activity is None
    assert h.monitor.check_once() is None


def test_parent_callback_while_child_active_keeps_child_top() -> None:
    h = _Harness(heartbeat_timeout=60.0, wait_timeout=60.0, loop_timeout=60.0)
    parent = h.session('指令[ 外层 ]')
    parent.begin_round('父节点', None)
    child = h.session('指令[ 内层 ]')
    child.begin_round('子节点', None)

    pause_thread = threading.Thread(target=parent.record_pause)
    pause_thread.start()
    pause_thread.join(timeout=5.0)
    assert not pause_thread.is_alive()
    activity = h.probe.activity
    assert activity is not None
    assert activity.operation_name == '指令[ 内层 ]'
    assert not activity.paused

    h.clock.advance(61.0)
    assert h.monitor.check_once() is not None  # 子操作仍在顶层且未暂停，按原判据上报
    child.end()
    activity = h.probe.activity
    assert activity is not None
    assert activity.operation_name == '指令[ 外层 ]'
    assert activity.paused

    h.clock.advance(600.0)
    assert h.monitor.check_once() is None  # 父操作暂停状态仍在，不误报

    resume_thread = threading.Thread(target=parent.record_resume)
    resume_thread.start()
    resume_thread.join(timeout=5.0)
    assert not resume_thread.is_alive()
    activity = h.probe.activity
    assert activity is not None
    assert activity.operation_name == '指令[ 外层 ]'
    assert not activity.paused


def test_default_heartbeat_threshold_is_300_seconds() -> None:
    clock = FakeClock()
    probe = OperationProbe()
    reports: list[tuple[str, str, str]] = []
    monitor = StallMonitor(
        probe,
        clock=clock,
        run_id_getter=lambda: 'run-1',
        stall_reporter=lambda *args: reports.append(args),
    )
    session = OperationStallSession(probe, '指令[ 默认阈值 ]', run_id='run-1', clock=clock)
    session.begin_round('节点A', None)

    clock.advance(299.0)
    assert monitor.check_once() is None
    clock.advance(2.0)
    judgement = monitor.check_once()
    assert judgement is not None
    assert judgement.category == CATEGORY_THREAD_BLOCKED
    assert '阈值 300.0s' in judgement.detail
    assert len(reports) == 1


def test_stale_run_reports_not_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    errors: list[str] = []
    monkeypatch.setattr(
        'one_dragon.base.debug.stall_monitor.log.error',
        lambda message, *args: errors.append(message % args if args else message),
    )
    stale_run = faults.begin_run('stale')
    faults.end_run(stale_run, 'success')
    before = {record.fault_id for record in faults.list_faults()}

    probe = OperationProbe()
    clock = FakeClock()
    monitor = StallMonitor(
        probe,
        clock=clock,
        heartbeat_timeout=10.0,
        wait_timeout=1000.0,
        loop_timeout=1000.0,
    )
    session = OperationStallSession(probe, '指令[ 过期运行 ]', run_id=stale_run, clock=clock)
    session.begin_round('节点A', None)
    clock.advance(11.0)

    assert monitor.check_once() is not None
    assert any('未登记' in message for message in errors)
    assert all('疑似卡死已登记' not in message for message in errors)
    assert {record.fault_id for record in faults.list_faults()} == before


def test_missing_run_id_skips_fault_report() -> None:
    probe = OperationProbe()
    clock = FakeClock()
    reports: list[tuple[str, str, str]] = []
    monitor = StallMonitor(
        probe,
        clock=clock,
        run_id_getter=lambda: None,
        stall_reporter=lambda *args: reports.append(args),
        heartbeat_timeout=10.0,
        wait_timeout=1000.0,
        loop_timeout=1000.0,
    )
    session = OperationStallSession(probe, '指令[ 无运行 ]', run_id='', clock=clock)
    session.begin_round('节点A', None)
    clock.advance(11.0)
    assert monitor.check_once() is not None
    assert reports == []


def test_background_thread_reports_stall_without_real_sleep() -> None:
    h = _Harness(
        heartbeat_timeout=5.0,
        wait_timeout=1000.0,
        loop_timeout=1000.0,
        poll_interval=0.01,
    )
    session = h.session()
    session.begin_round('节点A', None)
    h.monitor.start()
    try:
        h.clock.advance(10.0)
        deadline = time.monotonic() + 2.0
        while not h.reports and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        h.monitor.stop()
        h.monitor.stop()

    assert len(h.reports) == 1
    assert h.reports[0][0] == 'run-1'
    assert h.reports[0][1] == '节点A'


class _StubEventBus:
    def listen_event(self, *args: object, **kwargs: object) -> None:
        pass

    def unlisten_all_event(self, *args: object, **kwargs: object) -> None:
        pass


class _StubNotifyConfig:
    enable_notify: bool = False


class _StubRunContext:
    def __init__(self) -> None:
        self.event_bus: _StubEventBus = _StubEventBus()
        self.is_context_stop: bool = False
        self.is_context_pause: bool = False
        self.is_context_running: bool = True
        self.notify_pool: object | None = None
        self.current_app_id: str | None = None


class _StubController:
    def screenshot(self, independent: bool = False) -> tuple[float, np.ndarray]:
        return 0.0, np.zeros((4, 4, 3), dtype=np.uint8)


class _StubCtx:
    def __init__(self) -> None:
        self.run_context: _StubRunContext = _StubRunContext()
        self.notify_config: _StubNotifyConfig = _StubNotifyConfig()
        self.controller: _StubController = _StubController()

    def unlisten_all_event(self, obj: object) -> None:
        pass


class _FlowOp(Operation):
    """两个节点的小流程：首节点等待两轮后成功，验证等待合并与结构化节点日志。"""

    def __init__(self, ctx: _StubCtx) -> None:
        Operation.__init__(
            self,
            ctx,
            op_name='流程测试',
            need_check_game_win=False,
            node_max_retry_times=1,
        )
        self.wait_rounds: int = 0

    @operation_node(name='开始', is_start_node=True, screenshot_before_round=False)
    def start_node(self) -> OperationRoundResult:
        self.wait_rounds += 1
        if self.wait_rounds <= 2:
            return self.round_wait('等待目标画面')
        return self.round_success('已识别')

    @node_from(from_name='开始', status='已识别')
    @operation_node(name='收尾', screenshot_before_round=False)
    def end_node(self) -> OperationRoundResult:
        self.notify_progress()
        return self.round_success('完成')


def test_operation_execute_logs_node_result_and_wait_summaries(monkeypatch) -> None:
    info_messages: list[str] = []
    debug_messages: list[str] = []
    monkeypatch.setattr(
        'one_dragon.base.operation.operation.log.info',
        lambda message, *args: info_messages.append(message % args if args else message),
    )
    monkeypatch.setattr(
        'one_dragon.base.operation.operation.log.debug',
        lambda message, *args: debug_messages.append(message % args if args else message),
    )

    op = _FlowOp(_StubCtx())
    result = op.execute()

    assert result.success
    assert any('节点 开始 开始等待' in m for m in info_messages)
    assert any('节点 开始 等待结束 共 2 轮' in m for m in info_messages)
    assert any(
        '节点 开始 完成' in m
        and '原始结果=SUCCESS' in m
        and '最终结果=SUCCESS' in m
        and '原因=已识别' in m
        and '去向=收尾' in m
        and '耗时=' in m
        for m in info_messages
    )
    assert any('节点 收尾 完成' in m and '去向=结束' in m for m in info_messages)
    wait_debug_lines = [
        m for m in debug_messages if '节点 开始 返回状态 等待目标画面' in m
    ]
    assert len(wait_debug_lines) == 2


class _ScreenshotOp(Operation):
    """正常取图成功不触发诊断截图。"""

    def __init__(self, ctx: _StubCtx) -> None:
        Operation.__init__(self, ctx, op_name='截图测试', need_check_game_win=False)

    @operation_node(name='取图节点', is_start_node=True)
    def shot_node(self) -> OperationRoundResult:
        return self.round_success('完成')


def test_normal_screenshot_does_not_capture_diagnostics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    capture = Mock()
    run = faults.begin_run('normal', screenshot_provider=capture)
    try:
        op = _ScreenshotOp(_StubCtx())
        assert op.execute().success
        assert op.last_screenshot is not None
        capture.assert_not_called()
    finally:
        faults.end_run(run, 'success')


class _ExceptionOp(Operation):
    """首轮抛出异常后重试成功，验证异常节点归属与单次故障登记。"""

    def __init__(self, ctx: _StubCtx) -> None:
        Operation.__init__(self, ctx, op_name='异常测试', need_check_game_win=False)
        self.attempt: int = 0

    @operation_node(
        name='异常节点',
        is_start_node=True,
        screenshot_before_round=False,
        node_max_retry_times=1,
    )
    def broken_node(self) -> OperationRoundResult:
        self.attempt += 1
        if self.attempt == 1:
            raise RuntimeError('boom')
        return self.round_success('恢复成功')


def test_operation_exception_records_node_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    capture = Mock(return_value=np.zeros((4, 4, 3), dtype=np.uint8))
    run = faults.begin_run('recovered', screenshot_provider=capture)
    try:
        assert _ExceptionOp(_StubCtx()).execute().success
    finally:
        faults.end_run(run, 'success')
    capture.assert_called_once_with()
    assert not any(r.run_id == run for r in faults.wait_for_all_faults())
    assert not list(tmp_path.rglob('*.zip'))


class _ExhaustedOp(Operation):
    @operation_node(name='子节点', is_start_node=True, node_max_retry_times=1, screenshot_before_round=False)
    def retry_node(self) -> OperationRoundResult:
        return self.round_retry('未识别')


@pytest.mark.parametrize(('outcome', 'manual', 'exhausted', 'publish'), [
    ('stopped', True, True, True), ('stopped', True, False, False),
    ('stopped', False, True, False), ('success', False, True, False),
    ('fail', False, False, True),
])
def test_feedback_at_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str,
                         manual: bool, exhausted: bool, publish: bool) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    run = faults.begin_run('retry')
    try:
        if exhausted:
            assert not _ExhaustedOp(_StubCtx(), op_name='子操作', need_check_game_win=False).execute().success
        elif manual:
            faults.report_stall(run, '等待', '未进展')
        assert not any(r.run_id == run for r in faults.list_faults())
    finally:
        faults.end_run(run, outcome, stopped_by_user=manual)
    faults.end_run(run, 'fail')
    records = [r for r in faults.wait_for_all_faults() if r.run_id == run]
    assert len(records) == int(publish)
    assert len(list(tmp_path.rglob('*.zip'))) == int(publish)
    if publish:
        with ZipFile(records[0].archive_path) as archive:
            assert 'app_log.txt' in archive.namelist()
            if exhausted:
                assert '未识别' in archive.read('app_log.txt').decode()


class _StopOp(Operation):
    """节点主动触发上下文停止，验证主动停止不计作 ERROR。"""

    def __init__(self, ctx: _StubCtx) -> None:
        Operation.__init__(self, ctx, op_name='停止测试', need_check_game_win=False)

    @operation_node(name='等待停止', is_start_node=True, screenshot_before_round=False)
    def wait_stop(self) -> OperationRoundResult:
        self.ctx.run_context.is_context_stop = True
        return self.round_wait('运行中')


def test_operation_active_stop_is_not_logged_as_error(monkeypatch) -> None:
    info_messages: list[str] = []
    error_messages: list[str] = []
    monkeypatch.setattr(
        'one_dragon.base.operation.operation.log.info',
        lambda message, *args: info_messages.append(message % args if args else message),
    )
    monkeypatch.setattr(
        'one_dragon.base.operation.operation.log.error',
        lambda message, *args, **kwargs: error_messages.append(
            message % args if args else message
        ),
    )

    op = _StopOp(_StubCtx())
    result = op.execute()

    assert not result.success
    assert result.status == '人工结束'
    assert error_messages == []
    assert any('已停止' in m for m in info_messages)
