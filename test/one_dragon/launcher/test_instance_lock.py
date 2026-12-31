"""同目录启动保护。入口只执行到替身，不创建主窗口或游戏控制器。"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

import one_dragon
from one_dragon.utils import app_utils, os_utils
from zzz_od.application import zzz_application_launcher as cli
from zzz_od.gui import app as gui


@pytest.fixture
def install(tmp_path, monkeypatch):
    folder = tmp_path / '一条龙 测试'
    folder.mkdir()
    monkeypatch.setattr(os_utils, '_work_dir', folder)
    monkeypatch.delenv('ONE_DRAGON_RESTART', raising=False)
    return folder


@pytest.fixture
def launch(install, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    entered = []
    dialog = Mock()
    ctx = Mock()
    ctx.custom_config.theme = 'LIGHT'
    monkeypatch.setattr(sys, 'argv', ['test'])
    monkeypatch.setattr(gui, 'QApplication', Mock())
    monkeypatch.setattr(gui, 'ZContext', lambda: entered.append('gui') or ctx)
    monkeypatch.setattr(gui, 'AppWindow', Mock())
    monkeypatch.setattr(gui, 'CtxInitRunner', Mock())
    monkeypatch.setattr(gui, 'setTheme', Mock())
    monkeypatch.setattr(QMessageBox, 'warning', dialog)
    monkeypatch.setattr(cli.ZApplicationLauncher, 'init_context', lambda self: entered.append('cli'))
    monkeypatch.setattr(cli.ZApplicationLauncher, 'process_arguments', Mock())
    monkeypatch.setattr(cli.ZApplicationLauncher, 'run_application', Mock())

    def start(kind, during=lambda: 0):
        if kind == 'gui':
            gui.QApplication.return_value.exec.side_effect = during
        else:
            cli.ZApplicationLauncher.run_application.side_effect = lambda _: during()
        try:
            if kind == 'gui':
                gui.main()
            else:
                cli.main([])
        except SystemExit as exc:
            return exc.code
        return 0

    return start, entered, dialog


@pytest.mark.parametrize('first', ['gui', 'cli'])
@pytest.mark.parametrize('second', ['gui', 'cli'])
def test_gui_and_cli_share_one_installation(launch, first, second):
    start, entered, dialog = launch

    def while_running():
        assert start(second) == 1
        assert entered == [first]
        assert dialog.call_count == int(second == 'gui')
        return 0

    assert start(first, while_running) == 0
    assert start(second) == 0
    assert entered == [first, second]


def test_lock_path_error_is_not_a_duplicate(launch, install):
    start, entered, dialog = launch
    (install / '.temp').write_text('占位', encoding='utf-8')
    assert start('gui') == 1
    assert not entered
    assert '权限' in dialog.call_args.args[2]
    assert (install / '.temp').read_text(encoding='utf-8') == '占位'


def test_startup_error_releases_lock(launch):
    start, entered, _ = launch

    def fail():
        raise OSError('任务异常')

    with pytest.raises(OSError, match='任务异常'):
        start('cli', fail)
    assert start('gui') == 0
    assert entered == ['cli', 'gui']


@pytest.mark.parametrize('released', [True, False])
def test_restart_waits_only_for_a_bounded_time(install, monkeypatch, released):
    from one_dragon.launcher import instance_lock

    monkeypatch.setenv('ONE_DRAGON_RESTART', '1')
    clock = Mock()
    clock.monotonic.side_effect = [0, 0, instance_lock._RESTART_WAIT_SECONDS]
    monkeypatch.setattr(instance_lock, 'time', clock)
    attempt = Mock(side_effect=[False, released])
    monkeypatch.setattr(instance_lock, '_try_lock', attempt)

    if released:
        with instance_lock.single_instance():
            pass
    else:
        with pytest.raises(instance_lock.RestartTimeoutError, match='尚未结束'), instance_lock.single_instance():
            pytest.fail('超时后不能启动第二个实例')
    assert attempt.call_count == 2
    clock.sleep.assert_called_once()


def test_help_can_run_while_the_directory_is_busy(install, monkeypatch):
    from one_dragon.launcher.instance_lock import single_instance

    monkeypatch.setattr(sys, 'argv', ['test'])
    with single_instance(), pytest.raises(SystemExit) as exc:
        cli.main(['--help'])
    assert exc.value.code == 0


def test_second_process_and_abrupt_exit(install, tmp_path):
    from one_dragon.launcher.instance_lock import single_instance

    script = """
import os, sys
from one_dragon.launcher.instance_lock import InstanceLockError, single_instance
from one_dragon.utils import os_utils
os_utils.set_work_dir(sys.argv[1])
try:
    with single_instance():
        os._exit(0)
except InstanceLockError:
    sys.exit(12)
"""

    def probe(path):
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(one_dragon.__file__).resolve().parents[1])
        return subprocess.run(
            [sys.executable, '-B', '-c', script, str(path)], cwd=tmp_path,
            timeout=15, env=env, check=False,
        ).returncode

    with single_instance():
        assert probe(install) == 12
        assert probe(tmp_path) == 0
    assert probe(install) == 0
    with single_instance():  # 子进程未正常解锁就退出，下一次仍可启动
        assert probe(install) == 12


@pytest.mark.parametrize('restart', [True, False])
def test_restart_only_marks_child(install, monkeypatch, restart):
    process = Mock()
    monkeypatch.setattr(app_utils.subprocess, 'Popen', process)
    monkeypatch.setattr(app_utils.subprocess, 'CREATE_NEW_CONSOLE', 0, raising=False)

    if restart:
        with pytest.raises(SystemExit) as exc:
            app_utils.start_one_dragon(True)
        assert exc.value.code == 0
    else:
        app_utils.start_one_dragon(False)

    child = process.call_args.kwargs['env']
    assert child.get('ONE_DRAGON_RESTART') == ('1' if restart else None)
    assert child['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    assert 'ONE_DRAGON_RESTART' not in os.environ


@pytest.mark.parametrize('source', ['setting', 'language', 'resource'])
@pytest.mark.parametrize('action', ['restart', 'cancel', 'error'])
def test_gui_restart_returns_to_event_loop(install, monkeypatch, source, action):
    """Qt 槽须正常返回，让 app.exec() 后的清理停止任务并释放目录锁。"""
    from PySide6.QtWidgets import QApplication

    from one_dragon_qt.view import resource_management_interface as resources
    from one_dragon_qt.view.setting import setting_custom_interface as settings
    from one_dragon_qt.widgets import language_menu

    page = Mock()
    page.ctx.custom_config.ui_language = 'zh'
    page.code_card.last_sync_status = resources.GitSyncStatus.SUCCESS
    modules = {'setting': settings, 'language': language_menu, 'resource': resources}
    dialog = Mock()
    dialog.return_value.exec.return_value = action != 'cancel'
    monkeypatch.setattr(modules[source], 'Dialog', dialog)
    process = Mock()
    exit_app = Mock()
    monkeypatch.setattr(app_utils.subprocess, 'Popen', process)
    monkeypatch.setattr(app_utils.subprocess, 'CREATE_NEW_CONSOLE', 0, raising=False)
    monkeypatch.setattr(QApplication, 'exit', exit_app)

    def invoke():
        if source == 'setting':
            settings.SettingCustomInterface._on_ui_language_changed(page, 0, 'zh')
        elif source == 'language':
            language_menu.LanguageMenu._on_language_selected(page, 'zh')
        else:
            resources.ResourceManagementInterface._show_dialog_after_code_updated(page, True)

    if action == 'error':
        process.side_effect = OSError('启动失败')
        with pytest.raises(OSError, match='启动失败'):
            invoke()
    else:
        invoke()
    if action == 'cancel':
        process.assert_not_called()
    else:
        process.assert_called_once()
        assert process.call_args.kwargs['env']['ONE_DRAGON_RESTART'] == '1'
    if action == 'restart':
        exit_app.assert_called_once_with(0)
    else:
        exit_app.assert_not_called()


def test_restart_allows_slow_shutdown(install, monkeypatch):
    """关窗时推送服务仍可能在等最长 15 秒的 Webhook 请求。"""
    from one_dragon.launcher import instance_lock

    monkeypatch.setenv('ONE_DRAGON_RESTART', '1')
    clock = Mock()
    clock.monotonic.side_effect = [0, 5, 15]
    monkeypatch.setattr(instance_lock, 'time', clock)
    monkeypatch.setattr(instance_lock, '_try_lock', Mock(side_effect=[False, False, True]))
    with instance_lock.single_instance():
        assert clock.sleep.call_count == 2


@pytest.mark.parametrize('retry', [True, False])
def test_gui_restart_can_retry_after_timeout(launch, monkeypatch, retry):
    from PySide6.QtWidgets import QMessageBox

    from one_dragon.launcher import instance_lock

    start, entered, dialog = launch
    buttons = QMessageBox.StandardButton
    dialog.return_value = buttons.Retry if retry else buttons.Cancel
    monkeypatch.setenv('ONE_DRAGON_RESTART', '1')
    clock = Mock()
    clock.monotonic.side_effect = [0, instance_lock._RESTART_WAIT_SECONDS, 100]
    monkeypatch.setattr(instance_lock, 'time', clock)
    attempt = Mock(side_effect=[False, True])
    monkeypatch.setattr(instance_lock, '_try_lock', attempt)

    assert start('gui') == (0 if retry else 1)
    dialog.assert_called_once()
    assert dialog.call_args.args[3] == buttons.Retry | buttons.Cancel
    assert attempt.call_count == (2 if retry else 1)
    assert entered == (['gui'] if retry else [])
