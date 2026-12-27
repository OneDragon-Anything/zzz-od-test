"""命令行服务管理的进程所有权与失败收尾，套接字和子进程均使用替身。"""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

import zzz_od

pytestmark = pytest.mark.skipif(
    sys.platform != 'darwin', reason='服务进程管理使用 macOS 文件锁'
)


@pytest.fixture
def service(tmp_path):
    script = Path(zzz_od.__file__).resolve().parents[2] / 'tools/macos/service.py'
    spec = importlib.util.spec_from_file_location('mac_service', script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.PID_FILE = tmp_path / 'server.json'
    mod.LOG = tmp_path / 'server.log'
    return mod


def test_duplicate_start_keeps_managed_process(service):
    service.managed_process = lambda: object()
    service.ready = lambda: True
    service.subprocess = Mock()
    service.start()
    service.subprocess.Popen.assert_not_called()


def test_stop_ignores_reused_pid(service):
    service.PID_FILE.write_text(json.dumps({'pid': 7, 'created': 123.0}))
    process = Mock()
    process.create_time.return_value = 456.0
    service.psutil = SimpleNamespace(Process=lambda _: process)
    service.stop()
    process.terminate.assert_not_called()


@pytest.mark.parametrize('finishes', [True, False], ids=['idle', 'still_running'])
def test_stop_waits_for_active_task_before_terminating(service, finishes):
    service.PID_FILE.write_text(json.dumps({'pid': 7, 'created': 123.0}))
    process = Mock()
    process.create_time.return_value = 123.0
    process.cwd.return_value = str(service.ROOT)
    process.cmdline.return_value = ['python', '-m', service.MODULE]
    service.psutil = SimpleNamespace(Process=lambda _: process)
    service.time = Mock()
    events = []

    def request(path, *, post=False, **kwargs):
        if path == '/health':
            return {'server': 'zzz_od', 'ready': True}
        if path == '/game/stop':
            assert post
            events.append('cancel')
            return {}
        assert path == '/game/status'
        state = 'idle' if finishes and 'cancel' in events else 'running'
        events.append(state)
        return {'state': state}

    service.api = request
    process.terminate.side_effect = lambda: events.append('terminate')
    process.wait.side_effect = lambda **kwargs: events.append('wait')
    if finishes:
        service.stop()
        assert events == ['running', 'cancel', 'idle', 'terminate', 'wait']
        assert not service.PID_FILE.exists()
    else:
        with pytest.raises(SystemExit, match='任务正在收尾'):
            service.stop()
        assert events.count('cancel') == 1
        process.terminate.assert_not_called()
        assert service.PID_FILE.exists()


def test_run_requires_explicit_id_and_propagates_rejection(service, monkeypatch):
    service.managed_process = lambda: object()
    service.ready = lambda: True
    service.api = Mock(return_value={'started': False})
    monkeypatch.setattr(sys, 'argv', ['onedragon', 'run'])
    with pytest.raises(SystemExit) as error:
        service.main()
    assert error.value.code == 2
    service.api.assert_not_called()

    monkeypatch.setattr(sys, 'argv', ['onedragon', 'run', 'daily_signin'])
    with pytest.raises(SystemExit) as error:
        service.main()
    assert error.value.code == 1
    service.api.assert_called_once()
    url = urlsplit(service.api.call_args.args[0])
    assert service.api.call_args.kwargs['post']
    assert url.path == '/game/run/standalone'
    assert parse_qs(url.query) == {'app_id': ['daily_signin'], 'block': ['false']}


def test_pid_write_failure_reaps_own_child(service, tmp_path):
    service.PID_FILE = tmp_path / 'missing' / 'server.json'
    service.socket = MagicMock()
    service.psutil = MagicMock()
    service.psutil.Process.return_value.create_time.return_value = 123.0
    service.subprocess = MagicMock()
    child = service.subprocess.Popen.return_value
    child.pid = 7
    child.poll.return_value = None
    with pytest.raises(OSError):
        service.start()
    child.terminate.assert_called_once()
    child.wait.assert_called_once()
