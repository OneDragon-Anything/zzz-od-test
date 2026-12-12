"""普通控制器的 Operation 截图契约，在各平台执行。"""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_node import OperationNode
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum


def test_controller_without_capture_policy_still_runs_node_on_empty_frame():
    controller = object.__new__(ControllerBase)
    controller.screenshot = Mock(return_value=(1.0, None))
    op = Operation(SimpleNamespace(controller=controller))
    handle = Mock(return_value=op.round_success())
    op._current_node = OperationNode('检查', handle)

    assert op._execute_one_round().is_success
    handle.assert_called_once_with(op)
    controller.screenshot.assert_called_once()


def test_default_controller_exposes_optional_frame_on_nested_read():
    controller = ControllerBase()
    first = np.zeros((2, 3, 3), dtype=np.uint8)
    controller.get_screenshot = Mock(side_effect=[first, None])
    op = Operation(SimpleNamespace(controller=controller))

    def read_again(current):
        assert current.last_screenshot is first
        _, nested = controller.screenshot()
        assert nested is None
        return current.round_success()

    op._current_node = OperationNode('节点内再次截图', read_again)
    assert op._execute_one_round().is_success
    assert controller.get_screenshot.call_count == 2


def test_entry_can_probe_without_frame_inside_a_game_node(monkeypatch):
    controller = ControllerBase()
    controller.retry_on_missing_frame = True
    other = ControllerBase()
    other.retry_on_missing_frame = True
    ctx = SimpleNamespace(controller=controller)
    entry = Operation(ctx, need_check_game_win=False)
    entry._current_node = OperationNode('等待入场', lambda step: step.round_success())
    outer = Operation(ctx)
    monkeypatch.setattr(outer, '_after_round_wait', lambda **_: None)

    def recheck_frame(step):
        assert entry._execute_one_round().is_success
        assert entry.last_screenshot is None
        assert other.screenshot()[1] is None
        controller.screenshot()  # 离开入场节点，外层的有效帧要求恢复。
        return step.round_success()

    outer._current_node = OperationNode('游戏中', recheck_frame, screenshot_before_round=False)
    assert outer._execute_one_round().result == OperationRoundResultEnum.RETRY
    assert controller.screenshot()[1] is None
