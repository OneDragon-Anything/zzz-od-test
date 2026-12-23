from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

from test.harness.fixture_controller import fast_sleep

from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
from zzz_od.operation.restore_charge import RestoreCharge

if TYPE_CHECKING:
    import pytest
    from test.conftest import TestContext


def test_impossible_remaining_times_fall_back_to_record(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = SimpleNamespace(left_times=2)
    monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=record))
    monkeypatch.setattr(test_context.run_context, 'get_config', Mock())
    monkeypatch.setattr(test_context.ocr, 'run_ocr_single_line', Mock(return_value='21'))
    op = NotoriousHunt(test_context, ChargePlanItem(plan_times=3))
    op.last_screenshot = test_context.load_screen('恢复电量', '主弹窗')

    with fast_sleep(op):
        first = op.decide_notorious_hunt()
        op.node_retry_times = op.node_max_retry_times
        last = op.decide_notorious_hunt()

    assert first.status == '未识别到剩余次数'
    assert last.is_success
    assert op.can_run_times == record.left_times == 2


def test_charge_mode_keeps_restore_behavior(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = SimpleNamespace(left_times=1)
    monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=record))
    charge_config = SimpleNamespace(is_restore_charge_enabled=True)
    monkeypatch.setattr(test_context.run_context, 'get_config', Mock(return_value=charge_config))
    restore = Mock(return_value=OperationResult(True, RestoreCharge.STATUS_RESTORE_SUCCESS))
    monkeypatch.setattr(RestoreCharge, 'execute', restore)
    op = NotoriousHunt(test_context, ChargePlanItem(), use_charge_power=True)
    op.last_screenshot = test_context.load_screen('恢复电量', '主弹窗')

    assert op.click_next().status == NotoriousHunt.STATUS_CHARGE_NOT_ENOUGH
    assert op.restore_charge().status == RestoreCharge.STATUS_RESTORE_SUCCESS
    restore.assert_called_once()

    charge_config.is_restore_charge_enabled = False
    assert op.restore_charge().status == NotoriousHunt.STATUS_CHARGE_NOT_ENOUGH
    assert restore.call_count == 1
    assert record.left_times == 1
