from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.base.operation.application_run_record import AppRunRecord
from zzz_od.application.notify import notify_app
from zzz_od.application.notify.notify_app import NotifyApp


@pytest.mark.parametrize(
    ('elapsed', 'included'),
    [
        (timedelta(hours=3), True),
        (timedelta(hours=3, seconds=1), False),
        (timedelta(seconds=-1), False),
        (timedelta(days=365), False),
    ],
)
def test_notify_uses_exact_run_time(
    monkeypatch: pytest.MonkeyPatch, elapsed: timedelta, included: bool
) -> None:
    now = datetime(2026, 7, 8, 12, 0, 30)
    clock = Mock(wraps=datetime)
    clock.now.return_value = now
    monkeypatch.setattr(notify_app, 'datetime', clock)

    app = NotifyApp.__new__(NotifyApp)
    app.ctx = Mock()
    app.ctx.app_group_manager.get_one_dragon_group_config.return_value.app_list = [
        SimpleNamespace(app_id='scratch_card', app_name='刮刮卡')
    ]
    run_time = now - elapsed
    app.ctx.run_context.get_run_record.return_value = SimpleNamespace(
        run_time=run_time.strftime('%m-%d %H:%M'),
        run_time_float=run_time.timestamp(),
        run_status_under_now=AppRunRecord.STATUS_FAIL,
    )
    app.exist_failure = False

    message = app.format_message()

    assert ('刮刮卡' in message) is included
    assert app.exist_failure is included


@pytest.mark.parametrize(
    ('now', 'run_time', 'included'),
    [
        (datetime(2028, 3, 1, 0, 30), '02-29 23:30', True),
        (datetime(2027, 3, 1, 0, 30), '02-29 23:30', False),
        (datetime(2027, 1, 1, 0, 30), '12-31 23:30', True),
        (datetime(2027, 1, 1, 0, 30), '-', False),
    ],
)
def test_notify_legacy_time(
    monkeypatch: pytest.MonkeyPatch, now: datetime, run_time: str, included: bool
) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = now
    monkeypatch.setattr(notify_app, 'datetime', clock)
    app = NotifyApp.__new__(NotifyApp)

    assert app.is_within_time(run_time) is included
