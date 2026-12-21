from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.base.config.game_account_config import GameAccountConfig
from one_dragon.base.config.yaml_operator import YamlOperator
from one_dragon.utils import os_utils
from zzz_od.cloud import pc


def account():
    cfg = GameAccountConfig.__new__(GameAccountConfig)
    YamlOperator.__init__(cfg)
    return cfg


def test_local_path_survives_cloud_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    directory = tmp_path / 'config' / '01'
    directory.mkdir(parents=True)
    old_config = directory / 'game_account.yml'
    old_config.write_text('game_path: local-client\n', encoding='utf-8')
    cfg = GameAccountConfig(1)
    assert cfg.client_type == 'local' and cfg.game_client == 'cn'
    assert old_config.read_text(encoding='utf-8') == 'game_path: local-client\n'
    cfg.client_type = 'cloud'
    assert cfg.game_client == 'cloud' and cfg.game_path == ''
    cfg.game_path = 'cloud-client'
    other = GameAccountConfig(2)
    other.game_path = 'local-client'
    assert GameAccountConfig.is_different_game_path(1, 2)
    assert not GameAccountConfig.has_multi_instance_same_client(1, [1, 2])
    cfg.client_type = 'local'
    assert cfg.game_path == 'local-client'
    assert not GameAccountConfig.is_different_game_path(1, 2)
    assert GameAccountConfig.has_multi_instance_same_client(1, [1, 2])
    cfg.client_type = 'cloud'
    assert cfg.game_path == 'cloud-client'


def test_lobby_activation_and_window_selection(tmp_path, monkeypatch):
    cfg = account()
    cfg.client_type = 'cloud'
    device = Mock()
    host = pc.create_cloud_window(SimpleNamespace(game_account_config=cfg), device)
    device.game_win.update_win_title.assert_called_once_with('云·绝区零', selector=host.select_window)
    chooser = host.select_window
    first, second = (SimpleNamespace(isActive=False), SimpleNamespace(isActive=True))
    assert chooser([first]) is first
    assert chooser([first, second]) is second
    second.isActive = False
    launch = Mock()
    monkeypatch.setattr(pc.subprocess, 'Popen', launch)
    device.game_win.is_win_valid = False
    assert chooser([first, second]) is None
    with pytest.raises(RuntimeError, match='多个同名'):
        host.open()
    launch.assert_not_called()
    assert chooser([]) is None
    with pytest.raises(FileNotFoundError):
        host.open()
    executable = tmp_path / 'client with spaces.exe'
    executable.touch()
    cfg.game_path = str(executable)
    host.open()
    launch.assert_called_once_with([str(executable)], cwd=tmp_path)
    device.game_win.is_win_valid = True
    host.open()
    device.active_window.assert_called_once_with()
    assert launch.call_count == 1


def test_replaced_window_is_rediscovered_before_launch(monkeypatch):
    device = Mock()
    window = device.game_win
    window.is_win_valid = False
    window.refresh_win.side_effect = lambda: setattr(window, 'is_win_valid', True)
    host = pc.create_cloud_window(SimpleNamespace(game_account_config=account()), device)
    launch = Mock()
    monkeypatch.setattr(pc.subprocess, 'Popen', launch)
    host.open()
    device.active_window.assert_called_once_with()
    launch.assert_not_called()


@pytest.mark.parametrize('replacement', [True, False])
def test_entry_refreshes_stale_handle_without_relaunch(monkeypatch, replacement):
    device = Mock()
    window = device.game_win
    window.is_win_valid = False
    window.is_win_active = replacement
    window.refresh_win.side_effect = lambda: setattr(window, 'is_win_valid', replacement)
    launch = Mock()
    monkeypatch.setattr(pc.subprocess, 'Popen', launch)
    host = pc.create_cloud_window(SimpleNamespace(game_account_config=account()), device)

    assert host.recover_entry_focus() is replacement
    window.refresh_win.assert_called_once_with()
    assert device.active_window.called is replacement
    launch.assert_not_called()


def test_valid_window_retries_activation_until_focus_is_confirmed():
    device = Mock()
    window = device.game_win
    window.is_win_valid = True
    window.is_win_active = False
    host = pc.PcCloudWindow(SimpleNamespace(), device)
    assert not host.recover_entry_focus()
    window.is_win_active = True
    assert host.recover_entry_focus()
    assert device.active_window.call_count == 2
    window.refresh_win.assert_not_called()


def test_cloud_account_page_refresh_and_busy_change():
    from zzz_od.gui.view.setting.zzz_setting_instance_interface import (
        ZSettingInstanceInterface,
    )

    cfg = account()
    page = Mock()
    page.ctx.game_account_config = cfg
    page.ctx.run_context.is_context_stop = False
    ZSettingInstanceInterface._change_client_type(page, 1, 'cloud')
    page.client_type_opt.setValue.assert_called_once_with('local', emit_signal=False)
    page.ctx.init_controller.assert_not_called()
    page.ctx.run_context.is_context_stop = True
    ZSettingInstanceInterface._change_client_type(page, 1, 'cloud')
    assert cfg.client_type == 'cloud'
    page.ctx.init_controller.assert_called_once_with()


@pytest.fixture
def pc_game_window():
    import sys

    if sys.platform != 'win32':
        pytest.skip('Windows PC 窗口驱动')
    from one_dragon.base.controller import pc_game_window

    return pc_game_window


def test_pc_driver_matches_exact_custom_title_only(monkeypatch, pc_game_window):
    cfg = account()
    cfg.use_custom_win_title = True
    cfg.custom_win_title = '我的云游戏'
    driver = pc_game_window.PcGameWindow()
    pc.create_cloud_window(SimpleNamespace(game_account_config=cfg), SimpleNamespace(game_win=driver))
    game = SimpleNamespace(title=cfg.custom_win_title, isActive=False, _hWnd=11)
    help_window = SimpleNamespace(title=cfg.custom_win_title + ' - 帮助', isActive=True, _hWnd=12)
    candidates = [game, help_window]
    lookup = Mock(return_value=candidates)
    monkeypatch.setattr(pc_game_window.pyautogui, 'getWindowsWithTitle', lookup)
    driver.init_win()
    lookup.assert_called_once_with(cfg.custom_win_title)
    assert driver.get_hwnd() == game._hWnd
    candidates.remove(game)
    driver.refresh_win()
    assert driver.get_hwnd() is None


def test_pc_driver_returns_to_default_title_matching(monkeypatch, pc_game_window):
    driver = pc_game_window.PcGameWindow()
    target = SimpleNamespace(title='云·绝区零', isActive=True, _hWnd=11)
    other = SimpleNamespace(title='云·绝区零', isActive=False, _hWnd=12)
    monkeypatch.setattr(pc_game_window.pyautogui, 'getWindowsWithTitle', lambda title: [target, other])
    cfg = account()
    host = pc.create_cloud_window(SimpleNamespace(game_account_config=cfg), SimpleNamespace(game_win=driver))
    driver.init_win()
    assert driver.get_hwnd() == target._hWnd
    # 模拟大厅窗口销毁，串流窗口重新创建。保留真实 PcGameWindow 的缓存与选择器。
    user32 = SimpleNamespace(IsWindow=lambda hwnd: int(hwnd == other._hWnd))
    monkeypatch.setattr(pc_game_window, 'ctypes', SimpleNamespace(windll=SimpleNamespace(user32=user32)))
    host.controller.active_window = Mock()
    target.isActive = False
    other.isActive = True
    assert host.recover_entry_focus()
    assert driver.get_hwnd() == other._hWnd
    host.controller.active_window.assert_called_once_with()
    other.isActive = False
    driver.init_win()
    assert driver.get_hwnd() is None
    with pytest.raises(RuntimeError, match='多个同名'):
        host.open()
    driver.update_win_title('云·绝区零')
    driver.init_win()
    assert driver.get_hwnd() == other._hWnd


def test_cloud_modules_load_without_native_drivers():
    """云会话与画面识别可单独加载，设备驱动只在选择平台后加载。"""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from zzz_od import cloud

    src = Path(cloud.__file__).resolve().parents[2]
    program = """
import sys

class BlockNativeDrivers:
    def find_spec(self, fullname, path=None, target=None):
        root = fullname.split('.')[0]
        if fullname.startswith('zzz_od.macos') or root.startswith('win32') or root in {
            'AppKit', 'Quartz', 'ApplicationServices', 'pynput', 'pywintypes'
        }:
            raise AssertionError('云会话载入了平台驱动 ' + fullname)

sys.meta_path.insert(0, BlockNativeDrivers())
from zzz_od.cloud import client, context, pc, screens, session
"""
    subprocess.run([sys.executable, '-c', program], check=True, env={**os.environ, 'PYTHONPATH': str(src)})
