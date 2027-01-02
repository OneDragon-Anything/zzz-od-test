from __future__ import annotations

from time import monotonic
from typing import TYPE_CHECKING
from unittest.mock import Mock, call

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    RunFinishReason,
)
from zzz_od.gui.view.schedule.plan_interface import PlanRow
from zzz_od.gui.view.schedule.schedule_interface import ScheduleInterface
from zzz_od.schedule.config import ScheduleConfig
from zzz_od.schedule.effects import ExecutionEffects
from zzz_od.schedule.execution import ExecutionEngine
from zzz_od.schedule.history import RunHistory
from zzz_od.schedule.model import Plan
from zzz_od.schedule.service import ScheduleService

if TYPE_CHECKING:
    from pathlib import Path


def test_plan_run_history_and_rerun_share_the_same_chain(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
    ctx = Mock(ready_for_application=True)
    ctx.run_context = ApplicationRunContext(ctx)
    history = RunHistory(ctx, tmp_path / 'history')
    run = Mock(return_value=RunFinishReason.COMPLETED)
    engine = ExecutionEngine(ctx, history, ExecutionEffects(run_app=run))
    backend = Mock()
    service = ScheduleService(ctx, ScheduleConfig(tmp_path / 'plans.yml'), history, engine, lambda: backend)
    page = ScheduleInterface(service)

    def wait_idle() -> None:
        end = monotonic() + 4
        while service.running:
            assert monotonic() < end
            QTest.qWait(10)

    try:
        service.ready()
        page.on_interface_shown()
        root = Plan(name='清晨')
        child = Plan(parent_id=root.id, app_id='daily', name='后续')
        service.save(root)
        service.save(child)
        backend.apply.assert_called_once_with(root.id, root)
        page.stacked_widget.setCurrentWidget(page.plan_interface)
        assert root.name in page.upcoming.toolTip()
        page.plan_interface.findChildren(PlanRow)[0].run.emit()
        assert page.stacked_widget.currentWidget() == page.run_interface
        wait_idle()
        page.run_interface.on_interface_shown()
        page.run_interface.details.click()
        assert page.stacked_widget.currentWidget() == page.history_interface
        assert child.name in page.history_interface.name.toolTip()
        service.show_history.emit(history.records[-1].id)
        page.history_interface.rerun.click()
        assert page.stacked_widget.currentWidget() == page.run_interface
        wait_idle()
        assert run.call_args_list == [call(root.app_id), call(child.app_id)] * 2
        assert [r.source for r in reversed(history.records)] == ['手动', '链式'] * 2
    finally:
        page.on_interface_hidden()
        page.deleteLater()
        app.processEvents()
        service.shutdown()
        ctx.run_context.after_app_shutdown()
