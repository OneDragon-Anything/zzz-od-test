from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from one_dragon_qt.windows import recovery_window  # noqa: E402


@pytest.fixture(scope='module')
def app() -> Iterator[QApplication]:
    application = QApplication.instance() or QApplication([])
    yield application


def test_public_window_waits_for_repair_before_close(
    app: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[str] = []
    # 中断事务由启动内核处理，窗口不再调用 update_service
    ctx = SimpleNamespace(
        project_config=SimpleNamespace(github_homepage='https://example.com/downstream'),
    )

    class Interface(QWidget):
        def __init__(self, _ctx: object, _adapter: object, parent: QWidget) -> None:
            super().__init__(parent)
            self.active: bool = False

        def on_interface_shown(self) -> None:
            actions.append('shown')

        def on_interface_hidden(self) -> None:
            actions.append('hidden')

        def has_recovery_active_task(self) -> bool:
            return self.active

        def cancel_recovery_task(self) -> None:
            # 不论取消是否立即生效，都不能直接退出不可取消的提交阶段。
            actions.append('cancel')

    monkeypatch.setattr(recovery_window, 'RecoveryRepairInterface', Interface)
    restart = Mock()
    window = recovery_window.RecoveryWindow(ctx, 'v1.2.3', '下游应用', restart)
    assert window.windowTitle() == '下游应用 恢复模式 v1.2.3'
    assert window.titleBar.downloadQueueButton.isHidden()
    assert window.titleBar.hBoxLayout.itemAt(0).spacerItem().sizeHint().width() == 12
    assert actions == ['shown']
    window.recovery_interface.active = True
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    assert window._closing_after_cancel
    assert window._close_retry_timer.isActive()
    assert actions == ['shown', 'cancel']
    window._continue_close_after_cancel()
    assert window._close_retry_timer.isActive()
    assert 'hidden' not in actions
    window.recovery_interface.active = False
    close = Mock()
    monkeypatch.setattr(window, 'close', close)
    window._continue_close_after_cancel()
    close.assert_called_once_with()
    assert not window._closing_after_cancel
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    assert actions[-1] == 'hidden'
    window._close_retry_timer.stop()
    window.recovery_adapter.restart_requested.emit()
    app.processEvents()
    restart.assert_called_once_with()
    window.deleteLater()
    app.processEvents()


@pytest.mark.parametrize('stage', ['normal', 'window_failure', 'event_loop_failure', 'wrong_mode'])
def test_public_host_always_closes_context(
    monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    shutdown = Mock()
    ctx = SimpleNamespace(after_app_shutdown=shutdown)
    monkeypatch.setenv('ONE_DRAGON_RUNTIME_MODE', 'external' if stage == 'wrong_mode' else 'recovery')
    app = Mock()
    app.exec.side_effect = RuntimeError('event loop failed') if stage == 'event_loop_failure' else None
    app.exec.return_value = 7
    application = Mock(return_value=app)
    monkeypatch.setattr(recovery_window, 'QApplication', application)
    monkeypatch.setattr(recovery_window, 'setTheme', Mock())
    window = Mock()
    factory = Mock(return_value=window)
    if stage == 'window_failure':
        factory.side_effect = RuntimeError('window failed')
    monkeypatch.setattr(recovery_window, 'RecoveryWindow', factory)
    restart = Mock()

    if stage == 'normal':
        assert recovery_window.run_recovery_app(ctx, '下游应用', 'v1.2.3', restart) == 7
        factory.assert_called_once_with(ctx, 'v1.2.3', '下游应用', restart)
        window.show.assert_called_once_with()
        window.activateWindow.assert_called_once_with()
    else:
        with pytest.raises(RuntimeError):
            recovery_window.run_recovery_app(ctx, '下游应用', 'v1.2.3', restart)
    shutdown.assert_called_once_with()


def test_real_recovery_page_uses_only_public_environment_context(tmp_path: Path) -> None:
    import one_dragon

    project_root = Path(one_dragon.__file__).resolve().parents[2]
    code = '''import importlib.abc
import shutil
import sys
from pathlib import Path
project_root, work_dir = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(project_root / 'src'))
class NoProject(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'zzz_od' or fullname.startswith('zzz_od.'):
            raise AssertionError('public recovery imported project code')
sys.meta_path.insert(0, NoProject())
from PySide6.QtWidgets import QApplication
from one_dragon.utils import os_utils
os_utils.get_work_dir = lambda: str(work_dir)
config = work_dir / '.runtime/resources/config'
config.mkdir(parents=True)
for name in ('project', 'repository'):
    shutil.copyfile(project_root / 'config' / f'{name}.yml', config / f'{name}.yml')
sys._MEIPASS = str(work_dir / '.runtime')
from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon_qt.windows.recovery_window import RecoveryWindow
from one_dragon_qt.view.recovery_repair_interface import RecoveryRepairInterface
app = QApplication([])
ctx = OneDragonEnvContext(prefer_bundled_config=True)
try:
    window = RecoveryWindow(ctx, 'v1.2.3', 'Downstream', lambda: None)
    assert type(window.recovery_interface) is RecoveryRepairInterface
    assert not window.recovery_interface.has_recovery_active_task()
    window.show()
    app.processEvents()
    assert window.isVisible()
    assert window.close()
    app.processEvents()
    assert not window.isVisible()
    assert not any(name == 'zzz_od' or name.startswith('zzz_od.') for name in sys.modules)
finally:
    ctx.after_app_shutdown()
'''
    result = subprocess.run(
        [sys.executable, '-I', '-c', code, str(project_root), str(tmp_path)],
        cwd=tmp_path, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                          'PYTHONDONTWRITEBYTECODE': '1'},
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_force_confirmation_uses_fluent_message_box_on_window(
    app: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from qfluentwidgets import MessageBox

    from one_dragon_qt.view import recovery_repair_interface as iface_module

    parents: list[QWidget | None] = []

    class FakeMessageBox(MessageBox):
        def __init__(self, title: str, content: str, parent: QWidget | None = None) -> None:
            super().__init__(title, content, parent)
            parents.append(parent)

        def exec(self) -> int:
            return 1

    monkeypatch.setattr(iface_module, 'MessageBox', FakeMessageBox)
    parent_window = QWidget()
    interface = iface_module.RecoveryRepairInterface.__new__(
        iface_module.RecoveryRepairInterface
    )
    QWidget.__init__(interface, parent_window)
    responses: list[bool] = []
    interface._running = True
    interface._force_confirm_dialog = None
    interface.recovery_adapter = SimpleNamespace(
        is_active=lambda: True,
        respond_force_confirmation=responses.append,
    )

    interface._show_force_confirmation()

    assert parents == [parent_window]
    assert responses == [True]
    assert interface._force_confirm_dialog is None
    parent_window.deleteLater()
    app.processEvents()
