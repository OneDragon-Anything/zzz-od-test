import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from one_dragon.base.config.one_dragon_config import OneDragonInstance
from one_dragon.base.operation.application.application_group_config import (
    ApplicationGroupConfigItem,
)
from one_dragon.base.operation.application.group_application import GroupApplication
from one_dragon.base.operation.one_dragon_run_report import OneDragonRunReport


def test_interrupted_task_is_reported_before_context_stops(tmp_path: Path) -> None:
    report_path = tmp_path / '停止.json'
    ctx = MagicMock(current_instance_idx=1)
    ctx.one_dragon_config.current_active_instance = OneDragonInstance(1, '账号', True, True)
    ctx.run_context.run_report = OneDragonRunReport(report_path)
    ctx.run_context.is_context_stop = False
    ctx.run_context.get_run_record.return_value = None
    ctx.run_context.get_application.return_value = MagicMock(
        app_id='mail', execute=MagicMock(side_effect=KeyboardInterrupt),
    )
    ctx.app_group_manager.get_group_config.return_value = SimpleNamespace(
        app_list=[ApplicationGroupConfigItem('mail', enabled=True)],
    )
    group = GroupApplication(ctx, '测试组')
    group.get_group_config()

    with pytest.raises(KeyboardInterrupt):
        group.run_app()

    report = json.loads(report_path.read_text(encoding='utf-8'))
    instance, = report['instances']
    task, = instance['apps']
    assert task['status'] == 'stopped'
    assert task['ended_at'] is not None
