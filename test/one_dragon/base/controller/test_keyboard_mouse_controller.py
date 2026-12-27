from unittest.mock import Mock

from one_dragon.base.controller.pc_button import keyboard_mouse_controller


def test_held_key_tracks_only_pending_release(monkeypatch):
    monkeypatch.setattr(keyboard_mouse_controller.keyboard, 'Controller', Mock)
    monkeypatch.setattr(keyboard_mouse_controller.mouse, 'Controller', Mock)
    channel = keyboard_mouse_controller.KeyboardMouseController()
    assert not channel.is_held('mouse_left')
    channel.press('mouse_left')
    assert channel.is_held('mouse_left')
    channel.reset()
    assert not channel.is_held('mouse_left')
    channel.press('mouse_left', press_time=0)
    assert not channel.is_held('mouse_left')
