import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.utils.log_utils import log as od_log
from one_dragon.yolo.log_utils import log as yolo_log
from one_dragon_qt.view.app_run_interface import AppRunInterface


class _DemoApp:
    """执行即成功并留下一行运行日志的假应用。"""

    def execute(self) -> OperationResult:
        od_log.info('demo app running')
        return OperationResult(success=True, status='ok')


class _DemoFactory:
    app_id = 'demo'
    app_name = 'demo'
    default_group = False
    internal_app = True
    need_notify = False

    def create_application(self, instance_idx: int, group_id: str) -> _DemoApp:
        return _DemoApp()


def _pump_ui_events(rounds: int = 5) -> None:
    """把其它线程发到界面线程的排队信号处理完。"""
    app = QApplication.instance() or QApplication([])
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


@contextmanager
def _run_interface(
    init_side_effect: BaseException | None,
) -> Iterator[tuple[AppRunInterface, ApplicationRunContext]]:
    """构造接好真实运行上下文的运行界面。

    Args:
        init_side_effect: 控制器运行前初始化抛出的异常；传 None 时初始化成功。
    """
    ctx = MagicMock()
    run_context = ApplicationRunContext(ctx)
    ctx.run_context = run_context
    ctx.ready_for_application = True
    ctx.current_instance_idx = 99
    ctx.key_start_running = 'f9'
    ctx.controller.init_before_context_run.side_effect = init_side_effect
    ctx.controller.init_before_context_run.return_value = True
    run_context.registry_application(_DemoFactory())

    _app = QApplication.instance() or QApplication([])
    interface = AppRunInterface(ctx, 'demo', 'demo_run_interface', 'demo')
    interface._init_layout()  # 运行控件（状态文字 / 按钮 / 日志卡 / runner）在这里创建
    try:
        yield interface, run_context
    finally:
        # 日志卡构造时把接收器挂在两个日志器上，之后不会自行摘除；测试结束手动摘掉
        for logger in (od_log, yolo_log):
            logger.removeHandler(interface.log_card.receiver)


def test_init_failure_is_shown_in_log_card_and_run_not_started() -> None:
    """运行前初始化抛异常时：运行按未启动收口，报错连同堆栈显示在日志区，日志卡不留在运行态。"""
    with _run_interface(init_side_effect=OSError('ViGEmClient.dll')) as (interface, run_context):
        interface.run_app()
        interface.app_runner.wait()
        _pump_ui_events()

        assert interface.app_runner.run_result is not None
        assert interface.app_runner.run_result.finish_reason == RunFinishReason.NOT_STARTED
        assert run_context.is_context_stop
        assert not interface.log_card.is_running
        card_text = interface.log_card.toPlainText()
        assert '运行前初始化控制器失败' in card_text
        assert 'Traceback' in card_text
        assert 'ViGEmClient.dll' in card_text


def test_completed_run_shows_run_logs_and_stops_log_card(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """正常运行结束后日志卡回到停止态，运行期间的日志不会因为 START 事件晚于日志而丢失。"""
    # 测试基建默认把框架日志压到警告级，这里放行假应用的 INFO 运行日志
    with caplog.at_level(logging.INFO, logger='OneDragon'):
        with _run_interface(init_side_effect=None) as (interface, _):
            interface.run_app()
            interface.app_runner.wait()
            deadline = time.time() + 5
            while interface.log_card.is_running and time.time() < deadline:
                _pump_ui_events()

            assert interface.app_runner.run_result is not None
            assert interface.app_runner.run_result.finish_reason == RunFinishReason.COMPLETED
            assert not interface.log_card.is_running
            assert 'demo app running' in interface.log_card.toPlainText()
