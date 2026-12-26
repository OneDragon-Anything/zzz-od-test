"""角色切换-冷却中 状态检测测试。

切人按钮禁用时图标灰暗，可用时图标为灰白或支援黄；按图标区亮像素占比判定。
验证灰暗图标写入该状态、亮图标清除该状态。
"""
from unittest.mock import MagicMock, patch

import numpy as np

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.auto_battle_state import BattleStateEnum

_BTN_RECT = Rect(1731, 920, 1827, 1016)


def _make_auto_battle_context() -> AutoBattleContext:
    ctx = MagicMock()
    ctx.project_config.screen_standard_width = 1920
    abc = AutoBattleContext(ctx)
    abc.area_btn_switch = ScreenArea(area_name='按键-切换角色', pc_rect=_BTN_RECT)
    return abc


def _make_screen(icon_value: int) -> np.ndarray:
    """整屏全黑，只在切人按钮裁剪块中心 44×44 的图标区填充指定灰度。"""
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[920 + 26:920 + 70, 1731 + 26:1731 + 70] = icon_value
    return screen


def test_switch_cooldown_state_recorded_when_icon_dark() -> None:
    """图标灰暗（禁用）→ 写入 角色切换-冷却中。"""
    abc = _make_auto_battle_context()
    with patch('zzz_od.auto_battle.auto_battle_context.debug_utils.save_debug_image'):
        abc._check_switch_cooldown(_make_screen(50), 100.0)

    recorder = abc.state_record_service.get_state_recorder(
        BattleStateEnum.STATUS_SWITCH_COOLDOWN.value)
    assert recorder is not None
    assert recorder.last_record_time == 100.0


def test_switch_cooldown_state_cleared_when_icon_bright() -> None:
    """图标变亮（可切人）→ 清除 角色切换-冷却中。"""
    abc = _make_auto_battle_context()
    with patch('zzz_od.auto_battle.auto_battle_context.debug_utils.save_debug_image'):
        abc._check_switch_cooldown(_make_screen(50), 100.0)
        abc._check_switch_cooldown(_make_screen(200), 200.0)

    recorder = abc.state_record_service.get_state_recorder(
        BattleStateEnum.STATUS_SWITCH_COOLDOWN.value)
    assert recorder is not None
    assert recorder.last_record_time == 0
