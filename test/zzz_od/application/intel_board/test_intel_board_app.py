"""情报板委托的战败退出和胜利结算回归测试。"""

from unittest.mock import Mock

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    WatchdogOperationMixin,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.application_run_record import AppRunRecord
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.intel_board.intel_board_app import CommissionType, IntelBoardApp
from zzz_od.application.intel_board.intel_board_run_record import IntelBoardRunRecord


class _IntelBoardInBattle(WatchdogOperationMixin, IntelBoardApp):
    watchdog_max_rounds = 40

    def _init_network(self) -> None:
        super()._init_network()
        self._current_node = self._node_map['战斗中']


@pytest.fixture
def run_record(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> Mock:
    record = Mock(spec=IntelBoardRunRecord, notorious_hunt_count=2, expert_challenge_count=3)
    monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=record))
    return record


def test_defeat_retreats_without_counting_commission(
    test_context: TestContext,
    monkeypatch: pytest.MonkeyPatch,
    run_record: Mock,
) -> None:
    controller = FixtureController(test_context)
    controller.set_phases([
        {'frame': ('情报板', '委托战败'), 'exit': ('on_click_in', '战斗画面', '战斗结果-撤退')},
        {'frame': ('大世界', '普通')},
    ])
    monkeypatch.setattr(test_context, 'controller', controller)
    monkeypatch.setattr(test_context.auto_battle_context, 'last_check_end_result', '普通战斗-撤退')
    monkeypatch.setattr(test_context.auto_battle_context, 'stop_auto_battle', Mock())
    op = _IntelBoardInBattle(test_context)
    op.current_commission_type = CommissionType.NOTORIOUS_HUNT

    enter_running_state(test_context)
    try:
        with fast_sleep(op):
            result = op.execute()
    finally:
        reset_running_state(test_context, op)

    assert not result.success
    assert result.status == '委托战斗失败'
    assert controller.phase_idx == 1
    assert len(controller.recorded_clicks) == 1
    assert run_record.notorious_hunt_count == 2
    assert run_record.expert_challenge_count == 3
    run_record.update_status.assert_called_with(AppRunRecord.STATUS_FAIL)


def test_defeat_exit_click_waits_for_return(
    test_context: TestContext,
    monkeypatch: pytest.MonkeyPatch,
    run_record: Mock,
) -> None:
    op = IntelBoardApp(test_context)
    monkeypatch.setattr(op, 'check_and_update_current_screen', Mock(return_value=None))
    monkeypatch.setattr(op, 'round_by_find_area', Mock(return_value=op.round_retry()))
    click = Mock(return_value=op.round_success('战斗结果-退出'))
    monkeypatch.setattr(op, 'round_by_find_and_click_area', click)

    result = op.exit_after_defeat()

    assert result.result == OperationRoundResultEnum.WAIT
    assert click.call_args.kwargs['area_name'] == '战斗结果-退出'


def test_victory_settles_and_counts_commission(
    test_context: TestContext,
    monkeypatch: pytest.MonkeyPatch,
    run_record: Mock,
) -> None:
    op = _IntelBoardInBattle(test_context)
    op.current_commission_type = CommissionType.NOTORIOUS_HUNT
    op._init_network()
    monkeypatch.setattr(test_context.auto_battle_context, 'last_check_end_result', '普通战斗-完成')
    monkeypatch.setattr(test_context.auto_battle_context, 'stop_auto_battle', Mock())
    monkeypatch.setattr(op, 'round_by_ocr', Mock(return_value=op.round_success('周期内可获取')))

    settlement = op._get_next_node(op.auto_battle())
    result = settlement.op_method(op)

    assert result.status == '结算完成'
    assert run_record.notorious_hunt_count == 3
    assert run_record.expert_challenge_count == 3
