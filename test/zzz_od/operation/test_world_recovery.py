"""插件识别自己的画面，宿主裁决是否可以继续运行。"""

from threading import Condition, Event, Thread, current_thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.application.application_factory import ApplicationFactory
from one_dragon.base.operation.application.group_application import GroupApplication
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.enter_game.enter_game import EnterGame


@pytest.fixture
def recovery(test_context, monkeypatch):
    """用已有的非大世界截图代替第三方画面，不要求安装任何插件。"""
    monkeypatch.setattr(test_context, 'controller', FixtureController(test_context))
    frame = test_context.load_screen('迷失之地-入口-常规', '常规副本')
    handler = Mock()

    class RecoveryFactory(ApplicationFactory):
        def create_world_recovery(self, screen):
            return handler if screen is frame else None

    factory = RecoveryFactory(SimpleNamespace(
        APP_ID='test_recovery', APP_NAME='测试玩法', DEFAULT_GROUP=False, NEED_NOTIFY=False,
    ))
    monkeypatch.setitem(test_context.run_context._application_factory_map, factory.app_id, factory)
    monkeypatch.setattr(test_context.run_context, 'world_recovery_failure', None)
    monkeypatch.setattr(test_context.run_context, 'last_run_result', None)
    monkeypatch.setattr(test_context.run_context, '_last_resume_at', None, raising=False)
    enter_running_state(test_context)
    try:
        yield frame, handler
    finally:
        reset_running_state(test_context, handler)


def test_minimap_alone_is_not_world(test_context, monkeypatch, recovery):
    """局内也能检测到小地图，不能因此给下一个应用放行。"""
    op = BackToNormalWorld(test_context)
    op.last_screenshot = test_context.load_screen('迷失之地-入口-常规', '常规副本')
    monkeypatch.setattr(op, 'check_and_update_current_screen', Mock(return_value=None))
    monkeypatch.setattr(op, 'round_by_goto_screen', Mock(return_value=op.round_fail()))
    monkeypatch.setattr(test_context.world_patrol_service, 'cut_mini_map', Mock(return_value=Mock(play_mask_found=True)))
    click = Mock()
    monkeypatch.setattr(test_context.controller, 'click', click)

    with fast_sleep(op):
        result = op.check_screen_and_run()

    assert not result.is_success and result.status == '仅发现小地图，等待大世界画面'
    click.assert_not_called()


@pytest.mark.parametrize('operation', [EnterGame, BackToNormalWorld])
def test_recovery_precedes_generic_clicks(test_context, recovery, monkeypatch, operation):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '无法安全暂离')
    op = operation(test_context)
    op.last_screenshot = frame
    click = Mock()
    monkeypatch.setattr(test_context.controller, 'click', click)
    with fast_sleep(op):
        result = op.wait_loading() if operation is EnterGame else op.check_screen_and_run()
    assert result.is_fail and result.status == '无法安全暂离'
    handler.execute.assert_called_once()
    click.assert_not_called()


@pytest.mark.parametrize(('fresh', 'world'), [(True, True), (True, False), (False, True)])
def test_verify_recovery_destination(test_context, monkeypatch, recovery, fresh, world):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(True)
    op = EnterGame(test_context)
    op.last_screenshot = frame
    op.last_screenshot_time = 1
    landing = test_context.load_screen('大世界', '普通') if world else frame
    monkeypatch.setattr(test_context.controller, 'screenshot', Mock(return_value=(2 if fresh else 1, landing)))

    with fast_sleep(op):
        result = op.wait_loading()

    handler.execute.assert_called_once()
    if fresh and world:
        assert result.is_success and result.status == '大世界'
    else:
        assert result.is_fail


def test_group_stops_before_next_app_when_recovery_fails(test_context, recovery, monkeypatch):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '尚在对局中')
    group, app = _group(test_context, monkeypatch, 'next_app')
    group.last_screenshot = frame

    result = group.run_app()

    assert result.is_fail and result.status == '尚在对局中'
    app.execute.assert_not_called()


@pytest.mark.parametrize('entry', ['check_screen', 'check_enter_click_status'])
def test_login_can_skip_intermediate_frames(test_context, monkeypatch, recovery, entry):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '保留当前对局')
    op = EnterGame(test_context)
    op.force_login = False
    op.last_screenshot = frame
    monkeypatch.setattr(op, 'check_game_data_updated', Mock(return_value=None))
    monkeypatch.setattr(op, 'check_enter_click_status_text', Mock(return_value=(None, None)))

    with fast_sleep(op):
        result = getattr(op, entry)()
    assert result.is_fail and result.status == '保留当前对局'
    handler.execute.assert_called_once()


def test_force_login_is_not_bypassed(test_context, monkeypatch, recovery):
    frame, handler = recovery
    op = EnterGame(test_context)
    op.last_screenshot = frame
    op.force_login = True
    op.already_login = False
    monkeypatch.setattr(op, 'check_game_data_updated', Mock(return_value=None))
    monkeypatch.setattr(op, 'round_by_find_and_click_area', Mock(return_value=op.round_fail()))

    with fast_sleep(op):
        result = op.check_enter_click_status()
    assert result.status == '等待切换账号'
    handler.execute.assert_not_called()


def test_multiple_claims_fail_without_input(test_context, monkeypatch, recovery):
    frame, handler = recovery
    other = Mock()
    monkeypatch.setitem(test_context.run_context._application_factory_map, 'other', other)
    result = test_context.run_context.try_recover_world(frame, 1)
    assert not result.success and '多个玩法' in result.status
    handler.execute.assert_not_called()
    other.create_world_recovery.return_value.execute.assert_not_called()


def test_no_claim_preserves_navigation(test_context, recovery):
    _, handler = recovery
    frame = test_context.load_screen('大世界', '普通')
    assert test_context.run_context.try_recover_world(frame, 1) is None
    handler.execute.assert_not_called()


@pytest.mark.parametrize('case', ['recursive', 'error', 'stopped'])
def test_recovery_failure_never_falls_through(test_context, recovery, case):
    frame, handler = recovery
    context = test_context.run_context
    if case == 'recursive':
        handler.execute.side_effect = lambda: context.try_recover_world(frame, 1)
    elif case == 'error':
        handler.execute.side_effect = ValueError('识别失败')
    else:
        reset_running_state(test_context, handler)
    result = context.try_recover_world(frame, 1)
    assert result is not None and not result.success and result.status
    assert handler.execute.call_count == (0 if case == 'stopped' else 1)


def _group(test_context, monkeypatch, app_id):
    app = Mock(app_id=app_id)
    app.execute.return_value = OperationResult(True)
    monkeypatch.setattr(test_context.run_context, 'get_application', Mock(return_value=app))
    monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=None))
    group = GroupApplication(test_context, 'test')
    group._group_config = SimpleNamespace(app_list=[SimpleNamespace(app_id=app_id, enabled=True)])
    return group, app


@pytest.mark.parametrize('matched', [False, True])
def test_factory_cannot_suppress_recursive_recovery(test_context, monkeypatch, recovery, matched):
    """只读识别阶段递归调用返回，不能靠返回 None 或操作对象绕过失败。"""
    frame, handler = recovery
    context = test_context.run_context
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group.last_screenshot_time = 1
    nested = []

    def claim(screen):
        nested.append(context.try_recover_world(screen, 1))
        return handler if matched else None

    monkeypatch.setattr(context._application_factory_map['test_recovery'], 'create_world_recovery', claim)
    assert group.run_app().is_fail
    assert len(nested) == 1 and not nested[0].success
    assert context.world_recovery_failure is nested[0]
    assert context.try_recover_world(frame, 2) is nested[0]
    handler.execute.assert_not_called()
    app.execute.assert_not_called()


def test_parallel_claim_rejected_without_failing_owner(test_context, monkeypatch, recovery):
    """另一个线程的重复请求只拒绝该请求，不能中止正在识别的线程。"""
    frame, _ = recovery
    context = test_context.run_context
    parallel = []

    def claim(screen):
        worker = Thread(target=lambda: parallel.append(context.try_recover_world(screen, 1)), daemon=True)
        worker.start()
        worker.join(timeout=3)
        return None

    monkeypatch.setattr(context._application_factory_map['test_recovery'], 'create_world_recovery', claim)
    assert context.try_recover_world(frame, 1) is None
    assert len(parallel) == 1 and not parallel[0].success
    assert context.world_recovery_failure is None


def test_group_checks_own_game_before_starting_it(test_context, monkeypatch, recovery):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '正在对局')
    group, app = _group(test_context, monkeypatch, 'test_recovery')
    group.last_screenshot = frame
    result = group.run_app()
    assert result.is_fail and result.status == '正在对局'
    app.execute.assert_not_called()


def test_group_stops_even_when_application_handles_nested_failure(test_context, monkeypatch, recovery):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '无法安全返回')
    group, app = _group(test_context, monkeypatch, 'next_app')
    group.last_screenshot = test_context.load_screen('大世界', '普通')

    def attempt_recovery():
        test_context.run_context.try_recover_world(frame, 2)
        return OperationResult(True)  # 子应用可能把失败处理为已结束

    app.execute.side_effect = attempt_recovery
    result = group.run_app()
    assert result.is_fail and result.status == '无法安全返回'
    assert not test_context.run_context.try_recover_world(frame, 3).success
    handler.execute.assert_called_once()


def test_group_waits_for_frame_without_skipping_application(test_context, monkeypatch, recovery):
    group, app = _group(test_context, monkeypatch, 'next_app')
    group.last_screenshot = None
    with fast_sleep(group):
        assert not group.run_app().is_success
    app.execute.assert_not_called()
    group.last_screenshot = test_context.load_screen('大世界', '普通')
    assert group.run_app().is_success
    app.execute.assert_called_once()


def test_group_keeps_normal_failure_policy(test_context, monkeypatch, recovery):
    group, app = _group(test_context, monkeypatch, 'next_app')
    group.last_screenshot = test_context.load_screen('大世界', '普通')
    app.execute.return_value = OperationResult(False, '日常任务未完成')
    assert group.run_app().status == GroupApplication.STATUS_NEXT


def test_transport_still_receives_minimap_status(test_context, monkeypatch, recovery):
    op = BackToNormalWorld(test_context, allow_battle=True)
    op.last_screenshot = test_context.load_screen('大世界', '普通')
    monkeypatch.setattr(op, 'check_and_update_current_screen', Mock(return_value=None))
    monkeypatch.setattr(op, 'round_by_goto_screen', Mock(return_value=op.round_fail()))
    monkeypatch.setattr(test_context.world_patrol_service, 'cut_mini_map', Mock(return_value=Mock(play_mask_found=True)))
    with fast_sleep(op):
        result = op.check_screen_and_run()
    assert result.is_success and result.status == '发现地图'


@pytest.mark.parametrize(('enabled', 'done'), [(False, False), (True, True)])
def test_disabled_and_finished_apps_do_not_touch_game(test_context, monkeypatch, recovery, enabled, done):
    frame, handler = recovery
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group._group_config.app_list[0].enabled = enabled
    monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=Mock(is_done=done)))
    assert group.run_app().is_success
    handler.execute.assert_not_called()
    app.execute.assert_not_called()


def test_recovery_failure_does_not_leak_into_new_run(test_context, monkeypatch, recovery):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '无法安全返回')
    context = test_context.run_context
    assert not context.try_recover_world(frame, 1).success
    reset_running_state(test_context, handler)
    monkeypatch.setattr(test_context.controller, 'init_before_context_run', Mock(return_value=True))
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    assert context.start_running()
    assert context.try_recover_world(test_context.load_screen('大世界', '普通'), 2) is None


def test_recover_before_accepting_cached_world(test_context, monkeypatch, recovery):
    frame, handler = recovery
    handler.execute.return_value = OperationResult(False, '仍在局内')
    op = BackToNormalWorld(test_context)
    op.last_screenshot = frame
    monkeypatch.setattr(op, 'check_and_update_current_screen', Mock(return_value='大世界-普通'))
    result = op.check_screen_and_run()
    assert result.is_fail and result.status == '仍在局内'


def test_group_starts_application_only_after_host_verifies_world(test_context, monkeypatch, recovery):
    frame, handler = recovery
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group.last_screenshot_time = 1
    expected = test_context.load_screen('大世界', '普通')
    order = Mock()
    order.attach_mock(handler.execute, 'recover')
    order.attach_mock(app.execute, 'start')
    monkeypatch.setattr(test_context.controller, 'screenshot', order.screenshot)
    handler.execute.return_value = OperationResult(True)
    order.screenshot.return_value = (2, expected)
    assert group.run_app().status == GroupApplication.STATUS_NEXT
    assert [action[0] for action in order.mock_calls] == ['recover', 'screenshot', 'start']
    order.screenshot.assert_called_once_with(independent=True)


@pytest.mark.parametrize('phase', ['claim', 'capture', 'stop'])
def test_pause_during_recovery_waits_for_new_frame(test_context, monkeypatch, recovery, phase):
    """暂停时不能放行应用、记为失败或反复执行同一玩法。"""
    frame, handler = recovery
    context = test_context.run_context
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group.last_screenshot_time = 1
    landing = test_context.load_screen('大世界', '普通')
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    paused = Event()
    done = Event()

    def pause():
        context.switch_context_pause_and_run()
        paused.set()

    def claim(screen):
        if phase == 'claim':
            pause()
        return handler

    def capture(independent):
        assert independent and context.is_context_running
        if phase != 'claim' and not paused.is_set():
            pause()
            return 2, frame
        return 3, landing

    factory = context._application_factory_map['test_recovery']
    monkeypatch.setattr(factory, 'create_world_recovery', claim)
    monkeypatch.setattr(test_context.controller, 'screenshot', Mock(side_effect=capture))
    handler.execute.return_value = OperationResult(True)
    results = []

    def run():
        try:
            results.append(group.run_app())
        finally:
            done.set()

    worker = Thread(target=run, daemon=True)
    worker.start()
    try:
        assert paused.wait(3)
        assert not done.wait(0.1)
        assert context.world_recovery_failure is None
        app.execute.assert_not_called()
    finally:
        if phase == 'stop':
            context.stop_running(by_user=True)
        elif context.is_context_pause:
            context.switch_context_pause_and_run()
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert handler.execute.call_count == (0 if phase == 'claim' else 1)
    if phase == 'stop':
        assert results[0].is_fail and '停止' in results[0].status
        app.execute.assert_not_called()
    else:
        assert results[0].is_success and context.world_recovery_failure is None
        app.execute.assert_called_once()


def test_pause_and_resume_in_one_capture_discard_old_world(test_context, monkeypatch, recovery):
    frame, handler = recovery
    context = test_context.run_context
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    world = test_context.load_screen('大世界', '普通')
    handler.execute.return_value = OperationResult(True)

    def capture(independent):
        if screenshot.call_count == 1:
            context.switch_context_pause_and_run()
            context.switch_context_pause_and_run()
            return 2, world
        return 3, frame

    screenshot = Mock(side_effect=capture)
    monkeypatch.setattr(test_context.controller, 'screenshot', screenshot)
    result = context.try_recover_world(frame, 1)
    assert not result.success and screenshot.call_count == 2
    handler.execute.assert_called_once()


@pytest.mark.parametrize('scene', ['world', 'game', 'unknown', 'stale'])
def test_pause_between_screenshot_and_claim(test_context, monkeypatch, recovery, scene: str) -> None:
    """入口截图后的暂停可能已结束，不能再让旧图决定下一次操作。"""
    frame, old = recovery
    context = test_context.run_context
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group.last_screenshot_time = 1
    world = test_context.load_screen('大世界', '普通')
    fresh = frame.copy() if scene in ('game', 'unknown') else world
    new = Mock()
    new.execute.return_value = OperationResult(True)
    old.execute.return_value = OperationResult(True)

    def claim(screen) -> Mock | None:
        if screen is frame:
            return old
        return new if screen is fresh and scene == 'game' else None

    factory = context._application_factory_map['test_recovery']
    monkeypatch.setattr(factory, 'create_world_recovery', claim)
    screenshot = Mock(side_effect=[(1 if scene == 'stale' else 2, fresh), (3, world)])
    monkeypatch.setattr(test_context.controller, 'screenshot', screenshot)
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    context.switch_context_pause_and_run()
    context.switch_context_pause_and_run()

    result = group.run_app()
    old.execute.assert_not_called()
    assert new.execute.call_count == (1 if scene == 'game' else 0)
    if scene in ('world', 'game'):
        assert result.is_success
        app.execute.assert_called_once()
    elif scene == 'unknown':
        assert result.result == OperationRoundResultEnum.WAIT
        assert context.world_recovery_failure is None
        app.execute.assert_not_called()
        group.last_screenshot = fresh
        group.last_screenshot_time = context._last_resume_at + 1
        assert group.run_app().status == GroupApplication.STATUS_NEXT
        app.execute.assert_called_once()
    else:
        assert result.is_fail and context.world_recovery_failure is not None
        app.execute.assert_not_called()


@pytest.mark.parametrize('operation', [EnterGame, BackToNormalWorld])
def test_resume_on_unclaimed_menu_rechecks_without_using_old_frame(
    test_context, monkeypatch, recovery, operation,
) -> None:
    """没有插件接管时也要丢掉暂停前的入口图，下一轮才可继续通用识别。"""
    frame, _ = recovery
    context = test_context.run_context
    monkeypatch.setattr(context, '_application_factory_map', {})
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    op = operation(test_context)
    op.last_screenshot = frame
    op.last_screenshot_time = 1
    context.switch_context_pause_and_run()
    context.switch_context_pause_and_run()
    menu = frame.copy()
    capture = Mock(return_value=(context._last_resume_at + 1, menu))
    monkeypatch.setattr(test_context.controller, 'screenshot', capture)
    click = Mock()
    monkeypatch.setattr(test_context.controller, 'click', click)
    if operation is EnterGame:
        run = op.wait_loading
        generic = Mock(return_value=op.round_success('已识别菜单'))
        monkeypatch.setattr(op, 'check_screen_to_interact', generic)
    else:
        run = op.check_screen_and_run
        generic = Mock(return_value='大世界-普通')
        monkeypatch.setattr(op, 'check_and_update_current_screen', generic)

    with fast_sleep(op):
        assert run().result == OperationRoundResultEnum.WAIT
        assert context.world_recovery_failure is None
        generic.assert_not_called()
        click.assert_not_called()
        capture.assert_called_once_with(independent=True)
        op.last_screenshot_time, op.last_screenshot = context._last_resume_at + 2, menu.copy()
        assert run().is_success
        generic.assert_called_once()
        click.assert_not_called()


def test_stop_wins_over_pending_resume(test_context, monkeypatch, recovery) -> None:
    """恢复请求排队期间任务已停止，不能用先前读到的暂停状态重新启动。"""
    context = test_context.run_context
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    context.switch_context_pause_and_run()
    queued = Event()
    worker = Thread(target=context.switch_context_pause_and_run, daemon=True)

    class ResumeGate(Condition):
        def __enter__(self) -> bool:
            if current_thread() is worker:
                queued.set()
            return super().__enter__()

    gate = ResumeGate()
    monkeypatch.setattr(context, '_world_resume', gate)
    try:
        with gate:
            worker.start()
            assert queued.wait(3)
            context.stop_running(by_user=True)
    finally:
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert context.is_context_stop


@pytest.mark.parametrize('phase', ['handler', 'landing'])
def test_stopped_recovery_cannot_start_application(test_context, monkeypatch, recovery, phase: str) -> None:
    frame, handler = recovery
    context = test_context.run_context
    group, app = _group(test_context, monkeypatch, 'other')
    group.last_screenshot = frame
    group.last_screenshot_time = 1
    monkeypatch.setattr(context.event_bus, 'dispatch_event', Mock())
    monkeypatch.setattr(test_context.controller, 'init_before_context_run', Mock(return_value=True))
    world = test_context.load_screen('大世界', '普通')
    monkeypatch.setattr(test_context.controller, 'screenshot', Mock(return_value=(2, world)))

    def recover() -> OperationResult:
        if phase == 'handler':
            context.stop_running(by_user=True)
            context.start_running()
        return OperationResult(True)

    handler.execute.side_effect = recover
    if phase == 'landing':
        monkeypatch.setattr(
            test_context.screen_loader,
            'update_current_screen_name',
            lambda _: context.stop_running(by_user=True),
        )
    result = group.run_app()
    assert result.is_fail and '停止' in result.status
    app.execute.assert_not_called()
    handler.execute.assert_called_once()
    assert context.start_running() and context.world_recovery_failure is None
