from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from zzz_od.schedule.config import ScheduleConfig
from zzz_od.schedule.model import Plan, Schedule
from zzz_od.schedule.service import ScheduleService


def test_only_enabled_timed_plans_are_registered(tmp_path: Path) -> None:
    config = ScheduleConfig(tmp_path / 'schedule.yml')
    backend = Mock()
    service = ScheduleService(Mock(), config, Mock(), Mock(), lambda: backend)
    root = Plan()
    other = Plan(name='第二项', terminate=('Test.exe',), weekdays=(2, 6))
    child = replace(other, parent_id=root.id)
    service.save(root)
    service.save(other)
    service.save(child)
    service.set_policies(True, False)
    assert config.read() == Schedule((root, child), True, False)

    with pytest.raises(ValueError, match='依赖'):
        service.delete(root.id)
    with pytest.raises(ValueError, match='循环'):
        service.save(replace(root, parent_id=other.id))
    assert service.plans == (root, child)

    service.save(replace(root, enabled=False))
    service.delete(other.id)
    service.delete(root.id)
    assert config.read().plans == ()
    assert backend.apply.call_args_list == [
        call(root.id, root), call(other.id, other), call(other.id, None), call(root.id, None),
    ]


def test_failed_sync_cannot_publish_new_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = ScheduleConfig(tmp_path / 'schedule.yml')
    backend = Mock()
    service = ScheduleService(Mock(), config, Mock(), Mock(), lambda: backend)
    plan = Plan()
    backend.apply.side_effect = OSError('任务计划服务不可用')
    with pytest.raises(RuntimeError, match='同步 Windows'):
        service.save(plan)
    assert not service.plans and not config.read().plans
    backend.apply.side_effect = None
    service.save(plan)
    updated = replace(plan, at='04:30')
    monkeypatch.setattr(config, 'write', Mock(side_effect=OSError('无法写入')))
    with pytest.raises(RuntimeError, match='未能写入'):
        service.save(updated)
    assert backend.apply.call_args_list[-2:] == [call(plan.id, updated), call(plan.id, plan)]
    assert config.read().plans == service.plans == (plan,)


def test_protect_damaged_or_concurrently_edited_file(tmp_path: Path) -> None:
    path = tmp_path / 'schedule.yml'
    config = ScheduleConfig(path)
    original = ScheduleService(Mock(), config, Mock(), Mock(), Mock())
    config.write(Schedule((Plan(enabled=False),)))
    with pytest.raises(RuntimeError, match='外部修改'):
        original.save(Plan())
    path.write_text('plans: [broken', encoding='utf-8')
    broken = ScheduleService(Mock(), config, Mock(), Mock(), Mock())
    with pytest.raises(RuntimeError, match='无法读取'):
        broken.save(Plan())
    assert path.read_text(encoding='utf-8') == 'plans: [broken'


def test_startup_checks_queued_plan_after_initialization(tmp_path: Path) -> None:
    config = ScheduleConfig(tmp_path / 'schedule.yml')
    plan = Plan()
    inactive = Plan(enabled=False)
    chain = Plan(parent_id=plan.id)
    schedule = Schedule((plan, inactive, chain))
    config.write(schedule)
    engine = Mock()
    context = Mock(ready_for_application=True)
    service = ScheduleService(context, config, Mock(), engine)
    for requested in (*schedule.plans, Plan()):
        service.trigger(requested.id)
    engine.run.assert_not_called()
    service.ready()
    engine.run.assert_called_once_with(plan, '按时', schedule.plans, False, True)
    service.start(inactive.id)
    engine.run.assert_called_with(inactive, '手动', schedule.plans, False, True)
    service.shutdown()
    service.trigger(plan.id)
    assert engine.run.call_count == 2


def test_missing_launcher_support_does_not_write_plan(tmp_path: Path) -> None:
    service = ScheduleService(Mock(), ScheduleConfig(tmp_path / 'schedule.yml'), Mock(), Mock())
    with pytest.raises(RuntimeError, match='启动器'):
        service.save(Plan())
    assert service.plans == ()


def test_manual_repair_needs_confirmation_and_leaves_yaml_unchanged(tmp_path: Path) -> None:
    path = tmp_path / 'schedule.yml'
    config = ScheduleConfig(path)
    old, good = Plan(), Plan()
    config.write(Schedule((old, good, Plan(enabled=False), Plan(parent_id=old.id))))
    saved = path.read_bytes()
    backend = Mock()
    backend.needs_elevation.side_effect = lambda plan: plan == old
    service = ScheduleService(Mock(), config, Mock(), Mock(), lambda: backend)
    service.ready()
    backend.needs_elevation.assert_not_called()
    consent = Mock(return_value=False)
    assert service.repair_permissions(consent) == 0
    consent.assert_called_once_with((old,))
    assert backend.needs_elevation.call_args_list == [call(old), call(good)]
    backend.apply.assert_not_called()
    consent.return_value = True
    assert service.repair_permissions(consent) == 1
    backend.apply.assert_called_once_with(old.id, old, repair_only=True)
    assert path.read_bytes() == saved
