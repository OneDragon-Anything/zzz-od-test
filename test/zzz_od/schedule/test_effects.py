from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock, call

import psutil
import pytest
import win32api

from zzz_od.schedule import effects
from zzz_od.schedule.effects import ExternalProcess, power_action, terminate_named


def test_executable_and_batch_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """批处理路径中的命令符号不能进入命令模板，EXE 也无需交给解释器。"""
    popen = Mock()
    monkeypatch.setattr(psutil, 'Popen', popen)
    monkeypatch.setattr(win32api, 'GetSystemDirectory', lambda: str(tmp_path))
    exe = tmp_path / '示例 程序.EXE'
    batch = tmp_path / '示例 & 100% !.bat'
    exe.touch()
    batch.touch()
    ExternalProcess.launch(str(exe))
    popen.assert_called_once_with([str(exe)], cwd=tmp_path)
    ExternalProcess.launch(str(batch))
    command = popen.call_args
    assert command.kwargs['cwd'] == tmp_path
    assert command.kwargs['env']['OD_SCHEDULE_PROGRAM'] == str(batch)
    assert command.kwargs['executable'] == str(tmp_path / 'cmd.exe')
    assert '%OD_SCHEDULE_PROGRAM%' in command.args[0]
    assert str(batch) not in command.args[0]
    with pytest.raises(FileNotFoundError):
        ExternalProcess.launch(str(tmp_path / 'missing.exe'))
    assert popen.call_count == 2


def test_terminate_current_user_exact_name_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同名其他用户、近似文件名及一条龙启动链都须保留。"""
    current = Mock(pid=1)
    current.username.return_value = 'test'
    current.parents.return_value = [Mock(pid=2)]
    candidates = [
        Mock(pid=pid, info={'name': name, 'username': user})
        for pid, name, user in (
            (1, 'App.exe', 'test'),
            (2, 'App.exe', 'test'),
            (3, 'APP.exe', 'other'),
            (4, 'otherApp.exe', 'test'),
            (5, 'APP.EXE', 'test'),
        )
    ]
    terminate = Mock()
    monkeypatch.setattr(effects, '_terminate', terminate)
    monkeypatch.setattr(psutil, 'Process', lambda: current)
    monkeypatch.setattr(psutil, 'process_iter', Mock(return_value=candidates))
    terminate_named(('App.exe',))
    terminate.assert_called_once_with([candidates[-1]])


def test_pause_failure_rolls_back_only_own_processes() -> None:
    """子进程拒绝暂停时，撤销已发出的暂停请求，不操作未暂停的进程。"""
    parent, child, denied = Mock(), Mock(), Mock()
    parent.children.return_value = [child, denied]
    denied.suspend.side_effect = psutil.AccessDenied()
    wrapped = ExternalProcess(parent)
    with pytest.raises(psutil.AccessDenied):
        wrapped.set_paused(True)
    parent.resume.assert_called_once()
    child.resume.assert_called_once()
    denied.resume.assert_not_called()


def test_windows_after_actions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """只模拟系统调用，验证即时操作和错误返回，无真实电源动作。"""
    run, sleep = Mock(return_value=0), Mock()
    monkeypatch.setattr(win32api, 'GetSystemDirectory', lambda: str(tmp_path))
    monkeypatch.setattr(effects.cmd_utils, 'run_command_with_code', run)
    monkeypatch.setattr(effects.cmd_utils, 'sleep_sys', sleep)
    for action in ('shutdown', 'sleep', 'hibernate', 'restart', 'logout'):
        power_action(action)
    sleep.assert_called_once_with()
    shutdown = str(tmp_path / 'shutdown.exe')
    assert run.mock_calls == [
        call([shutdown, '/s', '/t', '0'], quiet=True),
        call([shutdown, '/h'], quiet=True),
        call([shutdown, '/r', '/t', '0'], quiet=True),
        call([shutdown, '/l'], quiet=True),
    ]
    run.return_value = 1
    with pytest.raises(RuntimeError):
        power_action('shutdown')
