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

from one_dragon.base.geometry.rectangle import Rect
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
from zzz_od.application.hollow_zero.withered_domain.withered_domain_context import (
    WitheredDomainContext,
)
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.hollow_zero.hollow_map import hollow_map_utils, hollow_pathfinding
from zzz_od.hollow_zero.hollow_map.hollow_zero_map import HollowZeroMapNode
from zzz_od.hollow_zero.hollow_quick_runner import HollowQuickRunner
from zzz_od.hollow_zero.hollow_runner import HollowRunner
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService

_UNEXPECTED = '空洞运行中意外返回大世界'


@pytest.mark.parametrize('resume', [False, True])
def test_new_run_does_not_inherit_the_previous_map(test_context: TestContext, resume: bool) -> None:
    domain = WitheredDomainContext(test_context)
    domain.data_service.reload()
    entries = domain.data_service.name_2_entry

    def bank_map():
        nodes = [
            HollowZeroMapNode(Rect(600, 500, 720, 620), entries['当前']),
            HollowZeroMapNode(Rect(720, 500, 840, 620), entries['零号银行']),
        ]
        layout = hollow_map_utils.construct_map_from_nodes(test_context, nodes, 10.0)
        hollow_pathfinding.search_map(layout, set(), [])
        return layout

    old, new = bank_map(), bank_map()
    bank = old.nodes[1]
    domain.map_service.map_list.append(old)
    for _ in range(bank.entry.can_visited_times):
        domain.update_context_after_move(old, bank, update_current=False)
    domain.last_target_node = bank
    domain._last_current_node = old.nodes[0]
    domain.invalid_map_times = 4
    assert hollow_pathfinding.get_route_by_entry(new, '零号银行', domain._visited_nodes) is None

    with patch.object(domain.map_service, 'init_event_yolo'):
        start = -1 if resume else 1
        domain.init_before_hollow_start('旧都列车', '旧都列车-内部', start, start)

    if resume:
        assert domain.last_target_node is bank
        assert domain.map_service.map_list == [old]
        assert hollow_pathfinding.had_been_visited(new.nodes[1], domain._visited_nodes)
    else:
        assert hollow_pathfinding.get_route_by_entry(new, '零号银行', domain._visited_nodes) is new.nodes[1]
        assert hollow_pathfinding.get_route_in_1_step(new, domain._visited_nodes, ['零号银行']) is new.nodes[1]
        assert not domain.map_service.map_list
        assert not domain._visited_nodes
        assert domain.last_target_node is domain._last_current_node is None
        assert domain.invalid_map_times == 0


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


@pytest.mark.parametrize('runner_type', [HollowRunner, HollowQuickRunner])
@pytest.mark.parametrize(('last_frames', 'expected'), [
    ([True, True], _UNEXPECTED),
    ([True, False], '未能识别当前画面'),
    ([False], '未能识别当前画面'),
], ids=['confirmed', 'flash', 'unrecognized'])
def test_world_confirmation_at_retry_limit(world, runner_type, last_frames: list[bool], expected: str) -> None:
    """连续 60 次未知后允许复核一次，不给闪过的大世界重置整轮重试次数。"""
    ctx, _ = world
    runner = runner_type(ctx)
    runner.need_check_game_win = False
    frames = [False] * 60 + last_frames
    sequence = iter(frames)
    enter_running_state(ctx)
    try:
        with (
            patch.object(hollow_event_utils, 'check_screen', return_value=None),
            patch.object(hollow_event_utils, 'is_normal_world', side_effect=lambda *_: next(sequence, False)) as detect,
        ):
            result = runner.execute()
        assert not result.success and result.status == expected
        assert detect.call_count == len(frames)
        assert ctx.controller.click.call_count == frames.count(False)
    finally:
        reset_running_state(ctx, runner)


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
        for name in ('前往枯萎之都-入口', '选择副本类型', '选择副本'):
            monkeypatch.setattr(app._node_map[name], 'op_method', lambda op: op.round_success())
        monkeypatch.setattr(app._node_map['下一步'], 'op_method', lambda op: op.round_success('出战'))

    app._init_network = start_in_hollow
    enter_running_state(ctx)
    try:
        with (
            patch.object(withered_domain_app, 'TransportByCompendium') as transport,
            patch.object(withered_domain_app, 'Deploy') as deploy,
        ):
            deploy.return_value.execute.return_value = OperationResult(True)
            tp = transport.return_value.execute
            tp.return_value = OperationResult(False, '传送失败') if outcome == 'transport_failure' else OperationResult(True)
            result = Operation.execute(app)
            assert not result.success
            if outcome in ('other_failure', 'screen_changed'):
                transport.assert_not_called()
                assert result.status == ('战斗失败' if outcome == 'other_failure' else _UNEXPECTED)
            else:
                tp.assert_called_once()
                assert result.status == ('传送失败' if outcome == 'transport_failure' else _UNEXPECTED)
                assert child.execute.call_count == (1 if outcome == 'transport_failure' else 2)
            if outcome == 'repeated':
                deploy.return_value.execute.assert_called_once()
                assert app.level == app.phase == 1
            else:
                deploy.assert_not_called()
                assert app.level == app.phase == -1
            app.run_record.add_daily_times.assert_not_called()
            ctx.controller.click.assert_not_called()
    finally:
        reset_running_state(ctx, app)


@pytest.mark.parametrize('app_type', [WitheredDomainApp, HollowEvalSpeedApp])
@pytest.mark.parametrize('success', [True, False])
def test_deploy_after_resuming_a_previous_run(world, app_type, success: bool) -> None:
    ctx, _ = world
    app = app_type(ctx)
    app.level = app.phase = -1
    with patch.object(withered_domain_app, 'Deploy') as deploy:
        deploy.return_value.execute.return_value = OperationResult(success)
        assert app.deploy().is_success == success
    assert app.level == app.phase == (1 if success else -1)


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
