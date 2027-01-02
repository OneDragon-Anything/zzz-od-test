from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.utils.log_utils import log
from zzz_od.gui.view.schedule.history_interface import HistoryInterface
from zzz_od.gui.view.schedule.run_interface import RunInterface
from zzz_od.schedule.history import RunHistory
from zzz_od.schedule.model import Plan

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def service() -> Iterator[Mock]:
    app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
    history = RunHistory(Mock())
    service = Mock(history=history, plans=(), running=False, paused=False)
    service.apps.return_value = {'one_dragon': '一条龙', 'daily': '日常'}
    yield service
    history.shutdown()
    app.processEvents()


def test_running_controls_and_live_log_filters(service: Mock) -> None:
    page = RunInterface(service)
    page.on_interface_shown()
    page.app.setValue('daily')
    page.start.click()
    plan = service.run_manual.call_args.args[0]
    assert plan.app_id == 'daily'
    service.running = True
    service.history.begin(plan, '手动')
    log.info('普通消息')
    log.debug('调试消息')
    log.warning('警告消息')
    page.on_interface_shown()
    assert page.start.isHidden() and not page.pause.isHidden()
    assert '调试消息' not in page.logs.text.toPlainText()
    page.logs.filters.button(1).click()
    assert '调试消息' in page.logs.text.toPlainText()
    page.logs.filters.button(2).click()
    assert '普通消息' not in page.logs.text.toPlainText()
    log.warning('追加消息')
    page.pause.click()
    page.stop.click()
    service.pause_resume.assert_called_once()
    service.stop.assert_called_once()
    shown = page.logs.text.toPlainText()
    assert shown.count('警告消息') == 1 and shown.count('追加消息') == 1
    service.running = False
    service.history.finish('stopped')
    page.on_interface_shown()
    page.details.click()
    service.show_history.emit.assert_called_once_with(service.history.records[0].id)
    page.on_interface_hidden()
    page.deleteLater()


def test_in_game_log_only_controls_log_panel(service: Mock) -> None:
    page = RunInterface(service)
    manager = Mock()
    page.overlay_manager = manager
    manager.config.display_mode = 'debug'
    manager.config.hud_log_enabled = True
    page.on_interface_shown()
    assert page.overlay.isChecked()
    manager.reload_config.assert_not_called()
    page.overlay.setChecked(False)
    assert not manager.config.hud_log_enabled and manager.config.display_mode == 'debug'
    manager.reload_config.assert_called_once()
    page.on_interface_hidden()
    page.deleteLater()


def test_history_selection_filter_and_rerun(service: Mock) -> None:
    plan = Plan(name='晨间计划')
    service.plans = (plan,)
    service.history.begin(plan, '按时')
    service.history.finish('timeout')
    service.history.begin(Plan(name='日常', app_id='daily'), '手动')
    service.history.finish('success')
    page = HistoryInterface(service)
    page.on_interface_shown()
    page.rerun.click()
    assert service.run_manual.call_args.args[0].app_id == 'daily'
    page.results.setCurrentIndex(2)
    assert '晨间计划' in page.logs.text.toPlainText()
    page.rerun.click()
    service.start.assert_called_once_with(plan.id)
    page.results.setCurrentIndex(4)
    assert page.detail.isHidden() and not page.empty.isHidden()
    page.select_record(service.history.records[0].id)
    assert '日常' in page.logs.text.toPlainText() and not page.detail.isHidden()
    page.on_interface_hidden()
    page.deleteLater()
