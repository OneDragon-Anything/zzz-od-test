"""枯萎之都 #2935。出战后意外回到大世界时，不再往终端前的空白区域连点。"""
from unittest.mock import Mock, patch

import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.hollow_zero.hollow_eval_speed.hollow_eval_speed_app import (
    HollowEvalSpeedApp,
)
from zzz_od.application.hollow_zero.withered_domain import withered_domain_app
from zzz_od.application.hollow_zero.withered_domain.withered_domain_app import (
    WitheredDomainApp,
)
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.hollow_zero.hollow_quick_runner import HollowQuickRunner
from zzz_od.hollow_zero.hollow_runner import HollowRunner
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService

_UNEXPECTED = '空洞运行中意外返回大世界'


@pytest.fixture
def world(test_context: TestContext, monkeypatch: pytest.MonkeyPatch):
    ctx = test_context
    image = ctx.load_screen('大世界', '零号空洞终端前')
    controller = FixtureController(ctx)
    controller.click = Mock(return_value=True)
    controller.screenshot = Mock(return_value=(123.0, image))
    monkeypatch.setattr(ctx, 'controller', controller)
    data = HallowZeroDataService()
    data.reload()
    monkeypatch.setattr(ctx.withered_domain, 'data_service', data)
    monkeypatch.setattr(ctx.withered_domain, 'init_before_run', Mock())
    monkeypatch.setattr(ctx.withered_domain, 'init_before_hollow_start', Mock())
    with fast_sleep():
        yield ctx, image


@pytest.mark.parametrize('runner_type', [HollowRunner, HollowQuickRunner])
def test_two_world_frames_stop_without_input_or_credit(world, runner_type) -> None:
    ctx, image = world
    runner = runner_type(ctx)
    runner.last_screenshot = image
    runner.run_record = Mock()
    first = runner.check_screen()
    assert first.result == OperationRoundResultEnum.RETRY
    ctx.controller.click.assert_not_called()
    second = runner.check_screen()
    assert second.is_fail and second.status == _UNEXPECTED
    ctx.controller.click.assert_not_called()
    runner.run_record.add_daily_times.assert_not_called()
    runner.handle_init()
    assert runner.check_screen().result == OperationRoundResultEnum.RETRY


def test_unknown_frame_still_uses_normal_fallback_and_breaks_streak(world) -> None:
    ctx, image = world
    runner = HollowRunner(ctx)
    runner.last_screenshot = image
    assert not runner.check_screen().is_fail
    runner.last_screenshot = np.zeros_like(image)
    assert runner.check_screen().status == '未能识别当前画面'
    ctx.controller.click.assert_called_once()
    runner.last_screenshot = image
    assert runner.check_screen().result == OperationRoundResultEnum.RETRY
    ctx.controller.click.assert_called_once()


def test_event_takes_precedence_after_a_loading_flash(world) -> None:
    ctx, image = world
    runner = HollowRunner(ctx)
    runner.last_screenshot = image
    runner.check_screen()
    complete = HollowZeroSpecialEvent.MISSION_COMPLETE.value.event_name
    with patch.object(hollow_event_utils, 'check_screen', return_value=complete):
        assert runner.check_screen().status == '通关-完成'
    assert runner.check_screen().result == OperationRoundResultEnum.RETRY
    ctx.controller.click.assert_not_called()


@pytest.mark.parametrize('area_name', ['功能导览', '预备编队'])
def test_partial_world_hud_does_not_trigger_reentry(world, area_name: str) -> None:
    ctx, image = world
    runner = HollowRunner(ctx)
    rect = ctx.screen_loader.get_area('大世界-普通', area_name).rect
    screen = image.copy()
    screen[rect.y1:rect.y2, rect.x1:rect.x2] = 0
    runner.last_screenshot = screen
    for _ in range(2):
        assert runner.check_screen().status == '未能识别当前画面'


@pytest.mark.parametrize('app_type', [WitheredDomainApp, HollowEvalSpeedApp])
@pytest.mark.parametrize('outcome', ['transport_failure', 'screen_changed', 'repeated', 'other_failure'])
def test_app_retries_only_a_confirmed_return_once(
    world, app_type, outcome: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, image = world
    app = app_type(ctx)
    app.run_record = Mock()
    app.level = app.phase = -1
    app.need_check_game_win = False
    app.after_operation_done = lambda result: Operation.after_operation_done(app, result)
    build = app._init_network
    child = Mock()
    failure = OperationResult(False, '战斗失败' if outcome == 'other_failure' else _UNEXPECTED)
    child.execute.side_effect = [failure, failure, OperationResult(False, '超出重进预算')]
    app._create_runner = Mock(return_value=child)
    if outcome == 'screen_changed':
        ctx.controller.screenshot.side_effect = [(1.0, image), (2.0, np.zeros_like(image))]

    def start_in_hollow() -> None:
        # 从出战后的「自动运行」进入真实节点图。模拟重新选本、出战后再次返回大世界。
        build()
        app._current_node = app._node_map['自动运行']
        for name in ('前往枯萎之都-入口', '选择副本类型', '选择副本', '出战'):
            monkeypatch.setattr(app._node_map[name], 'op_method', lambda op: op.round_success())
        monkeypatch.setattr(app._node_map['下一步'], 'op_method', lambda op: op.round_success('出战'))

    app._init_network = start_in_hollow
    enter_running_state(ctx)
    try:
        with patch.object(withered_domain_app, 'TransportByCompendium') as transport:
            tp = transport.return_value.execute
            tp.return_value = OperationResult(False, '传送失败') if outcome == 'transport_failure' else OperationResult(True)
            result = Operation.execute(app)
            assert not result.success
            if outcome in ('other_failure', 'screen_changed'):
                transport.assert_not_called()
                assert result.status == ('战斗失败' if outcome == 'other_failure' else _UNEXPECTED)
            else:
                tp.assert_called_once()
                assert app.level == app.phase == 1
                assert result.status == ('传送失败' if outcome == 'transport_failure' else _UNEXPECTED)
                assert child.execute.call_count == (1 if outcome == 'transport_failure' else 2)
            app.run_record.add_daily_times.assert_not_called()
            ctx.controller.click.assert_not_called()
    finally:
        reset_running_state(ctx, app)


@pytest.mark.parametrize('app_type', [WitheredDomainApp, HollowEvalSpeedApp])
def test_real_runner_returns_to_entry_and_rechecks_quota(world, app_type, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, _ = world
    app = app_type(ctx)
    app.need_check_game_win = False
    app.after_operation_done = lambda result: Operation.after_operation_done(app, result)
    app.run_record = Mock()
    app.run_record.is_finished_by_week.return_value = True
    build = app._init_network
    runner = app._create_runner()
    runner.need_check_game_win = False
    runner.run_record = app.run_record
    app._create_runner = Mock(side_effect=[runner])

    def start_in_hollow() -> None:
        build()
        app._current_node = app._node_map['自动运行']
        for name in ('前往枯萎之都-入口', '完成后等待加载'):
            monkeypatch.setattr(app._node_map[name], 'op_method', lambda op: op.round_success())

    app._init_network = start_in_hollow
    enter_running_state(ctx)
    try:
        with (
            patch.object(withered_domain_app, 'TransportByCompendium') as transport,
            patch.object(withered_domain_app, 'BackToNormalWorld') as finish,
        ):
            transport.return_value.execute.return_value = OperationResult(True)
            finish.return_value.execute.return_value = OperationResult(True)
            assert Operation.execute(app).success
            transport.return_value.execute.assert_called_once()
            app.run_record.is_finished_by_week.assert_called_once()
            finish.return_value.execute.assert_called_once()
            app.run_record.add_daily_times.assert_not_called()
            ctx.controller.click.assert_not_called()
    finally:
        reset_running_state(ctx, app)
