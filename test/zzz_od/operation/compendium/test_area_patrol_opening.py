"""区域巡防从实际加载的战斗方案读取开场前进时长，不发送真实输入。"""
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import enter_running_state, reset_running_state

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEnum,
)
from one_dragon.utils import os_utils
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.operation.compendium.area_patrol import AreaPatrol


@pytest.fixture
def patrol(
    test_context: TestContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[AreaPatrol, Mock]]:
    original = os_utils.get_path_under_work_dir

    def redirect(*parts: str) -> str:
        return str(tmp_path) if parts == ('config', 'auto_battle') else original(*parts)

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', redirect)
    battle = AutoBattleContext(test_context)
    monkeypatch.setattr(test_context, 'auto_battle_context', battle)
    monkeypatch.setattr(test_context, 'battle_assistant_config', SimpleNamespace(use_merged_file=False))
    for component in (battle.agent_context, battle.dodge_context, battle.target_context):
        monkeypatch.setattr(component, 'init_auto_op', Mock())
    commands = Mock()
    monkeypatch.setattr(test_context.controller, 'move_w', commands.forward, raising=False)
    monkeypatch.setattr(battle, 'start_auto_battle', commands.start)
    plan = ChargePlanItem(category_name='区域巡防', auto_battle_config='直伤')
    op = AreaPatrol(test_context, plan)
    enter_running_state(test_context)
    try:
        yield op, commands
    finally:
        reset_running_state(test_context, op)


def _write(tmp_path: Path, name: str, duration: str) -> None:
    config = 'scenes: []\n'
    if duration:
        config += f'area_patrol_move_seconds: {duration}\n'
    (tmp_path / f'{name}.yml').write_text(config, encoding='utf-8')


def _run(op: AreaPatrol) -> None:
    assert op.init_auto_battle().is_success
    assert op.move_to_battle().is_success


def test_zero_starts_immediately_on_each_run(patrol: tuple[AreaPatrol, Mock], tmp_path: Path) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', '0')
    _run(op)
    _run(op)
    assert commands.mock_calls == [call.start(), call.start()]


@pytest.mark.parametrize('state', [ApplicationRunContextStateEnum.PAUSE, ApplicationRunContextStateEnum.STOP])
def test_pause_or_stop_during_forward_does_not_start_battle(
    patrol: tuple[AreaPatrol, Mock], tmp_path: Path, state: ApplicationRunContextStateEnum,
) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', '1')
    assert op.init_auto_battle().is_success
    commands.forward.side_effect = lambda **_: setattr(op.ctx.run_context, '_run_state', state)
    op.move_to_battle()
    commands.start.assert_not_called()
    if state == ApplicationRunContextStateEnum.PAUSE:
        enter_running_state(op.ctx)
        assert op.move_to_battle().is_success
        commands.start.assert_called_once()
        commands.forward.assert_called_once()


def test_missing_operator_sends_no_input(patrol: tuple[AreaPatrol, Mock]) -> None:
    op, commands = patrol
    assert op.move_to_battle().is_fail
    assert not commands.mock_calls


def test_stopped_before_move_sends_no_input(patrol: tuple[AreaPatrol, Mock], tmp_path: Path) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', '1')
    assert op.init_auto_battle().is_success
    reset_running_state(op.ctx, op)
    op.move_to_battle()
    assert not commands.mock_calls


@pytest.mark.parametrize('duration', ['0.25', '1.5', '4'])
def test_release_before_start(patrol: tuple[AreaPatrol, Mock], tmp_path: Path, duration: str) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', duration)
    _run(op)
    assert commands.mock_calls == [
        call.forward(press=True, press_time=float(duration), release=True),
        call.start(),
    ]


@pytest.mark.parametrize('duration', ['', '-0.1', '45', '.nan', '.inf', 'null', 'false', 'true', '[]', '一秒'])
def test_default_and_invalid_values_keep_original_move(
    patrol: tuple[AreaPatrol, Mock], tmp_path: Path, duration: str,
) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', duration)
    _run(op)
    assert commands.mock_calls == [call.forward(press=True, press_time=1, release=True), call.start()]


def test_team_overrides_plan_without_leaking_into_next_run(
    patrol: tuple[AreaPatrol, Mock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤', '0')
    _write(tmp_path, '近战', '1.75')
    team = SimpleNamespace(auto_battle='近战', agent_id_list=[])
    monkeypatch.setattr(op.ctx, 'team_config', SimpleNamespace(team_list=[team]))
    op.plan.predefined_team_idx = 0
    _run(op)
    op.plan.predefined_team_idx = -1
    _run(op)
    assert commands.mock_calls == [
        call.forward(press=True, press_time=1.75, release=True), call.start(), call.start(),
    ]


def test_merged_config_and_cache_use_the_same_duration(
    patrol: tuple[AreaPatrol, Mock], tmp_path: Path,
) -> None:
    op, commands = patrol
    _write(tmp_path, '直伤.sample', '0.55')
    template = AutoBattleOperator(op.ctx.auto_battle_context, 'auto_battle', '直伤', read_from_merged=False)
    template.load()
    template.save_as_one_file()
    _write(tmp_path, '直伤', '0')
    op.ctx.battle_assistant_config.use_merged_file = True
    _run(op)
    _run(op)
    op.ctx.battle_assistant_config.use_merged_file = False
    _run(op)
    assert commands.mock_calls == [
        call.forward(press=True, press_time=0.55, release=True), call.start(),
        call.forward(press=True, press_time=0.55, release=True), call.start(),
        call.start(),
    ]
