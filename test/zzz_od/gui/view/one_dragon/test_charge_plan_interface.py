from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication

from zzz_od.application.charge_plan.charge_plan_config import (
    ChargePlanConfig,
    ChargePlanItem,
)
from zzz_od.gui.view.one_dragon.charge_plan_interface import ChargePlanCard

if TYPE_CHECKING:
    import pytest
    from test.conftest import TestContext


def test_ignores_invalid_times_until_a_number_is_entered(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    _app = QApplication.instance() or QApplication([])
    plan = ChargePlanItem(run_times=1, plan_times=2)
    card = ChargePlanCard(test_context, 0, plan, Mock(spec=ChargePlanConfig))
    save = Mock()
    card.changed.connect(save)

    card.run_times_input.setText('1.5')
    card.plan_times_input.clear()
    assert (plan.run_times, plan.plan_times) == (1, 2)
    save.assert_not_called()

    card.run_times_input.setText('0')
    card.plan_times_input.setText('3')
    assert (plan.run_times, plan.plan_times) == (0, 3)
    assert save.call_count == 2
