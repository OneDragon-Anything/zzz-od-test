"""自动战斗宽屏回归。只用合成 RGB 帧和模拟控制器。"""

from types import SimpleNamespace
from typing import Literal
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea
from zzz_od.application.battle_assistant.auto_battle.auto_battle_app import (
    AutoBattleApp,
)
from zzz_od.auto_battle.auto_battle_agent_context import CheckAgentState
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.battle_frame import (
    STANDARD_SIZE,
    agent_state_view,
    battle_view,
    normalize_battle_frame,
)
from zzz_od.const import game_const
from zzz_od.controller.zzz_pc_controller import ZPcController
from zzz_od.game_data.agent import CommonAgentStateEnum
from zzz_od.game_data.target_state import DetectionTask


@pytest.fixture
def battle() -> AutoBattleContext:
    areas = {
        '按键-普通攻击': ScreenArea(pc_rect=Rect(1403, 916, 1505, 1017)),
        '按键-特殊攻击': ScreenArea(pc_rect=Rect(1620, 917, 1720, 1017)),
        '按键-切换角色': ScreenArea(pc_rect=Rect(1731, 920, 1827, 1016)),
        '按键-终结技': ScreenArea(),
    }
    ctx = SimpleNamespace(
        model_config=SimpleNamespace(flash_classifier_gpu=False, ocr_use_gpu=False),
        screen_loader=SimpleNamespace(get_area=lambda _, name: areas.get(name)),
        tm=Mock(),
    )
    ctx.auto_battle_context = AutoBattleContext(ctx)
    ctx.auto_battle_context.init_screen_area()
    return ctx.auto_battle_context


@pytest.fixture
def wide() -> np.ndarray:
    frame = np.zeros((1080, 2580, 3), dtype=np.uint8)
    # 三个视图的左上角各放一个不同的标记。
    frame[0, [0, 330, 660], 0] = [1, 2, 3]
    return frame


def test_battle_capture_masks_uid_before_saving_history() -> None:
    controller = ZPcController.__new__(ZPcController)
    ControllerBase.__init__(controller, max_screenshot_cnt=1)
    controller.standard_width, controller.standard_height = STANDARD_SIZE
    raw = np.full((1440, 3440, 3), 13, dtype=np.uint8)
    controller.game_win = SimpleNamespace(is_win_valid=True)
    capture = Mock(side_effect=[raw, raw[:1080, :1920], None])
    controller.screenshot_controller = SimpleNamespace(active_strategy_name='mock', get_screenshot=capture)

    timestamp, frame = controller.battle_screenshot()
    capture.assert_called_once_with(False, resize=False)
    assert frame.shape == (1080, 2580, 3)
    assert controller.screenshot_history[0].image is frame
    assert controller.screenshot_history[0].create_time == timestamp
    assert np.all(frame[1059:, -133:] == game_const.YOLO_DEFAULT_COLOR)
    assert np.all(frame[1059:, 1787:1920] == 13)

    _, normal = controller.screenshot()
    capture.assert_called_with(False, resize=True)
    assert normal.shape == (1080, 1920, 3)
    assert np.all(normal[1059:, -133:] == game_const.YOLO_DEFAULT_COLOR)
    assert np.all(raw == 13)
    assert controller.battle_screenshot()[1] is None
    assert controller.screenshot_history[0].image is normal


@pytest.mark.parametrize('has_battle_capture', [True, False])
def test_check_screen_captures_once_and_retries_without_reusing_frame(has_battle_capture: bool) -> None:
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    capture = Mock(side_effect=[(10, frame), (11, None)])
    controller = SimpleNamespace(screenshot=capture)
    if has_battle_capture:
        controller.battle_screenshot = capture
        controller.screenshot = Mock(side_effect=AssertionError('不应额外截取标准帧'))
    app = AutoBattleApp.__new__(AutoBattleApp)
    app.ctx = SimpleNamespace(
        controller=controller,
        auto_battle_context=Mock(),
        battle_assistant_config=SimpleNamespace(screenshot_interval=0.1),
    )
    app.round_wait = Mock()
    app.round_retry = Mock()
    assert not app.check_screen.operation_node_annotation.screenshot_before_round
    assert app.check_screen() is app.round_wait.return_value
    assert app.check_screen() is app.round_retry.return_value
    assert capture.call_count == 2
    app.ctx.auto_battle_context.check_battle_state.assert_called_once_with(frame, 10)


def test_pillarbox_uses_center_content_only_when_both_edges_are_black() -> None:
    raw = np.zeros((1440, 3440, 3), dtype=np.uint8)
    raw[:, 440:-440] = (15, 35, 90)
    raw[:, 440:480] = 175
    raw[:, -480:-440] = 212
    expected = cv2.resize(raw[:, 440:-440], STANDARD_SIZE)
    assert np.array_equal(normalize_battle_frame(raw, STANDARD_SIZE), expected)
    raw[:, -440:] = 17
    assert normalize_battle_frame(raw, STANDARD_SIZE).shape == (1080, 2580, 3)


@pytest.mark.parametrize(('width', 'height'), [(1920, 1080), (2560, 1440), (1280, 720), (1920, 1200)])
def test_non_wide_images_preserve_legacy_pixels(width: int, height: int) -> None:
    raw = np.random.default_rng(42).integers(0, 256, (height, width, 3), dtype=np.uint8)
    frame = normalize_battle_frame(raw, STANDARD_SIZE)
    assert np.array_equal(frame, cv2.resize(raw, STANDARD_SIZE))
    for anchor in ('left', 'center', 'right'):
        assert battle_view(frame, anchor) is frame


@pytest.mark.parametrize(('x', 'anchor', 'offset'), [(869, 'left', 0), (954, 'center', 330), (1100, 'right', 660)])
def test_agent_state_crops_from_anchored_view(battle: AutoBattleContext, wide: np.ndarray, x: int, anchor: Literal['left', 'center', 'right'], offset: int) -> None:
    rect = Rect(x, 10, x + 40, 16)
    battle.ctx.template_loader = Mock()
    battle.ctx.template_loader.get_template.return_value.get_template_rect_by_point.return_value = rect
    view = battle_view(wide, anchor)
    assert view.shape == (1080, 1920, 3)
    assert np.shares_memory(view, wide)
    # energy_3_1 过滤分隔色后只统计亮度 90 以上的列。锚点以外模拟未充能区域。
    wide[10:16] = 60
    wide[10:16, x + offset:x + offset + 40] = 160
    record = battle.agent_context._check_agent_state(wide, 100, CheckAgentState(CommonAgentStateEnum.ENERGY_31.value))
    assert record.value == 120


def test_agent_state_without_template_points_keeps_full_standard_view(wide: np.ndarray) -> None:
    normal = wide[:, :1920]
    assert agent_state_view(normal, None) is normal
    assert np.array_equal(agent_state_view(wide, None), battle_view(wide, 'center'))


def test_normal_attack_fallback_is_wide_only_and_keeps_threshold(battle: AutoBattleContext, wide: np.ndarray) -> None:
    matcher = battle.ctx.tm.crop_and_match_template
    hit, miss = SimpleNamespace(max=object()), SimpleNamespace(max=None)
    matcher.side_effect = [hit, miss, hit, miss, miss, miss]
    assert battle.is_normal_attack_btn_available(wide)
    assert matcher.call_count == 1
    assert matcher.call_args.args[0][0, 0, 0] == 3
    assert matcher.call_args.args[1] == battle.area_btn_normal.rect
    assert battle.is_normal_attack_btn_available(wide)
    assert matcher.call_args.args[1] == Rect(1510, 916, 1612, 1017)
    assert not battle.is_normal_attack_btn_available(wide)
    assert not battle.is_normal_attack_btn_available(wide[:, :1920])
    assert matcher.call_count == 6
    assert all(call.kwargs['threshold'] == 0.9 for call in matcher.call_args_list)


def test_portraits_use_left_view_while_agent_states_keep_full_frame(battle: AutoBattleContext, wide: np.ndarray) -> None:
    agents = battle.agent_context
    agents._check_agent_interval = 0.1
    agents._check_agent_in_parallel = Mock(return_value=[])
    agents._should_force_check_all_agents = Mock(return_value=False)
    agents._check_all_agent_state = Mock(return_value=([], [], [], []))
    agents.team_info.update_agent_list = Mock(return_value=False)
    agents.check_agent_related(wide, 100)
    portraits = agents._check_agent_in_parallel.call_args.args[0]
    assert portraits.shape == (1080, 1920, 3)
    assert portraits[0, 0, 0] == 1
    assert agents._check_all_agent_state.call_args.args[0] is wide


def test_dispatch_routes_combat_and_chain_detection(battle: AutoBattleContext, wide: np.ndarray) -> None:
    battle.is_normal_attack_btn_available = Mock(side_effect=[True, False])
    battle.check_btn_ban = Mock(return_value={})
    battle.dodge_context = Mock()
    battle.agent_context = Mock()
    battle.target_context = Mock()
    battle.check_quick_assist = Mock()
    battle.check_switch_backup = Mock()
    battle.check_chain_attack = Mock()
    battle._check_distance_with_lock = Mock()
    battle._check_battle_end = Mock()
    assert battle.check_battle_state(wide, 100, check_distance=True, sync=True)
    assert battle.is_normal_attack_btn_available.call_args.args[0] is wide
    assert battle.check_btn_ban.call_args.args[0][0, 0, 0] == 3
    assert battle.dodge_context.check_dodge_flash.call_args.args[0][0, 0, 0] == 2
    assert battle.check_quick_assist.call_args.args[0][0, 0, 0] == 3
    assert battle.check_switch_backup.call_args.args[0][0, 0, 0] == 3
    assert battle.agent_context.check_agent_related.call_args.args[0] is wide
    assert battle.target_context.run_all_checks.call_args.args[0] is wide
    assert battle._check_distance_with_lock.call_args.args[0][0, 0, 0] == 2
    assert not battle.check_battle_state(wide, 101, check_battle_end_normal_result=True, sync=True)
    assert battle.check_chain_attack.call_args.args[0][0, 0, 0] == 2
    assert battle._check_battle_end.call_args.args[0][0, 0, 0] == 2


def test_lock_is_centered_and_boss_avatar_is_right_aligned(battle: AutoBattleContext, wide: np.ndarray) -> None:
    target = battle.target_context
    target._current_intervals = {
        task.task_id: 0.25 if task.task_id in ('lock_on', 'boss_avatar') else 0 for task in target.tasks
    }
    seen = {}

    def record_view(view: np.ndarray, task: DetectionTask) -> tuple[None, list]:
        seen[task.task_id] = view[0, 0, 0]
        return None, []

    target.checker.run_task = record_view
    target.run_all_checks(wide, 100)
    assert seen == {'lock_on': 2, 'boss_avatar': 3}
