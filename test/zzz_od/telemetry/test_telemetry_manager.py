"""用临时配置与拦截的 HTTP 调用检查使用统计，任何用例均不向外发送数据。"""
import os
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import pytest
import yaml
from test.conftest import TestContext

from one_dragon.utils import os_utils
from zzz_od.telemetry import aliyun_web_tracking, telemetry_manager
from zzz_od.telemetry.telemetry_manager import TelemetryManager


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / 'config'
    config.mkdir()
    original = os_utils.get_path_under_work_dir

    def redirect(*parts: str) -> str:
        return str(config) if parts == ('config',) else original(*parts)

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', redirect)
    return config / 'telemetry.yml'


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Mock:
    request = Mock(return_value=SimpleNamespace(status_code=200))
    monkeypatch.setattr(aliyun_web_tracking.requests, 'get', request)
    monkeypatch.setattr(telemetry_manager.platform, 'node', Mock(return_value='sentinel-host'))
    monkeypatch.setattr(telemetry_manager.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(TelemetryManager, '_get_launcher_version', staticmethod(lambda: '2.0'))
    return request


def _manager() -> TelemetryManager:
    ctx = SimpleNamespace(
        project_config=SimpleNamespace(version='1.0'),
        git_service=SimpleNamespace(get_head_commit_id=Mock(return_value='abcdef0')),
        account='sentinel-account', password='sentinel-value',
        config={'sentinel-config': 'local'},
    )
    return TelemetryManager(ctx)


@pytest.mark.parametrize('content', [
    None, '', 'enabled: false', 'enabled: "false"', 'enabled: 1', '[]',
    'enabled: [', 'telemetry:\n  enabled: true',
])
def test_no_client_before_opt_in(config_path: Path, send: Mock, content: str | None) -> None:
    if content is not None:
        config_path.write_text(content, encoding='utf-8')
    with patch.object(telemetry_manager, 'AliyunWebTrackingClient') as client:
        manager = _manager()
        assert not manager.initialize()
        manager.shutdown()
        client.assert_not_called()
    send.assert_not_called()
    if content is None:
        assert not config_path.exists()
    else:
        assert config_path.read_text(encoding='utf-8') == content


def test_only_version_and_session_fields_leave_the_client(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\nlocal_only: sentinel-config\n', encoding='utf-8')
    manager = _manager()
    assert manager.initialize()
    manager.shutdown()
    first, last = (call.kwargs['params'] for call in send.call_args_list)
    assert first['event_name'] == 'app_launched'
    assert last['event_name'] == 'app_shutdown'
    fields = {'event_name', 'user_id', 'session_id', 'app_version', 'commit_version',
              'launcher_version', 'platform', 'timestamp'}
    assert set(first) == fields
    assert set(last) == fields | {'session_duration_seconds'}
    assert float(last['session_duration_seconds']) >= 0
    assert first['session_id'] == last['session_id'] != first['user_id']
    assert first['user_id'] == last['user_id']
    for event in (first, last):
        assert 'sentinel' not in str(event)
        assert event['platform'] == 'Windows'
        assert datetime.fromisoformat(event['timestamp']).utcoffset() == timedelta(0)
        assert UUID(event['user_id']).version == UUID(event['session_id']).version == 4
    telemetry_manager.platform.node.assert_not_called()
    assert yaml.safe_load(config_path.read_text(encoding='utf-8'))['local_only'] == 'sentinel-config'


@pytest.mark.parametrize('bad_id', [None, 'sentinel-host', '12345678-9abc-5def-8899-123456789abc', 1])
def test_installation_survives_hostname_change(config_path: Path, send: Mock, bad_id: object) -> None:
    config_path.write_text(yaml.safe_dump({'enabled': True, 'install_id': bad_id}), encoding='utf-8')
    first = _manager()
    assert first.initialize()
    telemetry_manager.platform.node.return_value = 'changed-host'
    assert _manager().initialize()
    a, b = (call.kwargs['params'] for call in send.call_args_list)
    assert a['session_id'] != b['session_id']
    stored = yaml.safe_load(config_path.read_text(encoding='utf-8'))['install_id']
    assert a['user_id'] == b['user_id'] == stored != bad_id
    assert UUID(stored).version == 4


def test_repeat_calls_do_not_duplicate_events(config_path: Path, send: Mock) -> None:
    stored = str(uuid4())
    config_path.write_text(f'enabled: true\ninstall_id: {stored}\n', encoding='utf-8')
    manager = _manager()
    assert manager.initialize() and manager.initialize()
    manager.shutdown()
    manager.shutdown()
    assert [call.kwargs['params']['event_name'] for call in send.call_args_list] == ['app_launched', 'app_shutdown']
    assert all(call.kwargs['params']['user_id'] == stored for call in send.call_args_list)


def test_disabling_takes_effect_before_shutdown_and_survives_restart(config_path: Path, send: Mock) -> None:
    settings = _manager()
    assert settings.set_enabled(True)
    send.assert_not_called()
    manager = _manager()
    assert manager.initialize()
    assert manager.set_enabled(False)
    assert not manager.is_enabled()
    manager.shutdown()
    assert not _manager().initialize()
    assert yaml.safe_load(config_path.read_text(encoding='utf-8'))['enabled'] is False
    send.assert_called_once()


@pytest.mark.parametrize('keep_mtime', [False, True])
def test_shutdown_honors_external_opt_out(config_path: Path, send: Mock, keep_mtime: bool) -> None:
    config_path.write_text(f'enabled: true\ninstall_id: {uuid4()}\n', encoding='utf-8')
    old_mtime = config_path.stat().st_mtime_ns
    manager = _manager()
    assert manager.initialize()
    config_path.write_text('enabled: false\n', encoding='utf-8')
    if keep_mtime:
        os.utime(config_path, ns=(old_mtime, old_mtime))
    manager.shutdown()
    send.assert_called_once()


@pytest.mark.parametrize('response', [RuntimeError('test-sentinel'), SimpleNamespace(status_code=500, text='test-sentinel')])
def test_logs_do_not_echo_request_or_response(config_path: Path, send: Mock, response: object) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    if isinstance(response, RuntimeError):
        send.side_effect = response
    else:
        send.return_value = response
    with patch.object(aliyun_web_tracking.log, 'debug') as debug:
        _manager().initialize()
    send.assert_called_once()
    assert 'test-sentinel' not in str(debug.call_args_list)


def test_read_only_config_does_not_send_unpersisted_id(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    with patch('one_dragon.base.config.yaml_operator.YamlOperator.save', side_effect=PermissionError):
        manager = _manager()
        assert not manager.initialize()
        manager.shutdown()
    send.assert_not_called()


def test_opt_out_stops_current_session_even_if_save_fails(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    assert manager.initialize()
    with patch('one_dragon.base.config.yaml_operator.YamlOperator.save', side_effect=PermissionError):
        assert not manager.set_enabled(False)
    assert not manager.initialize()
    manager.shutdown()
    assert not manager.is_enabled()
    send.assert_called_once()


@pytest.mark.parametrize('method', ['external', 'switch', 'read-only'])
def test_opt_out_during_version_lookup(config_path: Path, send: Mock, method: str) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    changes: list[bool] = []

    def opt_out() -> str:
        if method == 'external':
            config_path.write_text('enabled: false\n', encoding='utf-8')
            changes.append(True)
        elif method == 'read-only':
            with patch('one_dragon.base.config.yaml_operator.YamlOperator.save', side_effect=PermissionError):
                changes.append(manager.set_enabled(False))
        else:
            changes.append(manager.set_enabled(False))
        return '2.0'

    with (
        patch.object(manager, '_get_launcher_version', side_effect=opt_out),
        patch.object(telemetry_manager, 'AliyunWebTrackingClient') as client,
    ):
        assert not manager.initialize()
        assert changes == [method != 'read-only']
        client.assert_not_called()
    manager.shutdown()
    send.assert_not_called()


@pytest.mark.parametrize(('raw', 'enabled'), [('1', True), ('0', False), ('1.0', True)])
def test_switch_persists_a_boolean_even_for_equal_numbers(
    config_path: Path, send: Mock, raw: str, enabled: bool,
) -> None:
    config_path.write_text(f'enabled: {raw}\nother: keep\n', encoding='utf-8')
    manager = _manager()
    assert not manager.is_opted_in()
    assert manager.set_enabled(enabled)
    saved = yaml.safe_load(config_path.read_text(encoding='utf-8'))
    assert saved['enabled'] is enabled
    assert saved['other'] == 'keep'
    assert _manager().is_opted_in() is enabled
    send.assert_not_called()


def test_first_install_cannot_overwrite_opt_out(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    snapshot, resume = Event(), Event()
    config_class = telemetry_manager.TelemetryConfig
    create_id = config_class.get_or_create_install_id

    def pause(config):
        snapshot.set()
        assert resume.wait(5)
        return create_id(config)

    with patch.object(config_class, 'get_or_create_install_id', pause), ThreadPoolExecutor(max_workers=2) as pool:
        started = pool.submit(manager.initialize)
        try:
            assert snapshot.wait(5)
            revoked = pool.submit(manager.set_enabled, False)
            # 无同步保护时，撤回可先写完。持锁时允许撤回在安装标识写入后完成。
            wait([revoked], timeout=0.2)
        finally:
            resume.set()
        assert revoked.result(timeout=5)
        started.result(timeout=5)
    assert yaml.safe_load(config_path.read_text(encoding='utf-8'))['enabled'] is False
    assert not _manager().initialize()
    assert not manager.is_enabled()


@pytest.mark.parametrize('pause_at', ['version', 'client'])
def test_revoking_consent_invalidates_pending_start(
    config_path: Path, send: Mock, pause_at: str,
) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    reached, resume = Event(), Event()
    target, name = ((manager, '_get_launcher_version') if pause_at == 'version'
                    else (telemetry_manager, 'AliyunWebTrackingClient'))
    original = getattr(target, name)

    def pause(*args):
        reached.set()
        assert resume.wait(5)
        return original(*args)

    with patch.object(target, name, side_effect=pause), ThreadPoolExecutor(max_workers=2) as pool:
        started = pool.submit(manager.initialize)
        try:
            assert reached.wait(5)
            assert pool.submit(manager.set_enabled, False).result(timeout=5)
            assert not _manager().is_opted_in()
            if pause_at == 'version':
                # 重新开启仅对下一次初始化生效。
                assert manager.set_enabled(True)
        finally:
            resume.set()
        assert not started.result(timeout=5)
    assert not manager.is_enabled()
    manager.shutdown()
    assert _manager().is_opted_in() is (pause_at == 'version')
    send.assert_not_called()


def test_concurrent_initialization_only_sends_one_launch(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    versions = Barrier(2, timeout=5)

    def version() -> str:
        versions.wait()
        return '2.0'

    with patch.object(manager, '_get_launcher_version', side_effect=version), ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(manager.initialize) for _ in range(2)]
        assert all(attempt.result(timeout=5) for attempt in attempts)
    manager.shutdown()
    first, last = (call.kwargs['params'] for call in send.call_args_list)
    assert first['event_name'] == 'app_launched' and last['event_name'] == 'app_shutdown'
    assert first['session_id'] == last['session_id']


def test_shutdown_invalidates_pending_start(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    with patch.object(manager, '_get_launcher_version', side_effect=manager.shutdown):
        assert not manager.initialize()
    assert not manager.is_enabled()
    assert manager.is_opted_in()
    send.assert_not_called()


def test_network_does_not_block_opt_out(config_path: Path, send: Mock) -> None:
    config_path.write_text('enabled: true\n', encoding='utf-8')
    manager = _manager()
    reached, resume = Event(), Event()

    def delayed_request(*args, **kwargs):
        reached.set()
        assert resume.wait(5)
        return SimpleNamespace(status_code=200)

    send.side_effect = delayed_request
    with ThreadPoolExecutor(max_workers=2) as pool:
        started = pool.submit(manager.initialize)
        try:
            assert reached.wait(5)
            assert pool.submit(manager.set_enabled, False).result(timeout=5)
            assert not manager.is_enabled()
        finally:
            resume.set()
        started.result(timeout=5)
    manager.shutdown()
    send.assert_called_once()
    assert not _manager().is_opted_in()


def test_settings_switch_round_trip(
    test_context: TestContext, config_path: Path, send: Mock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import InfoBar

    from zzz_od.gui.view.setting.zzz_setting_env_interface import ZSettingEnvInterface

    _app = QApplication.instance() or QApplication([])
    manager = _manager()
    monkeypatch.setattr(test_context, 'telemetry', manager)
    page = ZSettingEnvInterface(test_context)
    page.on_interface_shown()
    toggle = page.telemetry_opt.btn
    assert not toggle.isChecked() and not config_path.exists()
    toggle.setChecked(True)
    assert manager.is_opted_in()
    send.assert_not_called()
    page.on_interface_shown()
    assert toggle.isChecked()
    assert manager.initialize()
    toggle.setChecked(False)
    assert not manager.is_opted_in()
    manager.shutdown()
    send.assert_called_once()
    with (
        patch('one_dragon.base.config.yaml_operator.YamlOperator.save', side_effect=PermissionError),
        patch.object(InfoBar, 'error') as error,
    ):
        toggle.setChecked(True)
        error.assert_called_once()
        assert not toggle.isChecked()
    page.deleteLater()
