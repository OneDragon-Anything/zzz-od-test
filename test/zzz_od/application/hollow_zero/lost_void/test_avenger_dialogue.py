"""清算时刻关底，战斗过程中切到黄金复仇者对话。"""
from unittest.mock import Mock, patch

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    WatchdogOperationMixin,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)
from zzz_od.operation.battle.base import BattleOpBase
from zzz_od.operation.battle.lost_void import LostVoidBattleOp


class _WatchedLevel(WatchdogOperationMixin, LostVoidRunLevel):
    watchdog_max_rounds = 24


def test_avenger_dialogue_to_result(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """战斗中途出现对话，先停战，下一帧选对话，再由结算页结束本层。"""
    ctrl = FixtureController(test_context, 1920, 1080)
    monkeypatch.setattr(test_context, 'controller', ctrl)
    ctrl.set_phases([{'frame': ('战斗画面', '默认')}])
    op = _WatchedLevel(test_context, LostVoidRegionType.BOSS)
    op.boss_pre_battle = False  # 已经过开场交互，进入战斗节点后才弹出对话
    op._init_watchdog()
    auto = test_context.auto_battle_context
    phases = [
        {'frame': ('迷失之地-大世界', '黄金复仇者'), 'exit': ('on_click_in', [1470, 660, 1890, 717])},
        {'frame': ('迷失之地-挑战结果', '确定态'), 'exit': ('on_click_in', '迷失之地-挑战结果', '按钮-确定')},
        {'frame': ('大世界', '普通')},
    ]
    monkeypatch.setattr(auto, 'start_auto_battle', lambda: ctrl.set_phases(phases))
    # 模拟丢失普攻按钮后的非战斗帧，保留真实画面识别、OCR、点击和节点流转。
    check = Mock(return_value=False)
    monkeypatch.setattr(auto, 'check_battle_state', check)
    stopped_at = []
    monkeypatch.setattr(auto, 'stop_auto_battle', lambda: stopped_at.append(len(ctrl.recorded_clicks)))
    screenshot = ctrl.screenshot

    def next_frame(independent: bool = False):
        # 每次取帧推进一秒，跳过战中判定的真实时间节流。
        timestamp, screen = screenshot(independent)
        return timestamp + check.call_count, screen

    monkeypatch.setattr(ctrl, 'screenshot', next_frame)
    enter_running_state(test_context)
    try:
        with fast_sleep(op):
            result = op.execute()
    finally:
        reset_running_state(test_context, op)

    assert result.success and result.status == LostVoidRunLevel.STATUS_NEXT_LEVEL
    assert check.call_count == 3
    assert stopped_at == [0]
    assert ctrl.phase_idx == len(phases) - 1
    assert len(ctrl.recorded_clicks) == 2


@pytest.mark.parametrize('standalone', [False, True])
@pytest.mark.parametrize('missing', [None, '区域-对话角色名称', '区域-右侧对话图标'])
def test_avenger_dialogue_signals(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch, standalone: bool, missing: str | None,
) -> None:
    """两条战斗入口都需要角色名和选项同时出现，单帧或缺任一信号都不能停战。"""
    screen = test_context.load_screen('迷失之地-大世界', '黄金复仇者').copy()
    if missing:
        rect = test_context.screen_loader.get_area('迷失之地-大世界', missing).rect
        screen[rect.y1:rect.y2, rect.x1:rect.x2] = 0

    auto = test_context.auto_battle_context
    monkeypatch.setattr(auto, 'check_battle_state', Mock(return_value=False))
    monkeypatch.setattr(test_context.lost_void, 'detector', Mock())
    if standalone:
        op = LostVoidBattleOp(test_context, LostVoidRegionType.BOSS)
        run_round = op.auto_battle
        expected = BattleOpBase.STATUS_NEED_MOVE
    else:
        op = LostVoidRunLevel(test_context, LostVoidRegionType.BOSS)
        run_round = op.in_battle
        expected = '识别正在交互'
    op.last_screenshot = screen
    with patch.object(auto, 'stop_auto_battle') as stop, patch.object(test_context.controller, 'click') as click, fast_sleep(op):
        for i in range(1, 4):
            op.last_screenshot_time = float(i)
            result = run_round()
            if i < 3 or missing:
                assert not result.is_success
                stop.assert_not_called()
            else:
                assert result.is_success and result.status == expected
                stop.assert_called_once()
        click.assert_not_called()
