import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from one_dragon.base.config.one_dragon_config import OneDragonInstance
from one_dragon.base.operation import one_dragon_run_report
from one_dragon.base.operation.application.application_run_context import (
    RunFinishReason,
)
from one_dragon.base.operation.one_dragon_run_report import OneDragonRunReport


def test_replace_failure_keeps_previous_report_and_allows_next_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    path = tmp_path / '报告.json'
    report = OneDragonRunReport(path)
    initial = path.read_bytes()
    replace = MagicMock(side_effect=PermissionError('文件被占用'))
    sleep = MagicMock()
    with monkeypatch.context() as patch:
        patch.setattr(one_dragon_run_report, 'os', SimpleNamespace(replace=replace))
        patch.setattr(one_dragon_run_report, 'sleep', sleep)
        report.add_instance(OneDragonInstance(1, '账号', True, True), [('mail', '邮件')])

    assert replace.call_count == 5
    assert sleep.call_args_list == [call(0.05)] * 4
    assert path.read_bytes() == initial
    assert not Path(replace.call_args.args[0]).exists()
    assert '文件被占用' in caplog.text

    report.set_app_status('mail', 'running')
    assert report.finish(RunFinishReason.FAILED, '运行异常') == 1
    final = json.loads(path.read_text(encoding='utf-8'))
    app, = final['instances'][0]['apps']
    assert (final['status'], final['message'], app['status']) == ('failed', '运行异常', 'failed')
    assert app['ended_at'] == final['ended_at']


def test_finish_retries_until_reader_releases_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / '报告.json'
    report = OneDragonRunReport(path)
    replace = MagicMock(side_effect=PermissionError('文件被占用'))
    monkeypatch.setattr(one_dragon_run_report, 'os', SimpleNamespace(replace=replace))

    def release_report(delay: float) -> None:
        assert delay == 0.05
        assert json.loads(path.read_text(encoding='utf-8'))['status'] == 'running'
        replace.side_effect = os.replace

    monkeypatch.setattr(one_dragon_run_report, 'sleep', release_report)

    assert report.finish(RunFinishReason.COMPLETED) == 0
    assert replace.call_count == 2
    final = json.loads(path.read_text(encoding='utf-8'))
    assert final['status'] == 'completed'
    assert final['ended_at'] is not None
