"""调查战略列表自动滚动时，按节点预算重试，使用新截图选择和确认。"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.hollow_zero.lost_void.lost_void_app import LostVoidApp


@pytest.fixture
def strategy(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidApp:
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('迷失之地-调查战略选择', '自动滚动后')}])
    ctrl.click = Mock(return_value=True)
    ctrl.drag_to = Mock(return_value=True)
    monkeypatch.setattr(test_context, 'controller', ctrl)
    config = SimpleNamespace(chase_new_mode=True, module_name='测试', investigation_strategy='鸣徽狂热战略')
    monkeypatch.setattr(test_context.lost_void, 'challenge_config', config)
    op = LostVoidApp(test_context)
    op.need_check_game_win = False
    op._init_network()
    op._current_node = op._node_map['选择调查战略']
    op.screenshot()
    return op


@pytest.mark.parametrize('motion', ['缺失', '模糊'])
def test_fresh_frame_after_scroll(strategy: LostVoidApp, motion: str) -> None:
    """第一张模拟自动滚动，第二张给出原图空圈。首帧不得产生任何输入。"""
    ctrl = strategy.ctx.controller
    during = strategy.last_screenshot.copy()
    row = during[206:358]
    row[:] = 0 if motion == '缺失' else cv2.blur(row, (145, 1))
    with fast_sleep(strategy):
        strategy.last_screenshot = during
        first = strategy.choose_strategy()
        assert first.result == OperationRoundResultEnum.RETRY
        ctrl.drag_to.assert_not_called()
        ctrl.click.assert_not_called()
        second = strategy._execute_one_round()
    assert second.status == '确定'
    assert ctrl.click.call_count == 2
    selected, confirmed = (call.args[0] for call in ctrl.click.call_args_list)
    assert 930 <= selected.x <= 1510 and 250 <= selected.y <= 500
    assert 900 < confirmed.x < 1010 and 960 < confirmed.y < 1030
    ctrl.drag_to.assert_not_called()


def test_retry_limit_on_empty_list(strategy: LostVoidApp) -> None:
    """运行真实的重试循环，避免把找不到轮廓改成无上限等待。"""
    ctrl = strategy.ctx.controller
    empty = np.zeros_like(strategy.last_screenshot)
    limit = strategy._current_node.node_max_retry_times
    ctrl.screenshot = Mock(side_effect=[(float(i + 1), empty) for i in range(limit + 1)])
    enter_running_state(strategy.ctx)
    try:
        with (
            fast_sleep(strategy),
            patch.object(strategy, '_init_before_execute'),
            patch.object(strategy, 'after_operation_done'),
            patch.object(strategy, '_get_next_node', return_value=None),
        ):
            result = Operation.execute(strategy)
    finally:
        reset_running_state(strategy.ctx, strategy)
    assert not result.success and '调查战略' in result.status
    assert ctrl.screenshot.call_count == limit + 1
    ctrl.drag_to.assert_not_called()
    ctrl.click.assert_not_called()


@pytest.mark.parametrize('missing_capture', [False, True])
def test_confirmation_disappears_after_selection(strategy: LostVoidApp, missing_capture: bool) -> None:
    ctrl = strategy.ctx.controller
    frame = None if missing_capture else np.zeros_like(strategy.last_screenshot)
    ctrl.screenshot = Mock(return_value=(123.0, frame))
    with fast_sleep(strategy):
        result = strategy.choose_strategy()
    assert result.result == OperationRoundResultEnum.RETRY
    ctrl.click.assert_called_once()
    ctrl.drag_to.assert_not_called()


def test_no_level_frame_still_selects_and_confirms(strategy: LostVoidApp) -> None:
    ctrl = strategy.ctx.controller
    with fast_sleep(strategy):
        result = strategy.choose_strategy()
    assert result.status == '确定'
    assert ctrl.click.call_count == 2
    ctrl.drag_to.assert_not_called()


def test_named_strategy_keeps_ocr_route(strategy: LostVoidApp) -> None:
    strategy.ctx.lost_void.challenge_config.chase_new_mode = False
    with (
        patch.object(strategy, '_choose_strategy_by_ocr', return_value=strategy.round_success('按名称')) as named,
        patch.object(strategy.ctx.cv_service, 'run_pipeline') as pipeline,
    ):
        assert strategy.choose_strategy().status == '按名称'
    named.assert_called_once()
    pipeline.assert_not_called()
