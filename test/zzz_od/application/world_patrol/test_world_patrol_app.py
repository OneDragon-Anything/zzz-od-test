"""世界巡游按路线实际执行结果判定轮次是否完成。"""

from unittest.mock import Mock

import pytest

from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.world_patrol.operation.world_patrol_run_route import (
    WorldPatrolRunRoute,
)
from zzz_od.application.world_patrol.world_patrol_app import WorldPatrolApp
from zzz_od.application.world_patrol.world_patrol_config import WorldPatrolConfig


def make_app(count: int) -> WorldPatrolApp:
    ctx = Mock()
    service = ctx.world_patrol_service
    service.area_list = ['测试区域']
    service.get_world_patrol_routes_by_area.return_value = [
        Mock(full_id=f'路线{i}') for i in range(1, count + 1)
    ]
    app = WorldPatrolApp(ctx)
    app.config.route_list = ''
    app.config.daily_loop_count = 1
    app.config.route_retry_times = 1
    app.run_record.completed_rounds = 0
    app.run_record.finished = []
    app.run_record.add_record.side_effect = app.run_record.finished.append
    app.init_world_patrol()
    return app


@pytest.mark.parametrize('failures', [1, 12])
def test_failed_routes_prevent_round_completion(
    monkeypatch: pytest.MonkeyPatch, failures: int
) -> None:
    app = make_app(12)
    execute = Mock(
        side_effect=[
            OperationResult(i >= failures, '未找到目标区域' if i < failures else None)
            for i in range(12)
        ]
    )
    monkeypatch.setattr(WorldPatrolRunRoute, 'execute', execute)

    for _ in range(12):
        assert app.run_route().result == OperationRoundResultEnum.WAIT
    result = app.run_route()
    assert result.is_fail
    assert f'{failures}/12' in result.status
    assert '路线1' in result.status and '未找到目标区域' in result.status
    assert app.run_record.finished == [f'路线{i}' for i in range(failures + 1, 13)]


def test_resume_only_retries_unfinished_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_app(2)
    execute = Mock(
        side_effect=[
            OperationResult(False, '未找到目标区域'),
            OperationResult(True),
            OperationResult(True),
        ]
    )
    monkeypatch.setattr(WorldPatrolRunRoute, 'execute', execute)
    app.run_route()
    app.run_route()
    assert app.run_route().is_fail

    app.init_world_patrol()
    app.run_route()
    app.run_route()
    assert app.run_route().status == '路线已全部完成'
    assert app.run_record.finished == ['路线2', '路线1']
    app.decide_next_round()
    app.run_record.inc_completed_rounds.assert_called_once()


@pytest.mark.parametrize('recovered', [True, False])
def test_only_final_retry_result_counts(
    monkeypatch: pytest.MonkeyPatch, recovered: bool
) -> None:
    app = make_app(1)
    stuck = OperationResult(False, '坐标计算失败，重启当前路线')
    execute = Mock(side_effect=[stuck, OperationResult(True) if recovered else stuck])
    monkeypatch.setattr(WorldPatrolRunRoute, 'execute', execute)
    app.run_route()
    assert execute.call_count == 2
    result = app.run_route()
    if recovered:
        assert result.is_success and result.status == '路线已全部完成'
    else:
        assert result.is_fail and '1/1' in result.status


@pytest.mark.parametrize(
    ('action', 'attempts'),
    [
        (WorldPatrolConfig.UI_DISAPPEAR_RESTART_SKIP, 1),
        (WorldPatrolConfig.UI_DISAPPEAR_RESTART_RETRY, 2),
    ],
)
def test_restart_and_skip_leaves_route_unfinished(
    monkeypatch: pytest.MonkeyPatch, action: str, attempts: int
) -> None:
    app = make_app(1)
    app.config.ui_disappear_action = action
    monkeypatch.setattr(app, '_restart_game_for_ui_disappeared', app.round_success)
    execute = Mock(
        return_value=OperationResult(False, WorldPatrolRunRoute.STATUS_UI_DISAPPEARED)
    )
    monkeypatch.setattr(WorldPatrolRunRoute, 'execute', execute)
    assert app.run_route().result == OperationRoundResultEnum.WAIT
    assert execute.call_count == attempts
    result = app.run_route()
    assert result.is_fail and '1/1' in result.status
