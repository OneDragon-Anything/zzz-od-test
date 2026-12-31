"""用 #3253 日志中的「进入商店」序列回放从商人格前往守门人的移动。"""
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

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.hollow_zero.hollow_map import hollow_map_utils, hollow_pathfinding
from zzz_od.hollow_zero.hollow_map.hollow_zero_map import HollowZeroMapNode
from zzz_od.hollow_zero.hollow_runner import HollowRunner
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService


def _text(word: str) -> dict[str, MatchResultList]:
    rows = MatchResultList()
    rows.append(MatchResult(1, 10, 11, 80, 20))
    return {word: rows}


@pytest.fixture
def scene(test_context: TestContext, monkeypatch: pytest.MonkeyPatch):
    ctx = test_context
    ctrl = FixtureController(ctx)
    ctrl.game_win.is_win_active = True
    ctrl.background_mode = False
    ctrl.btn_controller = ctrl.keyboard_controller
    ctrl.click = Mock(return_value=True)
    ctrl.move_d = Mock()
    first = np.zeros((1080, 1920, 3), dtype=np.uint8)
    second = np.full_like(first, 255)
    ctrl.screenshot = Mock(return_value=(13.0, second))
    monkeypatch.setattr(ctx, 'controller', ctrl)
    data = HallowZeroDataService()
    data.reload()
    domain = ctx.withered_domain
    monkeypatch.setattr(domain, 'data_service', data)
    monkeypatch.setattr(domain, 'check_info_before_move', Mock())
    monkeypatch.setattr(domain, 'had_been_entry', Mock(return_value=False))
    monkeypatch.setattr(domain, 'update_context_after_move', Mock())
    runner = HollowRunner(ctx)
    runner._check_extra_task_finished = Mock(return_value=False)
    stage = Mock()
    stage.return_value.execute.return_value = OperationResult(True)
    runner._entry_event_handlers['守门人'] = stage
    runner._special_event_handlers['进入守门人决斗'] = stage
    texts = ['进入商店', '进入商店']

    def recognize(image):
        return _text(texts[int(image[0, 0, 0] > 0)])

    monkeypatch.setattr(ctx.ocr, 'run_ocr', recognize)

    def move(dx=1, dy=0, steps=1):
        nodes = [HollowZeroMapNode(Rect(1200, 720, 1320, 840), data.name_2_entry['当前'])]
        for idx in range(1, steps + 1):
            x = 1200 + idx * 120 * dx
            y = 720 + idx * 120 * dy
            node = HollowZeroMapNode(
                Rect(x, y, x + 120, y + 120),
                data.name_2_entry['守门人' if idx == steps else '空白已通行'],
            )
            nodes.append(node)
        layout = hollow_map_utils.construct_map_from_nodes(ctx, nodes, 10.0)
        hollow_pathfinding.search_map(layout, set(), [])
        assert nodes[-1].path_node_cnt == steps
        assert nodes[-1].next_node_to_move is nodes[-1]
        monkeypatch.setattr(domain, 'get_next_to_move', lambda _: nodes[-1])
        return runner.try_move_by_map(first, 10.0, layout)

    enter_running_state(ctx)
    try:
        with fast_sleep(runner):
            yield SimpleNamespace(
                ctrl=ctrl, stage=stage, op=runner, texts=texts, move=move,
                update=domain.update_context_after_move, next_frame=second,
            )
    finally:
        reset_running_state(ctx, runner)


def test_shop_still_visible_does_not_start_duel_or_mark_visited(scene) -> None:
    result = scene.move()
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.click.assert_called_once()
    scene.ctrl.move_d.assert_called_once_with()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()

    # 下一轮才出现决斗入口，按原有特殊事件路径处理一次。
    with patch('zzz_od.hollow_zero.hollow_runner.hollow_event_utils.check_screen', return_value='进入守门人决斗'):
        scene.op.last_screenshot = scene.next_frame
        result = scene.op.check_screen()
    assert result.result == OperationRoundResultEnum.WAIT
    scene.stage.return_value.execute.assert_called_once()
    scene.ctrl.move_d.assert_called_once()


@pytest.mark.parametrize('word', ['进入守门人决斗', '进入危险目标决斗'])
def test_successful_click_does_not_send_extra_key(scene, word: str) -> None:
    scene.texts[1] = word
    result = scene.move()
    assert result.result == OperationRoundResultEnum.WAIT
    scene.ctrl.move_d.assert_not_called()
    scene.update.assert_called_once()
    scene.stage.return_value.execute.assert_called_once()


@pytest.mark.parametrize('dx, dy, steps', [(-1, 0, 1), (0, 1, 1), (0, -1, 1), (1, 0, 2)])
def test_other_directions_and_distant_targets_never_step_right(scene, dx: int, dy: int, steps: int) -> None:
    result = scene.move(dx, dy, steps)
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()


@pytest.mark.parametrize('mode', ['background', 'gamepad', 'inactive', 'stopped', 'repeated'])
def test_shop_recovery_requires_active_foreground_keyboard(scene, mode: str) -> None:
    if mode == 'background':
        scene.ctrl.background_mode = True
    elif mode == 'gamepad':
        scene.ctrl.btn_controller = object()
    elif mode == 'inactive':
        scene.ctrl.game_win.is_win_active = False
    elif mode == 'stopped':
        scene.ctrl.click.side_effect = lambda *_: reset_running_state(scene.op.ctx, scene.op) or True
    elif mode == 'repeated':
        scene.op.node_retry_times = 2
    result = scene.move()
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()


def test_rejected_map_click_does_not_advance(scene) -> None:
    scene.ctrl.click.return_value = False
    assert scene.move().result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()


def test_shop_on_new_frame_only_does_not_send_key(scene) -> None:
    scene.texts[0] = '进入'
    result = scene.move()
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()


@pytest.mark.parametrize('word', ['', '进入', '开门'])
def test_missing_duel_after_leaving_shop_waits_for_new_frame(scene, word: str) -> None:
    scene.texts[1] = word
    result = scene.move()
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()


def test_ordinary_gate_without_shop_keeps_original_handler(scene) -> None:
    scene.texts[:] = ['', '']
    result = scene.move()
    assert result.result == OperationRoundResultEnum.WAIT
    scene.ctrl.move_d.assert_not_called()
    scene.update.assert_called_once()
    scene.stage.return_value.execute.assert_called_once()


def test_unavailable_screenshot_does_not_send_key_or_mark_visited(scene) -> None:
    scene.ctrl.screenshot.return_value = (13.0, None)
    result = scene.move()
    assert result.result == OperationRoundResultEnum.RETRY
    scene.ctrl.move_d.assert_not_called()
    scene.stage.assert_not_called()
    scene.update.assert_not_called()
