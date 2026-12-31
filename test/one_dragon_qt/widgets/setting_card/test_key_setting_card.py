from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shiboken6
from pynput import keyboard
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import QApplication, QWidget

from one_dragon.base.controller.pc_button import raw_input as raw
from one_dragon_qt.widgets.setting_card.key_setting_card import KeySettingCard
from zzz_od.gui.app import AppWindow, MainAppWindowBase
from zzz_od.gui.view.devtools.agent_template_hotkey import HotkeyListener


def test_capture_cancel_destroy_and_combo(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(raw, '_change', lambda *args, **kwargs: None)
    card = KeySettingCard(QIcon(), '测试')
    values = []
    card.value_changed.connect(values.append)
    hotkey = HotkeyListener()
    hotkey.combos = {'ctrl+shift+f8'}
    hits = []
    hotkey.pressed.connect(hits.append)
    hotkey.recorded.connect(hits.append)
    hotkey.start()
    try:
        card.btn.click()
        first = card.button_listener
        first.on_button_tap('f6')
        card.btn.click()
        card.btn.click()
        second = card.button_listener
        second.on_button_tap('f7')
        second.on_button_tap('f8')
        app.processEvents()
        assert values == ['f7'] and not second.keyboard_listener.running
        card.btn.click()
        current = card.button_listener
        shiboken6.delete(card)
        assert not current.mouse_listener.running
        listener = hotkey._listener
        for key in (keyboard.Key.shift_l, keyboard.Key.ctrl_r, keyboard.Key.f8, keyboard.Key.f8):
            listener.callback(key, True)
        app.processEvents()
        assert hits == ['ctrl+shift+f8']
        hotkey.recording = True
        listener.callback(keyboard.Key.shift_l, False)
        listener.callback(keyboard.Key.f8, False)
        listener.callback(keyboard.Key.f8, True)
        app.processEvents()
        assert hits[-1] == 'ctrl+f8'
        listener.callback(keyboard.Key.f9, True)
        hotkey.stop()
        app.processEvents()
        assert len(hits) == 2
    finally:
        hotkey.stop()
        if shiboken6.isValid(card):
            shiboken6.delete(card)
    assert raw._receiver.thread is None


def test_close_veto_preserves_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    window = AppWindow.__new__(AppWindow)
    QWidget.__init__(window)
    stop = Mock()
    window.ctx = SimpleNamespace(_stop_btn_listener=stop)
    try:
        event = QCloseEvent()
        monkeypatch.setattr(MainAppWindowBase, 'closeEvent', lambda self, e: e.ignore())
        window.closeEvent(event)
        stop.assert_not_called()
        monkeypatch.setattr(MainAppWindowBase, 'closeEvent', lambda self, e: e.accept())
        window.closeEvent(event)
        stop.assert_called_once_with()
    finally:
        shiboken6.delete(window)
        app.processEvents()
