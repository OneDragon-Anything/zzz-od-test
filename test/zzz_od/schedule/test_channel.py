from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zzz_od.schedule.channel import ScheduleChannel
from zzz_od.schedule.model import Plan


def test_forward_to_current_window_without_activation(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
    primary = ScheduleChannel(tmp_path, 'test')
    requests: list[str] = []
    primary.requested.connect(requests.append)
    primary.activate.connect(lambda: requests.append('activate'))
    assert primary.open(None)
    plan = Plan()

    # Qt 的同步等待可能持有 Python 解释器锁，必须由独立进程接收回执。
    client = """
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from zzz_od.schedule.channel import ScheduleChannel
app = QCoreApplication([])
channel = ScheduleChannel(Path(sys.argv[1]), 'test')
for request in (sys.argv[2], None):
    assert not channel.open(request)
channel.close()
"""
    try:
        with subprocess.Popen([sys.executable, '-B', '-c', client, str(tmp_path), plan.id]) as worker:
            while worker.poll() is None:
                QTest.qWait(10)
            assert worker.returncode == 0, requests
        assert requests == [plan.id, 'activate']
        with pytest.raises(ValueError, match='标识'):
            ScheduleChannel(tmp_path, 'test').open('bad request')
    finally:
        primary.close()
        app.processEvents()
    second = ScheduleChannel(tmp_path, 'test')
    assert second.open(None)
    second.close()
