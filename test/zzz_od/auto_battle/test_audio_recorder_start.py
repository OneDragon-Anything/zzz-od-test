"""音频驱动仅在 Windows 注册捕获任务。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zzz_od.auto_battle import auto_battle_dodge_context as dodge


@pytest.mark.parametrize('platform, enabled', [('win32', True), ('darwin', False)])
def test_wasapi_capture_only_starts_on_supported_platform(monkeypatch, platform, enabled):
    # 测试只观察任务提交，避免触及真实扬声器或后台线程。
    pool = Mock()
    monkeypatch.setattr(dodge, 'sys', SimpleNamespace(platform=platform))
    monkeypatch.setattr(dodge, '_dodge_check_executor', pool)
    recorder = dodge.AudioRecorder()
    recorder.start_running_async()
    recorder.start_running_async()
    assert recorder.running is enabled
    if enabled:
        pool.submit.assert_called_once_with(recorder._record_loop)
    else:
        pool.submit.assert_not_called()
