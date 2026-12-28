import json
import sys
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from test.harness.fixture_controller import fast_sleep

from one_dragon.base.config.one_dragon_config import InstanceRun, OneDragonInstance
from one_dragon.base.operation.application import (
    application_const,
    application_run_context,
)
from one_dragon.base.operation.application.application_group_config import (
    ApplicationGroupConfigItem,
)
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from one_dragon.base.operation.one_dragon_app import OneDragonApp
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.launcher.application_launcher import ApplicationLauncher


def _register(ctx: MagicMock, app: MagicMock, done: bool = False) -> SimpleNamespace:
    factory = SimpleNamespace(
        app_id=app.app_id,
        app_name=app.op_name,
        internal_app=False,
        default_group=True,
        need_notify=False,
        create_application=MagicMock(return_value=app),
        get_run_record=MagicMock(return_value=MagicMock(is_done=True) if done else None),
    )
    ctx.run_context.registry_application(factory)
    return factory


@pytest.fixture
def launcher_context(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    ctx = MagicMock(ready_for_application=True, is_game_window_ready=True, debug_trace_bus=None)
    ctx.controller.screenshot.return_value = (0.0, None)
    ctx.controller.init_before_context_run.return_value = True
    ctx.notify_config.enable_notify = False
    ctx.game_account_config.is_different_game_path.return_value = False
    ctx.run_context = ApplicationRunContext(ctx)
    monkeypatch.setattr(ctx.run_context.event_bus, 'dispatch_event', MagicMock())

    instances = [OneDragonInstance(2, '账号二', True, True), OneDragonInstance(1, '账号一', False, True)]
    ctx.one_dragon_config.instance_list = instances
    ctx.one_dragon_config.instance_list_in_od = instances
    ctx.one_dragon_config.instance_run = InstanceRun.ALL.value.value

    def switch_instance(instance_idx: int) -> None:
        # 持久账号实例编号，按切换节点本轮传入的目标取值。
        ctx.current_instance_idx = instance_idx
        ctx.one_dragon_config.current_active_instance = next(i for i in instances if i.idx == instance_idx)

    switch_instance(2)
    ctx.switch_instance.side_effect = switch_instance
    switch_account = MagicMock()
    switch_account.execute.return_value = OperationResult(success=True)
    factory = _register(ctx, MagicMock(app_id=application_const.ONE_DRAGON_APP_ID, op_name='一条龙'))
    factory.create_application.return_value = OneDragonApp(ctx, op_to_switch_account=switch_account)
    monkeypatch.setattr(ApplicationLauncher, 'create_context', lambda self: ctx)
    return ctx


def _stub_app(ctx: MagicMock, app_id: str, name: str, done: bool = False) -> MagicMock:
    app = MagicMock(app_id=app_id, op_name=name)
    _register(ctx, app, done=done)
    return app


def _run_cli(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr(sys, 'argv', ['一条龙', *args])
    with fast_sleep():
        try:
            ApplicationLauncher().run()
        except SystemExit as exc:
            return exc.code
    return 0


@pytest.mark.parametrize('first_success', [False, True], ids=['应用失败后继续', '全组成功'])
def test_run_report_tracks_enabled_apps_and_accounts(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first_success: bool,
) -> None:
    ctx = launcher_context
    report_path = tmp_path / '运行 报告' / '结果.json'
    snapshots: list[dict[str, Any]] = []
    ctx.init_async.side_effect = lambda: snapshots.append(json.loads(report_path.read_text(encoding='utf-8')))

    def execute_mail() -> OperationResult:
        snapshots.append(json.loads(report_path.read_text(encoding='utf-8')))
        return OperationResult(first_success, '测试结果')

    mail = _stub_app(ctx, 'mail', '邮件')
    mail.execute.side_effect = execute_mail
    claim = _stub_app(ctx, 'claim', '领取')
    claim.execute.return_value = OperationResult(success=True)
    done = _stub_app(ctx, 'done', '已做', done=True)
    disabled = _stub_app(ctx, 'disabled', '未启用')
    items = [ApplicationGroupConfigItem(app.app_id, app is not disabled) for app in (mail, claim, done, disabled)]
    for item in items:
        item.app_name = ctx.run_context.get_application_name(item.app_id)
    ctx.app_group_manager.get_group_config.return_value = SimpleNamespace(app_list=items)

    assert _run_cli(monkeypatch, '--result', str(report_path)) == (0 if first_success else 1)

    initial, first_running, second_running = snapshots
    assert (initial['status'], initial['ended_at'], initial['instances']) == ('running', None, [])
    assert [app['status'] for app in first_running['instances'][0]['apps']] == ['running', 'pending', 'pending']
    assert [i['index'] for i in second_running['instances']] == [2, 1]
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert (report['schema'], report['status'], report['message']) == (1, 'completed', None)
    assert datetime.fromisoformat(report['started_at']).utcoffset() is not None
    assert datetime.fromisoformat(report['ended_at']).utcoffset() is not None
    assert [(i['index'], i['name']) for i in report['instances']] == [(2, '账号二'), (1, '账号一')]
    for instance in report['instances']:
        mail_result, claim_result, done_result = instance['apps']
        assert (mail_result['id'], mail_result['name']) == ('mail', '邮件')
        assert (mail_result['status'], mail_result['message']) == (
            ('success', None) if first_success else ('failed', '测试结果')
        )
        assert claim_result['status'] == 'success'
        assert done_result['status'] == 'already_done'
    done.execute.assert_not_called()
    disabled.execute.assert_not_called()


def test_stopped_report_leaves_unreached_apps_pending(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    ctx = launcher_context
    running = _stub_app(ctx, 'running', '执行中')
    pending = _stub_app(ctx, 'pending', '未轮到')

    def stop() -> OperationResult:
        ctx.run_context.stop_running()
        return OperationResult(success=False, status='人工结束')

    running.execute.side_effect = stop
    ctx.app_group_manager.get_group_config.return_value = SimpleNamespace(app_list=[
        SimpleNamespace(app_id=app.app_id, app_name=app.op_name, enabled=True)
        for app in (running, pending)
    ])
    report_path = tmp_path / '停止.json'

    assert _run_cli(monkeypatch, '--result', str(report_path)) == 1

    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert report['status'] == 'stopped'
    instance, = report['instances']
    stopped_result, pending_result = instance['apps']
    assert (stopped_result['status'], stopped_result['message']) == ('stopped', '人工结束')
    assert stopped_result['started_at'] and stopped_result['ended_at']
    assert (pending_result['status'], pending_result['started_at'], pending_result['ended_at']) == ('pending', None, None)
    pending.execute.assert_not_called()


@pytest.mark.parametrize('args, report_requested, exit_code', [
    (['--instance', '999'], True, 1),
    ([], True, 1),
    ([], False, 0),
], ids=['账号无效', '启动失败', '原退出行为'])
def test_not_started_report_and_exit_code(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    args: list[str], report_requested: bool, exit_code: int,
) -> None:
    ctx = launcher_context
    ctx.controller.init_before_context_run.return_value = False
    monkeypatch.chdir(tmp_path)
    report_path = tmp_path / '未启动.json'
    if report_requested:
        args = [*args, '--result', report_path.name]

    assert _run_cli(monkeypatch, *args) == exit_code

    if report_requested:
        report = json.loads(report_path.read_text(encoding='utf-8'))
        assert (report['status'], report['instances']) == ('not_started', [])
        assert report['message'] and report['ended_at']
    else:
        assert list(tmp_path.glob('*.json')) == []
        assert ctx.run_context.run_report is None
    ctx.after_app_shutdown.assert_called_once_with()
    ctx.app_group_manager.get_group_config.assert_not_called()


def test_shutdown_exception_preserves_first_finish(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    launcher_context.after_app_shutdown.side_effect = AttributeError('控制器尚未初始化')
    report_path = tmp_path / '未启动.json'

    with pytest.raises(AttributeError, match='控制器尚未初始化'):
        _run_cli(monkeypatch, '--instance', '999', '--result', str(report_path))

    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert (report['status'], report['message']) == ('not_started', '未找到有效的实例')


def test_legacy_arguments_without_result(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    app = _stub_app(launcher_context, 'mail', '邮件')
    app.execute.return_value = OperationResult(success=True)
    launcher_context.app_group_manager.get_group_config.return_value = SimpleNamespace(
        app_list=[ApplicationGroupConfigItem(app.app_id, enabled=True)],
    )
    monkeypatch.chdir(tmp_path)
    args = Namespace(instance='', close_game=False, shutdown=None, hibernate=False, sleep=False)

    with fast_sleep():
        ApplicationLauncher().main(args)

    app.execute.assert_called()
    assert launcher_context.run_context.last_run_result.finish_reason == RunFinishReason.COMPLETED
    assert launcher_context.run_context.run_report is None
    assert list(tmp_path.rglob('*.json')) == []


def test_context_setup_interrupt_stops_report(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    interrupt = KeyboardInterrupt()
    launcher_context.init_async.side_effect = interrupt
    report_path = tmp_path / '停止.json'

    with pytest.raises(KeyboardInterrupt) as caught:
        _run_cli(monkeypatch, '--result', str(report_path))

    assert caught.value is interrupt
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert (report['status'], report['message']) == ('stopped', '运行已停止')
    assert report['ended_at'] is not None


def test_initialization_wait_interrupt_stops_report(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    interrupt = KeyboardInterrupt()
    launcher_context.ready_for_application = False
    monkeypatch.setattr(application_run_context, 'time', SimpleNamespace(
        time=MagicMock(return_value=0), sleep=MagicMock(side_effect=interrupt),
    ))
    report_path = tmp_path / '停止.json'

    with pytest.raises(KeyboardInterrupt) as caught:
        _run_cli(monkeypatch, '--result', str(report_path))

    assert caught.value is interrupt
    report = json.loads(report_path.read_text(encoding='utf-8'))
    assert (report['status'], report['message']) == ('stopped', '运行已停止')
    assert report['ended_at'] is not None


@pytest.mark.parametrize('report_requested', [True, False], ids=['有报告', '无报告'])
def test_task_interrupt_propagates_and_stops_run(
    launcher_context: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, report_requested: bool,
) -> None:
    interrupt = KeyboardInterrupt()
    app = _stub_app(launcher_context, 'mail', '邮件')
    app.execute.side_effect = interrupt
    launcher_context.app_group_manager.get_group_config.return_value = SimpleNamespace(
        app_list=[ApplicationGroupConfigItem(app.app_id, enabled=True)],
    )
    report_path = tmp_path / '停止.json'
    args = ['--result', str(report_path)] if report_requested else []

    with pytest.raises(KeyboardInterrupt) as caught:
        _run_cli(monkeypatch, *args)

    assert caught.value is interrupt
    run_context = launcher_context.run_context
    assert run_context.is_context_stop
    assert run_context.last_run_result.finish_reason == RunFinishReason.STOPPED
    if report_requested:
        report = json.loads(report_path.read_text(encoding='utf-8'))
        assert (report['status'], report['message']) == ('stopped', '运行已停止')
        assert report['ended_at'] is not None
        instance, = report['instances']
        task, = instance['apps']
        assert task['status'] == 'stopped'
        assert task['ended_at'] is not None
