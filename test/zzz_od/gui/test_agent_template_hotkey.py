"""角色模板录制、全局监听和游戏键位必须使用当前平台的键码。"""

import sys
from unittest.mock import Mock

import pytest


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows 虚拟键码')
def test_win32_keeps_stock_listener_and_virtual_keys():
    from pynput import keyboard

    from one_dragon.base.controller.pc_button import pc_button_utils as keys
    from zzz_od.gui.view.devtools import agent_template_hotkey as editor

    assert editor.KeyboardListener is keyboard.Listener
    names = keys.shortcut_key_names()
    assert editor.key_to_name(keyboard.KeyCode.from_char('\x01', vk=65), names) == 'a'
    assert editor.key_to_name(keyboard.KeyCode.from_vk(104), names) == 'numpad_8'
    assert keys.get_keyboard_button('numpad_8').vk == 104
    assert editor.hotkey_keys('alt+win+f8') == ['Alt', 'Win', 'F8']


@pytest.fixture
def mac_editor(monkeypatch):
    if sys.platform != 'darwin':
        pytest.skip('macOS Quartz 键盘事件')
    from PySide6.QtWidgets import QApplication

    from zzz_od.gui.view.devtools import agent_template_hotkey as editor

    app = QApplication.instance() or QApplication([])
    listener = editor.HotkeyListener()
    # 只在内存中把 CGEvent 交给真正的 pynput 解码器，不向前台应用发送输入。
    monkeypatch.setattr(editor.KeyboardListener, 'start', lambda _self: None)
    listener.start()
    yield listener
    listener.stop()
    app.processEvents()


def deliver(native, vk, kind, flags=0, text=None):
    import Quartz as cg

    event = cg.CGEventCreateKeyboardEvent(None, vk, kind != cg.kCGEventKeyUp)
    cg.CGEventSetType(event, kind)
    cg.CGEventSetFlags(event, flags)
    if text is not None:
        cg.CGEventKeyboardSetUnicodeString(event, len(text), text)
    native._handle_message(None, kind, event, None, False)


def test_mac_shortcuts_match_modifier_state_and_release(mac_editor):
    import Quartz as cg

    from zzz_od.gui.view.devtools import agent_template_hotkey as editor

    activated, recorded = [], []
    listener = mac_editor
    base_key = native_letter(18)
    listener.combos = {f'ctrl+shift+{base_key}', f'ctrl+{base_key}'}
    listener.pressed.connect(activated.append)
    listener.recorded.connect(recorded.append)
    ctrl, shift, cmd, option = (
        cg.kCGEventFlagMaskControl, cg.kCGEventFlagMaskShift,
        cg.kCGEventFlagMaskCommand, cg.kCGEventFlagMaskAlternate,
    )
    native = listener._listener
    deliver(native, 59, cg.kCGEventFlagsChanged, ctrl)
    deliver(native, 56, cg.kCGEventFlagsChanged, ctrl | shift)
    deliver(native, 18, cg.kCGEventKeyDown, ctrl | shift, '!')
    deliver(native, 18, cg.kCGEventKeyDown, ctrl | shift, '!')  # 长按
    deliver(native, 56, cg.kCGEventFlagsChanged, ctrl)
    deliver(native, 18, cg.kCGEventKeyUp, ctrl, '1')
    deliver(native, 18, cg.kCGEventKeyDown, ctrl, '1')
    deliver(native, 18, cg.kCGEventKeyUp, ctrl, '1')
    deliver(native, 59, cg.kCGEventFlagsChanged)
    assert activated == [f'ctrl+shift+{base_key}', f'ctrl+{base_key}']

    listener.recording = True
    deliver(native, 55, cg.kCGEventFlagsChanged, cmd)
    deliver(native, 58, cg.kCGEventFlagsChanged, cmd | option)
    deliver(native, 0, cg.kCGEventKeyDown, cmd | option, 'å')
    deliver(native, 0, cg.kCGEventKeyUp, cmd | option, 'å')
    deliver(native, 58, cg.kCGEventFlagsChanged, cmd)
    deliver(native, 55, cg.kCGEventFlagsChanged)
    deliver(native, 96, cg.kCGEventKeyDown)
    assert recorded == ['alt+win+' + native_letter(0), 'f5']
    assert editor.hotkey_keys(recorded[0])[:2] == ['Option', 'Cmd']


def native_letter(vk):
    import Quartz as cg
    from AppKit import NSEvent

    event = cg.CGEventCreateKeyboardEvent(None, vk, True)
    return NSEvent.eventWithCGEvent_(event).charactersByApplyingModifiers_(0).lower()


@pytest.mark.parametrize('vk,expected', [
    (82, 'numpad_0'), (83, 'numpad_1'), (84, 'numpad_2'), (85, 'numpad_3'),
    (86, 'numpad_4'), (87, 'numpad_5'), (88, 'numpad_6'), (89, 'numpad_7'),
    (91, 'numpad_8'), (92, 'numpad_9'), (65, 'numpad_decimal'), (67, 'numpad_multiply'),
    (69, 'numpad_add'), (71, 'numpad_clear'), (75, 'numpad_divide'), (76, 'numpad_enter'),
    (78, 'numpad_subtract'), (81, 'numpad_equal'),
])
def test_mac_keypad_editor_and_game_bindings_round_trip(mac_editor, vk, expected):
    import Quartz as cg

    from one_dragon.base.controller.pc_button.pc_button_listener import PcButtonListener
    from one_dragon.base.controller.pc_button.pc_button_utils import get_keyboard_button

    recorded = []
    mac_editor.recorded.connect(recorded.append)
    mac_editor.recording = True
    deliver(mac_editor._listener, vk, cg.kCGEventKeyDown)
    assert recorded == [expected]

    game_listener = PcButtonListener(Mock())
    game_listener._call_button_tap_callback = Mock()
    try:
        deliver(game_listener.keyboard_listener, vk, cg.kCGEventKeyDown)
        game_listener._call_button_tap_callback.assert_called_once_with(expected)
        assert get_keyboard_button(expected).vk == vk
    finally:
        game_listener.stop()
