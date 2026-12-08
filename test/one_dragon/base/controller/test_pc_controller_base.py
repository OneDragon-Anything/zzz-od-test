from unittest.mock import patch

import pytest

from one_dragon.base.controller.pc_button import pc_button_utils
from one_dragon.base.controller.pc_controller_base import PcControllerBase


def test_background_mode_stays_off_when_gamepad_init_raises() -> None:
    """虚拟手柄创建抛异常时，后台模式不能被置为已启用，按键仍走原来的控制器。"""
    controller = PcControllerBase(screenshot_method='')
    controller_before = controller.btn_controller

    with (
        patch.object(pc_button_utils, 'is_vgamepad_installed', return_value=True),
        patch(
            'one_dragon.base.controller.pc_controller_base.XboxButtonController',
            side_effect=OSError('ViGEmClient.dll'),
        ),
        pytest.raises(OSError, match='ViGEmClient.dll'),
    ):
        controller.enable_background_mode()

    assert controller.background_mode is False
    assert controller.btn_controller is controller_before
