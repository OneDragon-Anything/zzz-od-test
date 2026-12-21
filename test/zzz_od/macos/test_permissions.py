import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='macOS 系统权限')


def test_read_permissions_returns_independent_process_probes(monkeypatch):
    from zzz_od.macos import permissions

    monkeypatch.setattr(permissions.ax, 'AXIsProcessTrusted', lambda: True)
    monkeypatch.setattr(permissions.cg, 'CGPreflightScreenCaptureAccess', lambda: False)
    monkeypatch.setattr(permissions.cg, 'CGPreflightPostEventAccess', lambda: False)
    monkeypatch.setattr(permissions.cg, 'CGPreflightListenEventAccess', lambda: True)
    assert permissions.read_permissions() == {
        '辅助功能': True, '屏幕录制': False, '模拟输入': False, '输入监控': True,
    }
