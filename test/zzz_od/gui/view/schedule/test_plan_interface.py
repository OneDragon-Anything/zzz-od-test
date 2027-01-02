from __future__ import annotations

from dataclasses import replace
from unittest.mock import Mock, call, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qfluentwidgets import RoundMenu

from one_dragon_qt.widgets.label import EllipsisLabel
from zzz_od.gui.view.schedule.plan_interface import PlanInterface, PlanRow, WeekPreview
from zzz_od.schedule.model import Plan


def test_week_preview_excludes_chains_and_disabled_tasks_and_keeps_row_actions() -> None:
    app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
    timed = Plan(name='日常', weekdays=(0, 6))
    chain = Plan(name='后续', parent_id=timed.id)
    disabled = Plan(name='已禁用', enabled=False)
    service = Mock(plans=(timed, chain, disabled), stop_current=True, continue_on_failure=False)
    service.apps.return_value = {timed.app_id: '一条龙'}
    page = PlanInterface(service)
    page.on_interface_shown()
    try:
        preview = page.findChild(WeekPreview)
        tags = preview.findChildren(EllipsisLabel)
        assert len(tags) == len(timed.weekdays)
        assert all(timed.name in tag.toolTip() for tag in tags)
        service.set_policies.assert_not_called()
        page.conflict.setValue(False)
        page.failure.setValue(True)
        assert service.set_policies.call_args_list == [call(False, False), call(False, True)]

        row = page.findChildren(PlanRow)[-1]
        with patch.object(page, '_edit') as edit, patch.object(page, '_delete') as delete:
            QTest.mouseDClick(row, Qt.MouseButton.LeftButton)
            edit.assert_called_once_with(disabled)
            service.start.assert_not_called()
            row.findChild(RoundMenu).actions()[0].trigger()
            delete.assert_called_once_with(disabled)
        row.run.emit()
        service.start.assert_called_once_with(disabled.id)
        row.switch.toggleChecked()
        service.save.assert_called_once_with(replace(disabled, enabled=True))
    finally:
        page.on_interface_hidden()
        page.deleteLater()
        app.processEvents()
