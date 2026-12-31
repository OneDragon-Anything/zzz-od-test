"""大壮事件战后仍有普攻键，蓝色感叹号要连续出现才交还移动流程。"""

from unittest.mock import Mock

import pytest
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
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)
from zzz_od.operation.battle.base import BattleOpBase
from zzz_od.operation.battle.lost_void import LostVoidBattleOp


@pytest.fixture(params=[LostVoidRunLevel, LostVoidBattleOp], ids=['level', 'battle'])
def battle(request, test_context, monkeypatch):
    """复用真实的画面模板和两条战斗流程，只替换推理、文字提示与战斗输入。"""
    ctx = test_context
    monkeypatch.setattr(ctx, 'controller', FixtureController(ctx))
    monkeypatch.setattr(ctx.auto_battle_context, 'check_battle_state', Mock(return_value=True))
    monkeypatch.setattr(ctx.auto_battle_context, 'stop_auto_battle', Mock())
    monkeypatch.setattr(screen_utils, 'find_by_ocr', Mock(return_value=False))
    detector = object.__new__(LostVoidDetector)
    monkeypatch.setattr(ctx.lost_void, 'detector', detector)
    op = request.param(ctx, LostVoidRegionType.ENCOUNTER)
    op.last_screenshot = ctx.load_screen('迷失之地-大世界', '大壮事件-战后')
    op.last_screenshot_time = 100.0

    # #2783 的原图经 CPU 模型识别为 0.890343，打码后的 WebP 为 0.889489。
    def detect(image, conf=0.6, run_time=None):
        targets = [target for target in detections if target.score > conf]
        return DetectFrameResult(image, targets, run_time)

    detections = []
    detector.run = Mock(side_effect=detect)

    def step(label=LostVoidDetector.CLASS_INTERACT, score=0.889489):
        detections.clear()
        if label:
            detections.append(DetectObjectResult([1354, 268, 1407, 319], score, DetectClass(0, label)))
        op.last_screenshot_time += 1
        if isinstance(op, LostVoidRunLevel):
            return op.in_battle().status
        return op._check_in_battle_secondary(True)

    with fast_sleep(op):
        yield op, step


def _move_status(op):
    return '识别需移动交互' if isinstance(op, LostVoidRunLevel) else BattleOpBase.STATUS_NEED_MOVE


@pytest.mark.parametrize('region', [LostVoidRegionType.ENCOUNTER, LostVoidRegionType.ENTRY])
def test_encounter_needs_ten_consecutive_detections(battle, region):
    op, step = battle
    op.region_type = region
    assert op.ctx.auto_battle_context.is_normal_attack_btn_available(op.last_screenshot)
    assert screen_utils.is_target_screen(op.ctx, op.last_screenshot, screen_name='迷失之地-大世界')
    assert all(step() is None for _ in range(9))
    assert step(None) is None  # 感叹号消失需要重新累计
    assert all(step() is None for _ in range(9))
    op.ctx.auto_battle_context.stop_auto_battle.assert_not_called()
    assert step() == _move_status(op)
    assert op.detector.run.call_count == 20
    if isinstance(op, LostVoidRunLevel):
        op.ctx.auto_battle_context.stop_auto_battle.assert_called_once_with()
    assert step() is None  # 同一层再次进入战斗时不沿用上一次的计数


@pytest.mark.parametrize('label', [None, LostVoidDetector.CLASS_DISTANCE, '0002-战斗区域'])
def test_world_or_weaker_distance_and_entry_do_not_end_battle(battle, label):
    _, step = battle
    assert all(step(label) is None for _ in range(10))


def test_faint_marker_does_not_end_battle(battle):
    _, step = battle
    assert all(step(score=0.8) is None for _ in range(10))


def test_weaker_marker_needs_lost_void_world(battle):
    op, step = battle
    op.last_screenshot = op.ctx.load_screen('战斗画面', '默认')
    assert not screen_utils.is_target_screen(op.ctx, op.last_screenshot, screen_name='迷失之地-大世界')
    assert all(step() is None for _ in range(10))
    assert all(step(LostVoidDetector.CLASS_DISTANCE, 0.95) is None for _ in range(9))
    assert step(LostVoidDetector.CLASS_DISTANCE, 0.95) == _move_status(op)


@pytest.mark.parametrize('region', [LostVoidRegionType.COMBAT_GEAR, LostVoidRegionType.ELITE, LostVoidRegionType.BOSS])
def test_other_regions_keep_their_battle_rules(battle, region):
    op, step = battle
    op.region_type = region
    assert all(step() is None for _ in range(10))
    if region != LostVoidRegionType.COMBAT_GEAR:
        op.detector.run.assert_not_called()


def test_next_region_hint_still_takes_priority(battle):
    op, step = battle
    screen_utils.find_by_ocr.return_value = True
    assert step() == _move_status(op)


def test_death_still_takes_priority(battle, monkeypatch):
    op, step = battle
    original = screen_utils.find_area

    def find_area(ctx, screen, screen_name, area_name, *args, **kwargs):
        if (screen_name, area_name) == ('战斗画面', '代理人阵亡'):
            return FindAreaResultEnum.TRUE
        return original(ctx, screen, screen_name, area_name, *args, **kwargs)

    monkeypatch.setattr(screen_utils, 'find_area', find_area)
    assert step() is None
    assert step() == op.STATUS_AGENT_DEAD
