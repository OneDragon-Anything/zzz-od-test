"""游戏控制器负责手柄转向，前台位移交给当前平台的鼠标驱动。"""

import sys
from unittest.mock import Mock

import pytest

from zzz_od.controller.zzz_pc_controller import PcControllerBase, ZPcController


@pytest.fixture
def keyboard_controller(monkeypatch):
    from one_dragon.base.controller.pc_button import keyboard_mouse_controller as device

    monkeypatch.setattr(device.keyboard, 'Controller', Mock)
    monkeypatch.setattr(device.mouse, 'Controller', Mock)
    controller = object.__new__(ZPcController)
    controller.btn_controller = device.KeyboardMouseController()
    controller.background_mode = False
    controller.is_moving = False
    controller.action_keys = {'move_w': 'w'}
    return controller


def test_forward_key_recording_replays_only_after_a_successful_press(keyboard_controller):
    from one_dragon.base.controller.pc_button import keyboard_mouse_controller as device
    from one_dragon.base.controller.pc_button.pc_button_listener import PcButtonListener

    controller = keyboard_controller
    listener = object.__new__(PcButtonListener)
    recorded = []
    listener._call_button_tap_callback = recorded.append
    # 无字符、无物理键码的输入事件，以及越界键码都不能覆盖先前的有效绑定。
    listener._on_keyboard_press(device.keyboard.KeyCode())
    listener._on_keyboard_press(device.keyboard.KeyCode.from_vk(999))
    assert not recorded
    listener._on_keyboard_press(device.keyboard.KeyCode.from_vk(110))
    assert recorded == ['vk_110']
    controller.action_keys = {'move_w': recorded[0]}
    keyboard = controller.btn_controller.keyboard
    keyboard.press.side_effect = [RuntimeError('device unavailable'), None]
    with pytest.raises(RuntimeError, match='device unavailable'):
        controller.start_moving_forward()
    assert not controller.is_moving
    assert not controller.btn_controller.is_held(recorded[0])
    controller.start_moving_forward()
    assert controller.is_moving
    assert keyboard.press.call_args.args[0].vk == 110
    controller.stop_moving_forward()
    assert keyboard.release.call_args.args[0].vk == 110
    assert not controller.is_moving
    controller.action_keys['move_w'] = 'vk_999'
    controller.start_moving_forward()
    assert not controller.is_moving and keyboard.press.call_count == 2


def test_pause_during_forward_key_check_does_not_restore_old_state(keyboard_controller, monkeypatch):
    controller = keyboard_controller
    buttons = controller.btn_controller
    is_held = buttons.is_held

    def pause_after_read(key):
        held = is_held(key)
        if held:
            # 模拟暂停在读取键态之后、调用方拿到结果之前完成松键。
            monkeypatch.setattr(buttons, 'is_held', is_held)
            controller.stop_moving_forward()
        return held

    monkeypatch.setattr(buttons, 'is_held', pause_after_read)
    controller.start_moving_forward()
    assert not is_held('w') and not controller.is_moving
    controller.start_moving_forward()
    controller.start_moving_forward()
    assert is_held('w') and buttons.keyboard.press.call_count == 2

    # 设备单独释放不会更新游戏控制器的缓存，下一次前进仍须补按。
    buttons.reset()
    controller.start_moving_forward()
    assert is_held('w') and buttons.keyboard.press.call_count == 3


def test_gamepad_forward_keeps_single_press_until_stopped():
    controller = object.__new__(ZPcController)
    controller.is_moving = False
    controller.btn_controller = Mock(spec=['press', 'release'])
    controller.background_mode = False
    controller.action_keys = {'move_w': 'xbox_ls_up'}
    controller.start_moving_forward()
    controller.start_moving_forward()
    controller.btn_controller.press.assert_called_once_with('xbox_ls_up', None)
    controller.stop_moving_forward()
    controller.btn_controller.release.assert_called_once_with('xbox_ls_up')
    assert not controller.is_moving


@pytest.mark.parametrize('background_mode', [False, True])
def test_game_controller_dispatches_relative_motion(monkeypatch, background_mode):
    controller = object.__new__(ZPcController)
    controller.background_mode = background_mode
    mouse = Mock()
    monkeypatch.setattr(PcControllerBase, 'move_mouse_relative', mouse)
    pad = Mock()
    monkeypatch.setattr(controller, '_gamepad_turn', pad)

    controller.move_mouse_relative(0, 0)
    pad.assert_not_called()
    mouse.assert_not_called()
    controller.move_mouse_relative(18.4, -11.7)
    if background_mode:
        pad.assert_called_once_with(18.4, -11.7)
        mouse.assert_not_called()
    else:
        mouse.assert_called_once_with(18.4, -11.7)
        pad.assert_not_called()


@pytest.mark.skipif(sys.platform != 'win32', reason='Win32 Raw Input')
def test_windows_mouse_preserves_raw_relative_offsets(monkeypatch):
    from one_dragon.base.controller import pc_controller_base as windows

    native = object.__new__(windows.PcControllerBase)
    mode = Mock()
    device = Mock()
    monkeypatch.setattr(native, '_ensure_mouse_mode', mode)
    monkeypatch.setattr(windows, 'ctypes', device)
    native.move_mouse_relative(18.4, -11.7)
    mode.assert_called_once_with()
    device.windll.user32.mouse_event.assert_called_once_with(0x0001, 18, -11, 0, 0)
