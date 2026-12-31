"""有交互键的首帧即可到达入口，楼层类型必须传到下一层。"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.yolo.detect_utils import (
    DetectClass,
    DetectFrameResult,
    DetectObjectResult,
)
from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import (
    LostVoidDetector,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_app import LostVoidApp
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import (
    LostVoidMoveByDet,
    MoveTargetWrapper,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)

_REST = '0009-休憩调息'
_STORE = '0010-邦布商店'


def _box(name: str = _REST, x: int = 900, size: int = 80) -> DetectObjectResult:
    return DetectObjectResult(
        rect=[x, 240, x + size, 240 + size], score=1,
        detect_class=DetectClass(class_id=int(name[:4]), class_name=name),
    )


@pytest.fixture
def entry(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidMoveByDet:
    """沿用含交互键的存档，只回放检测框，不需要加载 YOLO 模型。"""
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('迷失之地-大世界', '玛琳前-以太稳定')}])
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(ctrl, 'stop_moving_forward', Mock(), raising=False)
    lv = test_context.lost_void
    monkeypatch.setattr(lv, 'detector', object.__new__(LostVoidDetector))
    monkeypatch.setattr(lv, 'challenge_config', SimpleNamespace(region_type_priority=['邦布商店']))
    monkeypatch.setattr(lv, 'priority_updated', True)
    monkeypatch.setattr(lv, 'had_interacted_ophelia_on_current_level', False)
    op = LostVoidMoveByDet(test_context, LostVoidRegionType.ENTRY, LostVoidDetector.CLASS_ENTRY,
                           stop_when_disappear=False)
    op.screenshot()
    frame = DetectFrameResult(op.last_screenshot, [_box()])
    monkeypatch.setattr(lv, 'detect_to_go', Mock(return_value=frame))
    return op


def test_rest_type_reaches_next_level(test_context: TestContext, entry: LostVoidMoveByDet) -> None:
    """实际执行入口寻路子操作，模拟交互后的黑屏，把层间结果交回应用。"""
    level = LostVoidRunLevel(test_context, LostVoidRegionType.ENTRY)
    level.screenshot()
    level.attempt_start_time = level.last_screenshot_time
    enter_running_state(test_context)
    try:
        with fast_sleep(level):
            result = level.non_battle_check()
            assert result.is_success and result.status == LostVoidDetector.CLASS_ENTRY
            level.last_screenshot = np.zeros_like(entry.last_screenshot)
            next_level = level.after_interact()
    finally:
        reset_running_state(test_context, level)
    assert next_level.is_success and next_level.status == LostVoidRunLevel.STATUS_NEXT_LEVEL
    app = LostVoidApp(test_context)
    completed = OperationResult(True, next_level.status, next_level.data)
    with patch.object(LostVoidRunLevel, 'execute', return_value=completed):
        assert app.run_level().is_success
    assert app.next_region_type == LostVoidRegionType.REST


@pytest.mark.parametrize('node', ['turn_at_first', 'move_towards', 'handle_no_target'])
def test_arrival_before_first_move(entry: LostVoidMoveByDet, node: str) -> None:
    """转向、开始移动和重找目标均可能在记录目标名前到达。"""
    with patch.object(entry.ctx.lost_void, 'check_battle_encounter_in_period', return_value=False), fast_sleep(entry):
        result = getattr(entry, node)()
    assert result.is_success
    assert result.data == '休憩调息'
    entry.ctx.lost_void.detect_to_go.assert_called_once()


def test_arrival_keeps_tracked_name(entry: LostVoidMoveByDet) -> None:
    entry.last_target_name = '战斗-道中危机'
    assert entry.turn_at_first().data == '战斗-道中危机'


def test_arrival_uses_entry_priority(entry: LostVoidMoveByDet) -> None:
    """独立入口仍按配置优先级。"""
    entry.ctx.lost_void.detect_to_go.return_value.results.append(_box(_STORE, 1320))
    assert entry.turn_at_first().data == '邦布商店'


def test_arrival_uses_leftmost_type_of_selected_entry(entry: LostVoidMoveByDet) -> None:
    """入口选择器已经合并图标时，首项和最左类型可能不同。"""
    mixed = MoveTargetWrapper(_box(_STORE, 995))
    assert mixed.merge_another_target(MoveTargetWrapper(_box()))
    with patch.object(entry, 'get_entry_target', return_value=mixed):
        assert entry.turn_at_first().data == '休憩调息'


@pytest.mark.parametrize('size', [40, 80])
def test_arrival_near_npc(entry: LostVoidMoveByDet, size: int) -> None:
    """大感叹号使移动停止时，旁边的入口不代表当前楼层。"""
    entry.ctx.lost_void.detect_to_go.return_value.results = [
        _box(_REST, 1200, size), _box(LostVoidDetector.CLASS_INTERACT),
    ]
    result = entry.turn_at_first()
    assert result.is_success and result.status == LostVoidMoveByDet.STATUS_ARRIVAL
    assert result.data is None


def test_arrival_excludes_distant_high_priority_entry(entry: LostVoidMoveByDet) -> None:
    entry.ctx.lost_void.detect_to_go.return_value.results.append(_box(_STORE, 1320, 50))
    assert entry.turn_at_first().data == '休憩调息'


def test_no_button_does_not_record_entry(entry: LostVoidMoveByDet) -> None:
    frame = entry.ctx.lost_void.detect_to_go.return_value
    with fast_sleep(entry):
        assert not entry.check_interact_stop(np.zeros_like(entry.last_screenshot), frame)
    assert entry.last_target_name is None


def test_arrival_respects_ignore_list(entry: LostVoidMoveByDet) -> None:
    entry.ignore_entry_list = ['休憩调息']
    assert entry.turn_at_first().data is None


def test_npc_button_has_no_entry_name(entry: LostVoidMoveByDet) -> None:
    entry.target_type = LostVoidDetector.CLASS_INTERACT
    entry.allow_arrival_by_interact_btn = True
    assert entry.turn_at_first().data is None
