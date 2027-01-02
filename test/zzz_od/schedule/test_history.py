from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from one_dragon.base.debug.fault_records import bind_run_context
from one_dragon.base.operation import application_base
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from one_dragon.base.operation.application_base import Application
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.utils.log_utils import log
from zzz_od.schedule.history import RunHistory
from zzz_od.schedule.model import Plan

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Iterator[ApplicationRunContext]:
    ctx = SimpleNamespace(controller=Mock(), ready_for_application=True, screen_loader=Mock())
    run = ctx.run_context = ApplicationRunContext(ctx)
    app = Application(ctx, app_id='daily', op_name='日常', use_factory_run_record=False)
    monkeypatch.setattr(run, 'get_application', Mock(return_value=app))
    monkeypatch.setattr(run, 'get_application_name', Mock(return_value='日常'))
    monkeypatch.setattr(run, 'is_app_registered', Mock(return_value=True))
    monkeypatch.setattr(application_base, 'begin_application_run', Mock(return_value='daily-run'))
    monkeypatch.setattr(application_base, 'end_run', Mock())
    monkeypatch.setattr(Operation, 'execute', Mock(return_value=OperationResult(True)))
    yield run
    run.after_app_shutdown()


def test_original_manual_runs_and_wrapped_runs_have_distinct_lifetimes(runtime: ApplicationRunContext) -> None:
    history = RunHistory(runtime.ctx)
    try:
        runtime.run_application('daily', 99, 'one_dragon')
        manual, = history.records
        assert (manual.source, manual.status) == ('手动', 'success')
        assert [(s.name, s.status) for s in manual.steps] == [('日常', 'success')]
        plan = Plan(name='清晨计划', app_id='daily')
        history.begin(plan, '按时')
        runtime.run_application('daily', 99, 'one_dragon')
        assert history.active.plan_id == plan.id
        history.skipped(Plan(), '按时', '已有任务')
        assert history.active.plan_id == plan.id
        history.finish('timeout')
        scheduled, skipped, original = history.records
        assert (scheduled.status, scheduled.source) == ('timeout', '按时')
        assert skipped.status == 'skipped' and original == manual
        assert '已有任务' in history.logs(skipped.id)[0]
        assert '已有任务' not in history.logs(scheduled.id)[0]
    finally:
        history.shutdown()


def test_manual_execution_excludes_concurrent_workers_and_survives_observer_error(
    runtime: ApplicationRunContext,
) -> None:
    runtime.run_observer = Mock()
    runtime.run_observer.on_run.side_effect = ValueError('记录错误')
    runtime.run_observer.on_step.side_effect = ValueError('步骤错误')
    with ThreadPoolExecutor(max_workers=1) as pool, runtime.run_guard:
        rejected = pool.submit(runtime.run_application, 'daily', 99, 'one_dragon').result(timeout=5)
        assert rejected.finish_reason == RunFinishReason.NOT_STARTED
        runtime.get_application.assert_not_called()
        assert runtime.run_application('daily', 99, 'one_dragon').finish_reason == RunFinishReason.COMPLETED


def test_group_steps_and_isolated_logs_survive_reopen(tmp_path: Path) -> None:
    group = SimpleNamespace(app_list=[
        SimpleNamespace(app_id='first', app_name='第一项', enabled=True),
        SimpleNamespace(app_id='second', app_name='第二项', enabled=True),
    ])
    ctx = SimpleNamespace(current_instance_idx=99, run_context=Mock(), app_group_manager=Mock())
    ctx.app_group_manager.get_one_dragon_group_config.return_value = group
    history = RunHistory(ctx, directory=tmp_path)
    try:
        history.begin(Plan(), '链式')
        history.on_step('group_one_dragon', '一条龙', 'group', None)
        history.on_step('first', '第一项', 'first-run', None)
        _, offset = history.logs(history.active.id)
        with bind_run_context('first-run'):
            log.debug('本次调试信息 token=private')
        with bind_run_context('other-run'):
            log.warning('其他运行的消息')
        with pytest.raises(ValueError):
            try:
                raise ValueError('异常详情')
            except ValueError:
                log.exception('发生错误')
                raise
        history.on_step('first', '第一项', 'first-run', 'fail')
        history.on_step('group_one_dragon', '一条龙', 'group', 'stopped')
        history.finish('stopped')
    finally:
        history.shutdown()
    (tmp_path / 'bad.json').write_text('{}', encoding='utf-8')
    reopened = RunHistory(ctx, directory=tmp_path)
    try:
        record, = reopened.records
        assert [step.status for step in record.steps] == ['failed', 'pending']
        log_delta, _ = reopened.logs(record.id, offset)
        assert '本次调试信息' in log_delta and 'ValueError: 异常详情' in log_delta
        assert 'private' not in log_delta and '其他运行的消息' not in log_delta
        assert '链式启动' not in log_delta
    finally:
        reopened.shutdown()
