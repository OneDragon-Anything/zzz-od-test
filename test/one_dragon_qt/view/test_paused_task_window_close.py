from threading import Event
from unittest.mock import MagicMock, PropertyMock

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from one_dragon_qt.view.app_run_interface import AppRunInterface
from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
from zzz_od.gui import app as gui


def _wait_for_close(app, window):
    # 嵌套事件循环可能收不到 lastWindowClosed，直接等当前窗口关闭。
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.start(3000)
    while window.isVisible() and timeout.isActive():
        app.processEvents(QEventLoop.ProcessEventsFlag.WaitForMoreEvents)
    assert not window.isVisible()


def test_closing_paused_task_waits_for_runner_to_finish(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    ctx = MagicMock()
    ctx.key_start_running, ctx.key_stop_running = "f9", "f10"
    ctx.run_context.run_status_text = "暂停中"
    ctx.run_context.is_context_stop = False
    started, release = Event(), Event()

    def run_task(**kwargs):
        started.set()
        release.wait(5)

    ctx.run_context.run_application.side_effect = run_task
    window = MainAppWindowBase(ctx, "test", ctx.project_config)
    page = AppRunInterface(ctx, "test", "test_task", "测试", parent=window)
    page.on_interface_shown()
    page.run_app()
    try:
        assert started.wait(5)
        assert not window.close()
        assert window.isVisible()
        ctx.run_context.stop_running.assert_called_once()
        ctx.run_context.is_context_stop = True
        # 下一次关窗仍须等线程实际结束，即使运行状态已经变为 STOP。
        assert not window.close()
        ctx.run_context.stop_running.assert_called_once()
        release.set()
        _wait_for_close(app, window)
        assert not page.app_runner.isRunning()
    finally:
        release.set()
        page.app_runner.wait(5000)
        window.close()


@pytest.mark.parametrize("runner_name", ["init_runner", "_check_version_runner"])
def test_close_processes_ui_events_until_startup_finishes(monkeypatch, runner_name):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    ctx = MagicMock()
    ctx.project_config.project_name = "test"
    response = Event()

    def wait_for_ui(*_):
        response.wait(5)

    ctx.init.side_effect = wait_for_ui
    monkeypatch.setattr(gui.CheckVersionRunner, "run", wait_for_ui)
    monkeypatch.setattr(gui.AppWindow, "create_sub_interface", MainAppWindowBase.create_sub_interface)
    monkeypatch.setattr(gui.AppWindow, "on_ctx_ready", lambda _: None)
    monkeypatch.setattr(gui.OverlayManager, "create", lambda *args, **kwargs: None)
    window = gui.AppWindow(ctx)
    window._launch_timer.stop()
    runner = getattr(window, runner_name)
    runner.start()
    try:
        assert not window.close()
        assert window.isVisible()
        # 模拟初始化在等主线程处理资源下载确认。
        QTimer.singleShot(0, response.set)
        _wait_for_close(app, window)
        assert response.is_set()
        assert not runner.isRunning()
    finally:
        response.set()
        runner.wait(5000)
        window.close()
        app.processEvents()


def test_declining_download_cancellation_withdraws_pending_close(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    ctx = MagicMock()
    window = MainAppWindowBase(ctx, "test", ctx.project_config)
    active = True
    monkeypatch.setattr(window.download_queue, "has_active_tasks", lambda: active)
    window._closing_after_cancel = True
    window._retry_task_close.start(0)
    observed = []

    def decline(*args):
        nonlocal active
        observed.append((window._retry_task_close.isActive(), window._closing_after_cancel))
        active = False  # A download may finish inside the modal event loop.
        app.processEvents()
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    try:
        assert not window.close()
        app.processEvents()
        assert observed == [(False, False)]
        assert window.isVisible()
    finally:
        active = False
        window.close()


@pytest.mark.parametrize("phase", ["waiting_for_context", "initializing_controller"])
def test_close_cancels_startup_without_executing_the_task(monkeypatch, phase):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    ctx = MagicMock()
    ctx.key_start_running, ctx.key_stop_running = "f9", "f10"
    ctx.current_instance_idx = 1
    reached, ready = Event(), Event()

    def context_ready():
        if phase == "waiting_for_context":
            reached.set()
            return ready.is_set()
        return True

    def init_controller():
        if phase == "initializing_controller":
            reached.set()
            return ready.wait(5)
        return True

    monkeypatch.setattr(type(ctx), "ready_for_application", PropertyMock(side_effect=context_ready), raising=False)
    ctx.controller.init_before_context_run.side_effect = init_controller
    ctx.run_context = ApplicationRunContext(ctx)
    factory = MagicMock(app_id="test")
    ctx.run_context.registry_application(factory)
    window = MainAppWindowBase(ctx, "test", ctx.project_config)
    page = AppRunInterface(ctx, "test", "test_task", "测试", parent=window)
    page.on_interface_shown()
    page.run_app()
    try:
        assert reached.wait(5)
        assert not window.close()
        if phase == "waiting_for_context":
            assert page.app_runner.wait(2000)  # Exit while the context is still unavailable.
            ctx.controller.init_before_context_run.assert_not_called()
        ready.set()
        assert page.app_runner.wait(5000)
        factory.create_application.return_value.execute.assert_not_called()
        assert ctx.run_context.is_context_stop
        expected = RunFinishReason.NOT_STARTED if phase == "waiting_for_context" else RunFinishReason.STOPPED
        assert page.app_runner.run_result.finish_reason == expected
        assert window.close()
        assert not window.isVisible()

        # Reusing the same runner for a later explicit start must still work.
        page.run_app()
        assert page.app_runner.wait(5000)
        factory.create_application.return_value.execute.assert_called_once_with()
        assert page.app_runner.run_result.finish_reason == RunFinishReason.COMPLETED
    finally:
        ready.set()
        page.app_runner.wait(5000)
        window.close()
        app.processEvents()
