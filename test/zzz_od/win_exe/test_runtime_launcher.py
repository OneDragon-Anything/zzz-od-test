from __future__ import annotations

import sys
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from one_dragon.launcher.runtime_launcher import RuntimeLauncher
from zzz_od.schedule.model import Plan

if TYPE_CHECKING:
    from pathlib import Path


def test_schedule_argument_skips_code_sync_only_on_timed_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 集成启动器会在导入时检查 EXE 旁的源码目录，不依赖本机是否安装了发行版。
    (tmp_path / 'src').mkdir()
    monkeypatch.setattr(sys, 'executable', str(tmp_path / 'test.exe'))
    from zzz_od.win_exe.runtime_launcher import ZLauncher

    sync = Mock()
    open_gui = Mock()
    monkeypatch.setattr(RuntimeLauncher, '_sync_code', sync)
    monkeypatch.setattr(ZLauncher, '_hide_console', Mock())
    monkeypatch.setattr(ZLauncher, '_do_run_gui', open_gui)
    monkeypatch.setattr('pyuac.isUserAdmin', lambda: True)
    plan = Plan()
    monkeypatch.setattr(sys, 'argv', ['test.exe', '--schedule-id', plan.id])
    launcher = ZLauncher()
    launcher.run()
    assert launcher.args.schedule_id == plan.id
    open_gui.assert_called_once()
    sync.assert_not_called()
    monkeypatch.setattr(sys, 'argv', ['test.exe'])
    ZLauncher().run()
    sync.assert_called_once()

    elevate = Mock()
    monkeypatch.setattr('pyuac.isUserAdmin', lambda: False)
    monkeypatch.setattr('pyuac.runAsAdmin', elevate)
    monkeypatch.setattr(sys, 'argv', ['test.exe', '--schedule-id', plan.id])
    with pytest.raises(SystemExit) as refused:
        ZLauncher().run()
    assert refused.value.code != 0
    elevate.assert_not_called()
    monkeypatch.setattr(sys, 'argv', ['test.exe'])
    with pytest.raises(SystemExit):
        ZLauncher().run()
    elevate.assert_called_once()
