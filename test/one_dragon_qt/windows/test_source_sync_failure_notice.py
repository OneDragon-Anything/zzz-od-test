"""集成启动器同步失败后，主窗口提示进入恢复模式。"""

from __future__ import annotations

import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402
from qfluentwidgets import InfoBar, PushButton  # noqa: E402

from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout  # noqa: E402
from one_dragon.utils import runtime_source  # noqa: E402
from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase  # noqa: E402


class _WindowStub(QWidget):
    _show_source_sync_failure = MainAppWindowBase._show_source_sync_failure
    _enter_recovery_mode = MainAppWindowBase._enter_recovery_mode

    def __init__(self) -> None:
        super().__init__()
        self.ctx = SimpleNamespace(
            git_service=SimpleNamespace(get_current_version=lambda: 'abc1234'),
        )
        self._start_recovery_on_close = False
        self.resize(1000, 700)


@pytest.fixture(scope='module')
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_no_notice_without_failure(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(runtime_layout.SOURCE_SYNC_FAILURE_ENV, raising=False)
    window = _WindowStub()

    window._show_source_sync_failure()

    assert window.findChildren(InfoBar) == []


def test_notice_has_recovery_button(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        runtime_layout.SOURCE_SYNC_FAILURE_ENV,
        json.dumps({'stage': '检查代码更新', 'reason': '暂时无法获取更新', 'target': 'main'}),
    )
    window = _WindowStub()
    window.show()

    window._show_source_sync_failure()

    bars = window.findChildren(InfoBar)
    assert len(bars) == 1
    assert '暂时无法获取更新' in bars[0].content
    assert 'abc1234' in bars[0].content
    assert bars[0].duration == -1
    buttons = [b for b in bars[0].findChildren(PushButton) if b.text() == '进入恢复模式']
    assert len(buttons) == 1

    closed: list[bool] = []
    window.close = lambda: closed.append(True)  # type: ignore[method-assign]
    buttons[0].click()
    assert window._start_recovery_on_close is True
    assert closed == [True]


def test_invalid_failure_value_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(runtime_layout.SOURCE_SYNC_FAILURE_ENV, 'not json')

    assert runtime_source.get_source_sync_failure() is None


def test_close_unblocks_pending_and_late_ocr_download_requests(
    app: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """窗口关闭（含点击进入恢复模式）必须立即解除挂起的 OCR 下载确认，防止退出卡死。"""
    from PySide6.QtGui import QCloseEvent

    from one_dragon.base.operation.context_download_request_event import (
        ContextDownloadRequestEvent,
    )
    from one_dragon.base.operation.context_event_bus import ContextEventItem
    from one_dragon_qt.services.resource_update_coordinator import (
        ResourceUpdateCoordinator,
    )

    coordinator = ResourceUpdateCoordinator.__new__(ResourceUpdateCoordinator)
    coordinator._closed = False
    coordinator._pending_ocr_request = ContextDownloadRequestEvent(title='OCR', note='')
    coordinator._ocr_waiting = False
    pending_request = coordinator._pending_ocr_request

    started_recovery: list[bool] = []
    monkeypatch.setattr(
        runtime_source,
        'start_recovery_mode',
        lambda: started_recovery.append(True),
    )

    class _CloseWindowStub(MainAppWindowBase):
        def __init__(self) -> None:
            QWidget.__init__(self)
            self._window_closed = False
            self._start_recovery_on_close = True
            self.resource_update_coordinator = coordinator
            self.context_download_request_signal = SimpleNamespace(
                emit=lambda _data: (_ for _ in ()).throw(AssertionError('窗口关闭后不应再投递信号')),
            )

    monkeypatch.setattr(
        'one_dragon_qt.windows.app_window_base.AppWindowBase.closeEvent',
        lambda _self, ev: ev.accept(),
    )

    win = _CloseWindowStub()
    event = QCloseEvent()
    win._accept_close(event)

    assert pending_request.wait(timeout=0.5) is True
    assert pending_request.confirmed is False
    assert coordinator._closed is True
    assert started_recovery == [True]

    late_request = ContextDownloadRequestEvent(title='OCR', note='')
    win._emit_download_request(ContextEventItem(ContextDownloadRequestEvent.EVENT_ID, late_request))
    assert late_request.wait(timeout=0.5) is True
    assert late_request.confirmed is False
