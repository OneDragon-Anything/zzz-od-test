from types import SimpleNamespace
from unittest.mock import Mock

from zzz_od.application.battle_assistant import battle_assistant_input_mode as mode


def test_cloud_forces_foreground_without_changing_saved_assistant_mode(monkeypatch):
    device = Mock(cloud_session=object())
    ctx = SimpleNamespace(
        controller=device,
        battle_assistant_config=SimpleNamespace(background_mode=True),
        game_config=SimpleNamespace(background_gamepad_type='xbox', xbox_key_press_time=0.05),
    )
    probe = Mock(return_value=True)
    monkeypatch.setattr(mode.pc_button_utils, 'is_vgamepad_installed', probe)
    assert mode.apply_battle_assistant_input_mode(ctx)[0]
    device.enable_foreground_mode.assert_called_once_with()
    device.active_window.assert_called_once_with()
    probe.assert_not_called()
    device.enable_background_mode.assert_not_called()

    device.cloud_session = None
    assert mode.apply_battle_assistant_input_mode(ctx)[0]
    device.enable_background_mode.assert_called_once_with('xbox')
