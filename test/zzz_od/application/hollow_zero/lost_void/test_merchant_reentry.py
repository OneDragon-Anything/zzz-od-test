"""金牌销售被识别成入口时，按交互文字记住本层已访问的商人。"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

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
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidBangbooStore,
    LostVoidInteractTarget,
    LostVoidRunLevel,
    RestartInBattle,
)


@pytest.fixture
def level(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidRunLevel:
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('迷失之地-大世界', '金牌销售')}])
    ctrl.interact = Mock()
    ctrl.move_s = Mock()
    ctrl.mouse_move = Mock()
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(test_context.lost_void, 'challenge_config', SimpleNamespace(store_blood=False))
    monkeypatch.setattr(test_context.lost_void, 'in_normal_world', Mock(return_value=True))
    monkeypatch.setattr(test_context.lost_void, 'detector', SimpleNamespace(idx_2_class={}, run=Mock()))
    op = LostVoidRunLevel(test_context, LostVoidRegionType.COMBAT_RESONIUM)
    op.interact_target = LostVoidInteractTarget('代价之间', '代价之间', is_entry=True)
    op.screenshot()
    return op


def _box(name: str = '0008-代价之间', x: int = 1032, y: int = 339) -> DetectObjectResult:
    return DetectObjectResult(
        rect=[x - 36, y - 35, x + 36, y + 35], score=1,
        detect_class=DetectClass(class_id=int(name[:4]), class_name=name),
    )


def _detect(level: LostVoidRunLevel, *boxes: DetectObjectResult) -> DetectFrameResult:
    lv = level.ctx.lost_void
    original = DetectFrameResult(level.last_screenshot, list(boxes), 20)
    lv.detector.idx_2_class = {box.detect_class.class_id: box.detect_class for box in boxes}
    lv.detector.run.return_value = original
    frame = lv.detect_to_go(level.last_screenshot, 20, ignore_list=level.had_been_list)
    assert original.results == list(boxes)  # 不修改检测器缓存的原帧
    assert frame.raw_image is original.raw_image and frame.run_time == 20
    return frame


def test_decline_blood_then_enter_real_door(level: LostVoidRunLevel) -> None:
    """按日志推进商店子操作，实际执行不使用血量购买分支和返回。"""
    ctrl = level.ctx.controller
    enter_running_state(level.ctx)
    try:
        with fast_sleep(level):
            assert level.try_interact().status == '交互'
            ctrl.interact.assert_called_once()
            level.interact_attempted = False
            store = LostVoidBangbooStore(level.ctx)
            store.round_by_find_area = Mock(side_effect=[
                store.round_fail(), store.round_success('标识-血量'),
            ])
            store.round_by_find_and_click_area = Mock(return_value=store.round_success('返回'))
            with (
                patch.object(level, 'check_and_update_current_screen', return_value='迷失之地-邦布商店'),
                patch(f'{LostVoidRunLevel.__module__}.LostVoidBangbooStore', return_value=store),
                fast_sleep(store),
            ):
                assert level.handle_interact().status == '返回'
            assert store.store_type == '标识-血量'
            assert store.round_by_find_and_click_area.call_args.kwargs['area_name'] == '按钮-返回'
            assert level.after_interact().status == '大世界'
            assert '感叹号:金牌销售' in level.interacted_target_key_list
            assert _detect(level, _box()).results == []
            level.interact_target = LostVoidInteractTarget('代价之间', '代价之间', is_entry=True)
            assert level.try_interact().status == '重复交互对象'
            ctrl.interact.assert_called_once()
            ctrl.set_phases([{'frame': ('迷失之地-大世界', '偶遇事件入口')}])
            level.screenshot()
            assert level.try_interact().status == '交互'
            assert level.locked_interact_target.is_entry
            assert level.locked_interact_target.name == '偶遇事件'
            assert ctrl.interact.call_count == 2
    finally:
        reset_running_state(level.ctx, level)


def test_same_icon_before_first_visit(level: LostVoidRunLevel) -> None:
    box = _box()
    with patch.object(level.ctx.ocr, 'run_ocr_single_line') as read:
        assert _detect(level, box).results == [box]
        read.assert_not_called()
    with fast_sleep(level):
        assert level.try_interact().status == '交互'
    assert level.locked_interact_target.is_npc
    assert level.locked_interact_target.name == '金牌销售'


@pytest.mark.parametrize('label', ['0008-代价之间', '0010-邦布商店'])
def test_only_box_over_merchant_is_filtered(level: LostVoidRunLevel, label: str) -> None:
    level.had_been_list.append('金牌销售')
    other = [_box(label, x=1300), _box(y=165), _box('0007-偶遇事件'), _box('0000-感叹号')]
    assert _detect(level, _box(label), *other).results == other


def test_no_label_area_at_bottom_edge(level: LostVoidRunLevel) -> None:
    level.had_been_list.append('金牌销售')
    clipped = _box(y=1055)
    with patch.object(level.ctx.ocr, 'run_ocr_single_line') as read:
        assert _detect(level, clipped).results == [clipped]
        read.assert_not_called()


@pytest.mark.parametrize('text', ['', '代价之间', '金牌', '金牌销售员'])
def test_unconfirmed_text_keeps_door(level: LostVoidRunLevel, text: str) -> None:
    level.had_been_list.append('金牌销售')
    door = _box()
    with patch.object(level.ctx.ocr, 'run_ocr_single_line', return_value=text):
        assert _detect(level, door).results == [door]


def test_another_store_does_not_skip_salesman(level: LostVoidRunLevel) -> None:
    level.had_been_list.append('邦布商店')
    door = _box()
    assert _detect(level, door).results == [door]


def test_restart_allows_visiting_again(level: LostVoidRunLevel) -> None:
    level.had_been_list.append('金牌销售')
    level.interacted_target_key_list.append('感叹号:金牌销售')
    with fast_sleep(level), patch.object(RestartInBattle, 'execute', return_value=OperationResult(True)):
        assert level.handle_find_target_fail().is_success
        assert level.try_interact().status == '交互'
    assert not level.had_been_list and not level.interacted_target_key_list
    level.ctx.controller.interact.assert_called_once()
