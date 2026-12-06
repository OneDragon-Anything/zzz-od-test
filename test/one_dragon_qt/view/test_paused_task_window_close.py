from threading import Event
from unittest.mock import MagicMock

from one_dragon_qt.view.app_run_interface import AppRunInterface
from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication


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
        loop = QEventLoop()
        app.lastWindowClosed.connect(loop.quit)
        timeout = QTimer(loop)
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(3000)
        loop.exec()
        assert not window.isVisible()
        assert not page.app_runner.isRunning()
    finally:
        release.set()
        page.app_runner.wait(5000)
        window.close()
