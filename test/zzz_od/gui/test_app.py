from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
import pywintypes

from zzz_od.gui import app
from zzz_od.utils.windows_scheduler import LaunchCommand


def test_manual_source_requests_admin_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = Mock()
    command = LaunchCommand(tmp_path / '虚拟 环境' / 'pythonw.exe', tmp_path / 'src', False)
    monkeypatch.setattr(app.shell, 'ShellExecuteEx', launch)
    monkeypatch.setattr(app.pyuac, 'isUserAdmin', lambda: False)
    monkeypatch.setattr(LaunchCommand, 'current', lambda: command)
    assert not app._ensure_admin(None, False)
    launch.assert_called_once_with(
        lpVerb='runas', lpFile=str(command.executable), lpParameters='-m zzz_od.gui.app --admin-requested',
        lpDirectory=str(command.directory), nShow=app.win32con.SW_SHOWNORMAL,
    )
    with pytest.raises(RuntimeError, match='未取得'):
        app._ensure_admin(None, True)
    launch.assert_called_once()
    launch.side_effect = pywintypes.error(1223, 'ShellExecuteEx', '取消')
    assert not app._ensure_admin(None, False)
    launch.side_effect = pywintypes.error(5, 'ShellExecuteEx', '拒绝访问')
    with pytest.raises(RuntimeError, match='Windows 错误 5'):
        app._ensure_admin(None, False)


def test_unattended_launch_never_asks_for_uac(monkeypatch: pytest.MonkeyPatch) -> None:
    launch = Mock()
    monkeypatch.setattr(app.shell, 'ShellExecuteEx', launch)
    monkeypatch.setattr(app.pyuac, 'isUserAdmin', lambda: False)
    with pytest.raises(SystemExit) as stopped:
        app._ensure_admin('a' * 32, False)
    assert stopped.value.code == 1
    monkeypatch.setattr(app.pyuac, 'isUserAdmin', lambda: True)
    assert app._ensure_admin('a' * 32, False)
    assert app._ensure_admin(None, True)
    launch.assert_not_called()
