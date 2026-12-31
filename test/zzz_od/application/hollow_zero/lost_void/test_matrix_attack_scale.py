"""矩阵行动的普攻按钮放大时，寻路仍应识别大世界。"""
from unittest.mock import Mock, patch

import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import FixtureController, fast_sleep

from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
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
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)


@pytest.fixture
def move(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidMoveByDet:
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('迷失之地-大世界', '矩阵行动-普攻放大')}])
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(ctrl, 'stop_moving_forward', Mock(), raising=False)
    lv = test_context.lost_void
    monkeypatch.setattr(lv, 'detector', object.__new__(LostVoidDetector))
    op = LostVoidMoveByDet(test_context, LostVoidRegionType.COMBAT_RESONIUM, LostVoidDetector.CLASS_INTERACT)
    op.screenshot()
    # 原图感叹号的位置。只回放检测框，按键与画面识别使用真实模板。
    target = DetectObjectResult(
        rect=[976, 225, 1055, 304], score=1,
        detect_class=DetectClass(class_id=0, class_name=LostVoidDetector.CLASS_INTERACT),
    )
    frame = DetectFrameResult(op.last_screenshot, [target])
    monkeypatch.setattr(lv, 'detect_to_go', Mock(return_value=frame))
    return op


def test_wait_loading_recognizes_world(move: LostVoidMoveByDet) -> None:
    shot = move.last_screenshot
    assert screen_utils.find_area(move.ctx, shot, '战斗画面', '按键-普通攻击') == FindAreaResultEnum.FALSE
    before = shot.copy()
    level = LostVoidRunLevel(move.ctx, move.current_region)
    level.last_screenshot = shot
    with fast_sleep(level):
        assert level.wait_loading().status == '大世界'
    np.testing.assert_array_equal(shot, before)


def test_turn_tracks_exclamation_without_stopping(move: LostVoidMoveByDet) -> None:
    with (
        fast_sleep(move),
        patch.object(move, 'turn_to_target', return_value=True) as turn,
    ):
        result = move.turn_at_first()
    assert result.status == '转动朝向目标'
    turn.assert_called_once()
    assert turn.call_args.args[0].x == 1015
    move.ctx.controller.stop_moving_forward.assert_not_called()


def test_enlarged_attack_is_neither_lost_nor_an_interaction(move: LostVoidMoveByDet) -> None:
    screen = move.last_screenshot
    with fast_sleep(move):
        assert not move.check_interact_stop(screen, DetectFrameResult(screen, []))
    move.ctx.controller.stop_moving_forward.assert_not_called()


@pytest.mark.parametrize('screen_name, area_name', [
    ('迷失之地-大世界', '战斗-菜单'),
    ('迷失之地-大世界', '迷失之地-TAB'),
    ('战斗画面', '按键-普通攻击'),
])
def test_partial_screen_does_not_trigger_fallback(
    move: LostVoidMoveByDet, screen_name: str, area_name: str,
) -> None:
    shot = move.last_screenshot.copy()
    rect = move.ctx.screen_loader.get_area(screen_name, area_name).rect
    shot[rect.y1:rect.y2, rect.x1:rect.x2] = 0
    assert not move.ctx.lost_void.in_normal_world(shot)


def test_missing_attack_still_stops_once(move: LostVoidMoveByDet) -> None:
    screen = np.zeros_like(move.last_screenshot)
    frame = DetectFrameResult(screen, [])
    with fast_sleep(move):
        for _ in range(2):
            assert not move.check_interact_stop(screen, frame)
    move.ctx.controller.stop_moving_forward.assert_called_once()


def test_original_interact_button_keeps_priority(move: LostVoidMoveByDet) -> None:
    move.ctx.controller.set_phases([{'frame': ('迷失之地-大世界', '玛琳前-以太稳定')}])
    move.screenshot()
    move.allow_arrival_by_interact_btn = True
    assert move.ctx.lost_void.in_normal_world(move.last_screenshot)
    assert move.check_interact_stop(move.last_screenshot, DetectFrameResult(move.last_screenshot, []))
    move.ctx.controller.stop_moving_forward.assert_not_called()
