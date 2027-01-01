"""战斗-硬币层的黄金邦布正在逃跑时，不能只等扣血或闪光。"""

from unittest.mock import Mock, patch

import pytest
from test.harness.fixture_controller import FixtureController, fast_sleep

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

COIN = '0004-战斗-硬币'


@pytest.fixture
def check(test_context, monkeypatch):
    """保留真实画面判定，复现没有闪光、扣血、开战文字的静态帧。"""
    ctx = test_context
    controller = FixtureController(ctx)
    controller.turn_by_distance = Mock()
    monkeypatch.setattr(ctx, 'controller', controller)
    monkeypatch.setattr(ctx.lost_void, 'priority_updated', True)
    monkeypatch.setattr(ctx.lost_void, 'detector', object.__new__(LostVoidDetector))
    monkeypatch.setattr(ctx.lost_void, 'check_battle_encounter', Mock(return_value=False))
    monkeypatch.setattr(ctx.lost_void, 'check_battle_encounter_in_period', Mock(return_value=False))

    def run(screen, region, labels=()):
        op = LostVoidRunLevel(ctx, region)
        op.attempt_start_time = 100
        op.last_screenshot_time = 101
        op.last_screenshot = screen
        # 图一的角色状态图标被识别成了硬币入口。分数取自打码后 WebP 的 CPU 回放。
        targets = [
            DetectObjectResult([1147, 486, 1190, 528], score, DetectClass(i, label))
            for i, (label, score) in enumerate(labels)
        ]
        frame = DetectFrameResult(screen, targets, op.last_screenshot_time)
        monkeypatch.setattr(ctx.lost_void, 'detect_to_go', Mock(return_value=frame))
        controller.turn_by_distance.reset_mock()
        with fast_sleep(op), patch.object(LostVoidMoveByDet, 'execute', autospec=True) as move:
            move.return_value = Mock(success=True, status=LostVoidMoveByDet.STATUS_NEED_DETECT)
            result = op.non_battle_check()
            target = move.call_args.args[0].target_type if move.called else None
        return result.status, target, controller.turn_by_distance.call_count

    return run


@pytest.mark.parametrize('region', [LostVoidRegionType.ENTRY, LostVoidRegionType.COMBAT_COIN])
@pytest.mark.parametrize(('name', 'labels'), [
    ('黄金邦布-入口误检', [(COIN, 0.837435)]),
    ('黄金邦布-无导航目标', []),
])
def test_visible_golden_bangboos_start_battle(test_context, check, region, name, labels):
    frame = test_context.load_screen('迷失之地-大世界', name)
    assert check(frame, region, labels) == ('进入战斗', None, 0)


@pytest.mark.parametrize(('labels', 'target'), [
    ([(LostVoidDetector.CLASS_INTERACT, 0.8)], LostVoidDetector.CLASS_INTERACT),
    ([(LostVoidDetector.CLASS_DISTANCE, 0.8)], LostVoidDetector.CLASS_DISTANCE),
    ([(COIN, 0.9)], LostVoidDetector.CLASS_ENTRY),
    ([('0003-战斗-武备', 0.8)], LostVoidDetector.CLASS_ENTRY),
    ([(COIN, 0.8), (COIN, 0.7)], LostVoidDetector.CLASS_ENTRY),
])
def test_navigation_takes_priority(test_context, check, labels, target):
    frame = test_context.load_screen('迷失之地-大世界', '黄金邦布-入口误检')
    assert check(frame, LostVoidRegionType.COMBAT_COIN, labels)[1:] == (target, 0)


def test_other_region_still_searches(test_context, check):
    frame = test_context.load_screen('迷失之地-大世界', '黄金邦布-无导航目标')
    assert check(frame, LostVoidRegionType.ENCOUNTER) == ('转动识别目标', None, 1)


def test_attack_button_and_score_alone_are_not_enough(test_context, check):
    frame = test_context.load_screen('战斗画面', '默认')
    assert check(frame, LostVoidRegionType.ENTRY) == ('转动识别目标', None, 1)


def test_without_gauges_a_gold_costume_does_not_trigger(test_context, check):
    frame = test_context.load_screen('迷失之地-大世界', '黄金邦布-无导航目标').copy()
    for x, y in [(219, 448), (343, 485), (1343, 399)]:
        frame[y - 3:y + 12, x - 3:x + 32] = 0
    assert check(frame, LostVoidRegionType.COMBAT_COIN) == ('转动识别目标', None, 1)


@pytest.mark.parametrize('keep', ['single_enemy', 'gauges_only'])
def test_partial_evidence_does_not_override_an_entry(test_context, check, keep):
    frame = test_context.load_screen('迷失之地-大世界', '黄金邦布-无导航目标')
    sample = frame.copy()
    if keep == 'single_enemy':
        sample[:, :600] = 0  # 仅保留右侧的一个目标
    else:
        sample[300:700] = 0
        for x, y in [(219, 448), (343, 485), (1343, 399)]:
            sample[y:y + 8, x:x + 28] = frame[y:y + 8, x:x + 28]
    assert check(sample, LostVoidRegionType.ENTRY, [(COIN, 0.8)])[1] == LostVoidDetector.CLASS_ENTRY


def test_interaction_without_attack_button_never_starts_battle(test_context, check, monkeypatch):
    frame = test_context.load_screen('迷失之地-大世界', '黄金邦布-入口误检')
    monkeypatch.setattr(test_context.lost_void, 'in_normal_world', Mock(return_value=True))
    monkeypatch.setattr(test_context.auto_battle_context, 'is_normal_attack_btn_available', Mock(return_value=False))
    assert check(frame, LostVoidRegionType.COMBAT_COIN) == ('转动识别目标', None, 1)
