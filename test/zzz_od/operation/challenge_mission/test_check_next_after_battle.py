from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

from test.harness.fixture_controller import fast_sleep

from zzz_od.operation.challenge_mission.check_next_after_battle import (
    ChooseNextOrFinishAfterBattle,
)
from zzz_od.operation.restore_charge import RestoreCharge

if TYPE_CHECKING:
    import pytest
    from test.conftest import TestContext


def test_free_retry_cancels_restore_charge_dialog(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    charge_config = SimpleNamespace(is_restore_charge_enabled=True)
    monkeypatch.setattr(test_context.run_context, 'get_config', Mock(return_value=charge_config))
    restore = Mock()
    monkeypatch.setattr(RestoreCharge, 'execute', restore)
    op = ChooseNextOrFinishAfterBattle(test_context, try_next=True, allow_restore_charge=False)
    op.last_screenshot = test_context.load_screen('恢复电量', '主弹窗')

    with fast_sleep(op):
        result = op.restore_charge()

    assert result.is_success
    assert result.status == '战斗结果-完成'
    assert not op.try_next
    restore.assert_not_called()
