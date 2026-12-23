from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication

from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.gui.app_setting.notorious_hunt_setting_interface import NotoriousHuntCard

if TYPE_CHECKING:
    import pytest
    from test.conftest import TestContext


def test_ignores_invalid_times_until_a_number_is_entered(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    _app = QApplication.instance() or QApplication([])
    plan = ChargePlanItem(category_name='恶名狩猎', run_times=1, plan_times=2)
    card = NotoriousHuntCard(test_context, 0, plan)
    save = Mock()
    card.changed.connect(save)

    card.run_times_input.clear()
    card.plan_times_input.setText('-1')
    assert (plan.run_times, plan.plan_times) == (1, 2)
    save.assert_not_called()

    card.run_times_input.setText('0')
    card.plan_times_input.setText('3')
    assert (plan.run_times, plan.plan_times) == (0, 3)
    assert save.call_count == 2
