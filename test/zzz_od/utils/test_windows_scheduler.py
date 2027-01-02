from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pywintypes import com_error

from zzz_od.schedule.model import Plan
from zzz_od.utils.windows_scheduler import LaunchCommand, WindowsScheduler


def _definition() -> SimpleNamespace:
    trigger = SimpleNamespace(Type=3, Enabled=True)
    action = SimpleNamespace(Type=0)
    return SimpleNamespace(
        Triggers=SimpleNamespace(Count=1, Create=Mock(return_value=trigger), Item=Mock(return_value=trigger)),
        Actions=SimpleNamespace(Count=1, Create=Mock(return_value=action), Item=Mock(return_value=action)),
        Principal=SimpleNamespace(), RegistrationInfo=SimpleNamespace(), Settings=SimpleNamespace(),
    )


def _missing() -> com_error:
    return com_error(-2147352567, 'Dispatch', (0, None, None, None, 0, -2147024894), None)


@pytest.mark.parametrize('frozen', [False, True])
def test_register_interactive_weekly_task(tmp_path: Path, frozen: bool) -> None:
    command = LaunchCommand(tmp_path / '启动 程序.exe', tmp_path, frozen)
    service = Mock()
    folder = service.GetFolder.return_value
    scheduler = WindowsScheduler(service, 'test', tmp_path, command)
    plan = Plan(at='03:21', weekdays=(0, 2, 6), name='名称不会作为命令行参数')
    definition = _definition()
    service.NewTask.return_value = definition
    task = SimpleNamespace(Definition=definition, Enabled=True)
    folder.GetTask.side_effect = [_missing(), task, task, task, task, _missing()]

    scheduler.apply(plan.id, plan)
    name = scheduler.name(plan.id)
    folder.RegisterTaskDefinition.assert_called_once_with(name, definition, 2, 'test', None, 3)
    assert definition.Principal.RunLevel == 1 and definition.Principal.LogonType == 3
    trigger = definition.Triggers.Item(1)
    assert trigger.DaysOfWeek == 0b1011 and trigger.StartBoundary.endswith('T03:21:00')
    assert not getattr(definition.Settings, 'WakeToRun', False)
    assert definition.Settings.StartWhenAvailable is False
    assert definition.Settings.MultipleInstances == 0
    action = definition.Actions.Item(1)
    prefix = '' if frozen else '-m zzz_od.gui.app '
    assert action.Arguments == f'{prefix}--schedule-id {plan.id}'
    assert action.Path == str(command.executable)
    assert action.WorkingDirectory == str(tmp_path)

    scheduler.apply(plan.id, replace(plan, weekdays=(5,), at='18:00'))
    folder.RegisterTaskDefinition.assert_called_with(name, definition, 4, 'test', None, 3)
    assert trigger.DaysOfWeek == 64 and trigger.StartBoundary.endswith('T18:00:00')
    scheduler.apply(plan.id, None)
    folder.DeleteTask.assert_called_once_with(name, 0)


def test_refuse_unowned_or_inaccessible_task(tmp_path: Path) -> None:
    service = Mock()
    folder = service.GetFolder.return_value
    command = LaunchCommand(tmp_path / 'od.exe', tmp_path, True)
    scheduler = WindowsScheduler(service, 'test', tmp_path, command)
    plan = Plan()
    folder.GetTask.return_value.Definition.RegistrationInfo.Source = 'other'
    with pytest.raises(ValueError, match='其他任务'):
        scheduler.apply(plan.id, None)
    folder.GetTask.side_effect = com_error(-2147024891, '拒绝访问', None, None)
    with pytest.raises(com_error):
        scheduler.apply(plan.id, plan)
    folder.DeleteTask.assert_not_called()
    folder.RegisterTaskDefinition.assert_not_called()


def test_verify_registered_trigger(tmp_path: Path) -> None:
    service = Mock()
    scheduler = WindowsScheduler(service, 'test', tmp_path, LaunchCommand(tmp_path / 'od.exe', tmp_path, True))
    plan = Plan()
    definition = _definition()
    definition.Triggers.Item(1).Enabled = False
    service.NewTask.return_value = definition
    service.GetFolder.return_value.GetTask.side_effect = [
        _missing(), SimpleNamespace(Enabled=True, Definition=definition),
    ]
    with pytest.raises(RuntimeError, match='回读'):
        scheduler.apply(plan.id, plan)
    service.GetFolder.return_value.DeleteTask.assert_called_once_with(scheduler.name(plan.id), 0)


def test_repair_only_matching_existing_low_privilege_task(tmp_path: Path) -> None:
    service = Mock()
    service.NewTask.side_effect = lambda _: _definition()
    folder = service.GetFolder.return_value
    scheduler = WindowsScheduler(service, 'test', tmp_path, LaunchCommand(tmp_path / 'pythonw.exe', tmp_path, False))
    plan = Plan()
    old = scheduler.build_definition(plan)
    old.Principal.RunLevel = 0
    current = SimpleNamespace(Enabled=True, Definition=old)
    folder.GetTask.return_value = current
    assert scheduler.needs_elevation(plan)
    assert not scheduler._matches(current, plan)
    folder.RegisterTaskDefinition.assert_not_called()
    with pytest.raises(ValueError, match='已变化'):
        scheduler.apply(plan.id, replace(plan, at='12:00'), repair_only=True)
    folder.RegisterTaskDefinition.assert_not_called()

    def register(name: str, new: SimpleNamespace, flags: int, user: str, password: None, logon: int) -> None:
        assert flags == 4 and logon == 3 and new.Principal.RunLevel == 1
        current.Definition = new

    folder.RegisterTaskDefinition.side_effect = register
    scheduler.apply(plan.id, plan, repair_only=True)
    assert not scheduler.needs_elevation(plan)
    assert scheduler._matches(current, plan)
    folder.DeleteTask.assert_not_called()
    folder.GetTask.side_effect = _missing()
    with pytest.raises(ValueError):
        scheduler.apply(plan.id, plan, repair_only=True)
    folder.RegisterTaskDefinition.assert_called_once()
