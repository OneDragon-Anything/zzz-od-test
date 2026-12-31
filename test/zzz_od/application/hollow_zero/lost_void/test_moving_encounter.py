"""追踪目标期间的遭遇战斗应抢在继续转向、前进和交互之前。"""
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

from one_dragon.base.matcher.match_result import MatchResult
from one_dragon.yolo.detect_utils import (
    DetectClass,
    DetectFrameResult,
    DetectObjectResult,
)
from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import (
    LostVoidDetector,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import (
    LostVoidMoveByDet,
    auto_battle_utils,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)


@pytest.fixture
def tracking(test_context: TestContext, monkeypatch: pytest.MonkeyPatch):
    ctx = test_context
    ctrl = FixtureController(ctx)
    ctrl.stop_moving_forward = Mock()
    ctrl.start_moving_forward = Mock()
    ctrl.turn_by_distance = Mock()
    ctrl.screenshot = Mock(side_effect=AssertionError('寻路检查应复用当前帧'))
    monkeypatch.setattr(ctx, 'controller', ctrl)
    monkeypatch.setattr(ctx.auto_battle_context, 'auto_op', None)
    lv = ctx.lost_void
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    target = DetectObjectResult(
        rect=[950, 250, 970, 270], score=1,
        detect_class=DetectClass(class_id=1, class_name=LostVoidDetector.CLASS_DISTANCE),
    )
    visible = DetectFrameResult(image, [target])
    monkeypatch.setattr(lv, 'detector', object.__new__(LostVoidDetector))
    monkeypatch.setattr(lv, 'detect_to_go', Mock(return_value=visible))
    monkeypatch.setattr(lv, 'in_normal_world', Mock(return_value=True))
    monkeypatch.setattr(lv, 'check_battle_encounter_in_period', Mock(side_effect=AssertionError('不应阻塞寻路')))
    monkeypatch.setattr(auto_battle_utils, 'switch_to_best_agent_for_moving', Mock())
    lines = Mock(return_value=[])
    monkeypatch.setattr(ctx.ocr_service, 'get_ocr_result_list', lines)
    op = LostVoidMoveByDet(ctx, LostVoidRegionType.COMBAT_RESONIUM, LostVoidDetector.CLASS_DISTANCE,
                           stop_when_interact=False)
    op.last_screenshot = image
    op.last_screenshot_time = 100.0
    return SimpleNamespace(ctx=ctx, op=op, ctrl=ctrl, lines=lines, lv=lv, image=image)


@pytest.mark.parametrize('node', ['turn_at_first', 'move_towards'])
@pytest.mark.parametrize('text', ['战斗开始', '侦测到最后的敌人'])
def test_combat_interrupts_visible_target(tracking, node: str, text: str) -> None:
    tracking.lines.return_value = [MatchResult(1, 0, 0, 90, 20, data=text)]
    with fast_sleep(tracking.op):
        result = getattr(tracking.op, node)()
    assert result.is_success and result.status == LostVoidMoveByDet.STATUS_IN_BATTLE
    tracking.ctrl.stop_moving_forward.assert_called_once_with()
    tracking.ctrl.start_moving_forward.assert_not_called()
    tracking.ctrl.turn_by_distance.assert_not_called()
    tracking.ctrl.screenshot.assert_not_called()
    tracking.lv.detect_to_go.assert_not_called()
    tracking.lv.check_battle_encounter_in_period.assert_not_called()


@pytest.mark.parametrize('text', ['战斗结束', '战斗-鸣徽', '开始调查', '战斗-硬币', ''])
def test_partial_prompt_alone_does_not_interrupt(tracking, text: str) -> None:
    tracking.lines.return_value = [MatchResult(1, 0, 0, 90, 20, data=text)]
    with fast_sleep(tracking.op):
        result = tracking.op.move_towards()
    assert result.status == '移动中'
    tracking.ctrl.start_moving_forward.assert_called_once_with()
    tracking.ctrl.stop_moving_forward.assert_not_called()


def test_shared_frame_interval_and_clock_reset(tracking) -> None:
    op = tracking.op
    check = Mock(side_effect=[False, False, True])
    with patch.object(tracking.lv, 'check_battle_encounter', check), fast_sleep(op):
        op.last_screenshot_time = 0.0
        op.turn_at_first()
        for stamp in (0.0, 0.1, 0.3, 0.49, 0.5):
            op.last_screenshot_time = stamp
            op.move_towards()
        op.last_screenshot_time = 0.1
        result = op.turn_at_first()
    assert [c.args[1] for c in check.call_args_list] == [0.0, 0.5, 0.1]
    assert all(c.args[0] is tracking.image for c in check.call_args_list)
    assert result.status == LostVoidMoveByDet.STATUS_IN_BATTLE
    tracking.ctrl.screenshot.assert_not_called()


def test_damage_on_current_frame_interrupts_even_without_text(tracking, monkeypatch: pytest.MonkeyPatch) -> None:
    battle = Mock()
    battle.is_normal_attack_btn_available.return_value = True
    battle.state_record_service.get_state_recorder.return_value = SimpleNamespace(last_record_time=100.0)
    monkeypatch.setattr(tracking.ctx, 'auto_battle_context', battle)
    with fast_sleep(tracking.op):
        result = tracking.op.move_towards()
    assert result.status == LostVoidMoveByDet.STATUS_IN_BATTLE
    tracking.ctrl.stop_moving_forward.assert_called_once_with()
    tracking.lines.assert_not_called()


@pytest.mark.parametrize('signal', ['red', 'yellow', 'stale'])
def test_only_current_flash_interrupts_movement(tracking, monkeypatch: pytest.MonkeyPatch, signal: str) -> None:
    battle = Mock()
    battle.is_normal_attack_btn_available.return_value = True
    old = SimpleNamespace(last_record_time=99.0)
    current = SimpleNamespace(last_record_time=100.0)
    battle.state_record_service.get_state_recorder.side_effect = [
        old, current if signal == 'red' else old, current if signal == 'yellow' else old,
    ]
    monkeypatch.setattr(tracking.ctx, 'auto_battle_context', battle)
    with fast_sleep(tracking.op):
        result = tracking.op.move_towards()
    battle.dodge_context.check_dodge_flash.assert_called_once_with(tracking.image, 100.0)
    if signal == 'stale':
        assert result.status == '移动中'
        tracking.ctrl.stop_moving_forward.assert_not_called()
    else:
        assert result.status == LostVoidMoveByDet.STATUS_IN_BATTLE
        tracking.ctrl.stop_moving_forward.assert_called_once_with()


def test_level_receives_encounter_with_target_visible_throughout(tracking) -> None:
    """让白点从头到尾可见，转向后已经走了一步才出现战斗信号。"""
    level = LostVoidRunLevel(tracking.ctx, LostVoidRegionType.COMBAT_RESONIUM)
    level.last_screenshot = tracking.image
    level.last_screenshot_time = level.attempt_start_time = 99.0
    frames = iter([100.0, 100.1, 100.6])

    def screenshot(*args, **kwargs):
        stamp = next(frames, None)
        if stamp is None:
            reset_running_state(tracking.ctx, level)
            return 101.0, tracking.image
        if stamp == 100.6:
            tracking.lines.return_value = [MatchResult(1, 0, 0, 90, 20, data='战斗开始')]
        return stamp, tracking.image

    tracking.ctrl.screenshot.side_effect = screenshot
    enter_running_state(tracking.ctx)
    try:
        with fast_sleep(level):
            result = level.non_battle_check()
    finally:
        reset_running_state(tracking.ctx, level)

    assert result.is_success and result.status == LostVoidMoveByDet.STATUS_IN_BATTLE
    assert level.interact_target.after_battle
    tracking.ctrl.start_moving_forward.assert_called_once_with()
    tracking.ctrl.stop_moving_forward.assert_called_once_with()
    tracking.lv.check_battle_encounter_in_period.assert_not_called()
