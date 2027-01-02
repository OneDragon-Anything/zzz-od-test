from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt, QTime
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from zzz_od.gui.view.schedule.plan_dialog import MinuteSpinBox, PlanDialog
from zzz_od.schedule.model import Plan

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def window() -> Iterator[QWidget]:
    app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
    parent = QWidget()
    parent.resize(1100, 700)
    yield parent
    parent.close()
    parent.deleteLater()
    app.processEvents()


def test_timeout_edits_only_digits_and_steps_one_minute(window: QWidget) -> None:
    box = MinuteSpinBox()
    box.setParent(window)
    suffix = box.suffix()
    box.selectAll()
    assert box.lineEdit().selectedText() == '0'
    QTest.keyClicks(box, '4x+7.8,')
    assert box.text() == f'478{suffix}'
    QTest.keyClick(box, Qt.Key.Key_Up)
    assert box.value() == 479
    box.downButton.click()
    assert box.value() == 478
    box.selectAll()
    QTest.keyClicks(box, '0')
    QTest.keyClick(box, Qt.Key.Key_Down)
    assert box.text() == f'0{suffix}'


def test_timed_plan_requires_weekdays_and_allows_midnight(window: QWidget) -> None:
    service = Mock(plans=())
    service.apps.return_value = {Plan().app_id: '一条龙', 'charge': '体力计划'}
    dialog = PlanDialog(service, window)
    dialog.time.setTime(QTime(0, 0))
    dialog.app.setValue('charge')
    for day in dialog.days:
        day.setChecked(False)
    assert not dialog.validate()
    service.save.assert_not_called()
    dialog.days[6].setChecked(True)
    assert dialog.validate()
    saved = service.save.call_args.args[0]
    assert (saved.at, saved.weekdays, saved.app_id) == ('00:00', (6,), 'charge')


def test_chain_cannot_select_descendants_and_requires_existing_file(window: QWidget, tmp_path: Path) -> None:
    root = Plan()
    child = Plan(parent_id=root.id)
    other = Plan()
    service = Mock(plans=(root, child, Plan(parent_id=child.id), other))
    service.apps.return_value = {root.app_id: '一条龙'}
    dialog = PlanDialog(service, window, root)
    dialog.mode.setValue(True)
    assert dialog.time.isHidden() and not dialog.predecessor.isHidden()
    assert dialog.predecessor.count() == 1 and dialog.predecessor.itemData(0) == other.id
    assert not dialog.validate()
    dialog.predecessor.setValue(other.id)
    dialog.target.setValue(True)
    dialog.wait_exit.setValue(False)
    program = tmp_path / '外部 程序.bat'
    dialog.path.setText(f'"{program}"')
    assert not dialog.validate()
    service.save.assert_not_called()
    program.touch()
    dialog.terminate.setText('first.exe， second.exe')
    dialog.notify.setChecked(True)
    assert dialog.validate()
    service.save.assert_called_once_with(replace(
        root, parent_id=other.id, program=str(program), wait_exit=False,
        terminate=('first.exe', 'second.exe'), notify=True,
    ))


def test_stale_editor_cannot_recreate_a_deleted_plan(window: QWidget) -> None:
    plan = Plan()
    service = Mock(plans=(plan,))
    service.apps.return_value = {plan.app_id: '一条龙'}
    dialog = PlanDialog(service, window, plan)
    service.plans = ()
    assert not dialog.validate()
    service.save.assert_not_called()
