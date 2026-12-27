"""前台输入、有效帧重试及焦点丢失时的按键收尾。"""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, PropertyMock, call

import numpy as np
import pytest

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_node import OperationNode
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum

if sys.platform != 'darwin':
    pytest.skip('需要 macOS 云客户端适配', allow_module_level=True)

from zzz_od.macos import controller as mac
from zzz_od.macos.controller import MacButtons, MacController, _CloudKeyboard
from zzz_od.macos.window import Viewport


def test_repeated_world_shortcut_clicks_visible_entry(viewport):
    ctrl = object.__new__(MacController)
    ctrl._last_shortcut = None
    ctrl.btn_controller = MagicMock()
    ctrl.btn_controller.require_view.return_value = viewport
    ctrl._mouse_down = Mock(return_value=nullcontext())
    p = Point(80, 45)
    assert ctrl.click(p, pc_alt=True, gamepad_key='map')
    assert ctrl.click(p, pc_alt=True, gamepad_key='map')
    ctrl._mouse_down.assert_called_once_with(viewport, viewport.point(p))


@pytest.mark.parametrize(
    'native, interrupted_after',
    [(True, None), (False, None), (True, 1), (True, 3)],
    ids=['commit', 'game', 'editor_changed', 'editor_closed_before_commit'],
)
def test_native_editor_commits_once(monkeypatch, viewport, native, interrupted_after):
    from pynput import keyboard

    from zzz_od.backend.backend_context import ZzzBackendContext

    editor = object() if native else None
    key = object.__new__(_CloudKeyboard)
    key.require_view = Mock(return_value=viewport)
    write, tap = Mock(), Mock()

    def focused_editor(_):
        if write.call_count == interrupted_after:
            return object() if interrupted_after == 1 else None
        return editor

    monkeypatch.setattr(mac, 'cloud_text_editor', focused_editor)
    monkeypatch.setattr(mac, 'time', Mock())
    monkeypatch.setattr(keyboard.Controller, 'type', write)
    monkeypatch.setattr(key, 'tap', tap)
    ctrl = object.__new__(MacController)
    ctrl.game_win = Mock(is_win_valid=True)
    ctrl.keyboard_controller = SimpleNamespace(keyboard=key)
    backend = ZzzBackendContext(SimpleNamespace(controller=ctrl, ready_for_application=True))
    if interrupted_after is None:
        assert backend.input_text('ABC', use_clipboard=False).method == 'keyboard'
    else:
        with pytest.raises(RuntimeError, match='编辑器'):
            backend.input_text('ABC', use_clipboard=False)
    assert [c.args[0] for c in write.call_args_list] == list('ABC'[:interrupted_after])
    if native and interrupted_after is None:
        tap.assert_called_once_with(keyboard.Key.enter)
    else:
        tap.assert_not_called()


def test_transient_window_loss_waits_for_fresh_frame(monkeypatch):
    ctrl = object.__new__(MacController)
    ctrl.game_win, ctrl.btn_controller = Mock(), Mock()
    ctrl.game_win.is_win_valid = True
    image = np.ones((1080, 1920, 3), dtype=np.uint8)
    ctrl.game_win.capture.side_effect = (None, image)
    monkeypatch.setattr('zzz_od.macos.controller.time.sleep', lambda _: None)
    assert ctrl.get_screenshot() is image
    ctrl.btn_controller.reset.assert_called_once()
    assert not image[:24, 1680:].any()


@pytest.fixture
def input_controller(monkeypatch, viewport):
    from one_dragon.base.controller.pc_button import keyboard_mouse_controller
    from zzz_od.controller.zzz_pc_controller import ZPcController

    # 保留真实控制器与按键账本，仅替换窗口和系统键鼠。
    monkeypatch.setattr(keyboard_mouse_controller.keyboard, 'Controller', Mock)
    monkeypatch.setattr(keyboard_mouse_controller.mouse, 'Controller', Mock)
    monkeypatch.setattr(mac, '_CloudKeyboard', Mock())
    window = Mock(is_win_valid=True)
    window.input_view.return_value = viewport
    monkeypatch.setattr(mac, 'CloudWindow', Mock(return_value=window))
    config = Mock()
    config.get_action_keys.return_value = {'move_w': 'w'}
    return ZPcController(config, 'screencapture')


@pytest.mark.parametrize('event', ['missing_frame', 'window_closed', 'focus_lost', 'pause'])
def test_movement_restarts_after_input_reset(monkeypatch, viewport, input_controller, event):
    from zzz_od.macos.context import MacCloudContext

    ctrl = input_controller
    window = ctrl.game_win
    window.is_win_valid = event != 'window_closed'
    buttons = ctrl.btn_controller
    ctrl.start_moving_forward()
    assert buttons.is_held('w') and ctrl.is_moving

    if event == 'focus_lost':
        window.input_view.return_value = None
        assert not ctrl.click(Point(20, 30))
        window.input_view.return_value = viewport
    elif event == 'pause':
        MacCloudContext._release_inputs(SimpleNamespace(controller=ctrl), None)
    else:
        frame = np.zeros((90, 160, 3), dtype=np.uint8) if window.is_win_valid else None
        window.capture.side_effect = [None, frame]
        monkeypatch.setattr(mac.time, 'sleep', lambda _: None)
        assert ctrl.get_screenshot() is frame

    assert not buttons.is_held('w') and not ctrl.is_moving
    buttons.keyboard.release.assert_called_once()
    ctrl.start_moving_forward()
    ctrl.start_moving_forward()
    assert buttons.is_held('w') and ctrl.is_moving
    assert buttons.keyboard.press.call_count == 2


def test_game_node_retries_missing_frame_then_receives_new_frame(monkeypatch):
    controller = object.__new__(MacController)
    image = np.ones((2, 2, 3), dtype=np.uint8)
    controller.screenshot = Mock(side_effect=[(1.0, None), (2.0, image)])
    op = Operation(SimpleNamespace(controller=controller))
    op.last_screenshot = np.zeros_like(image)
    handle = Mock(return_value=op.round_success())
    op._current_node = OperationNode('打开快捷手册', handle)
    monkeypatch.setattr(op, '_after_round_wait', lambda **_: None)

    missing = op._execute_one_round()
    assert missing.result == OperationRoundResultEnum.RETRY
    assert missing.status == '未取得有效的游戏画面'
    assert op.last_screenshot is None
    handle.assert_not_called()
    assert op._execute_one_round().is_success
    assert op.last_screenshot is image
    handle.assert_called_once_with(op)


def test_missing_frame_policy_is_scoped_to_one_operation_thread(monkeypatch):
    controller = object.__new__(MacController)
    ControllerBase.__init__(controller)
    frame = np.ones((2, 3, 3), dtype=np.uint8)
    capture = Mock(side_effect=[frame, None, None, None])
    controller.game_win = SimpleNamespace(capture=capture, is_win_valid=False)
    controller.btn_controller = Mock()
    op = Operation(SimpleNamespace(controller=controller))
    monkeypatch.setattr(op, '_after_round_wait', lambda **_: None)

    def read_in_both_threads(current):
        with ThreadPoolExecutor(max_workers=1) as worker:
            _, preview = worker.submit(controller.screenshot).result(timeout=5)
        assert preview is None
        controller.screenshot()
        return current.round_success()

    op._current_node = OperationNode('截图预览与任务同时运行', read_in_both_threads)
    result = op._execute_one_round()
    assert result.result == OperationRoundResultEnum.RETRY
    assert result.status == '未取得有效的游戏画面'
    # 同一线程已经退出任务轮次，独立预览恢复可选截图契约。
    assert controller.screenshot()[1] is None
    assert capture.call_count == 4


@pytest.mark.parametrize('controller_class,need_window,auto_capture', [
    (MacController, False, True),   # 入场节点自行处理无画面和窗口激活
    (MacController, True, False),   # 无截图的节点仍可执行
])
def test_nodes_with_their_own_capture_policy(controller_class, need_window, auto_capture):
    controller = object.__new__(controller_class)
    controller.screenshot = Mock(return_value=(1.0, None))
    op = Operation(SimpleNamespace(controller=controller), need_check_game_win=need_window)
    handle = Mock(return_value=op.round_success())
    op._current_node = OperationNode('检查', handle, screenshot_before_round=auto_capture)

    assert op._execute_one_round().is_success
    handle.assert_called_once_with(op)
    assert controller.screenshot.call_count == int(auto_capture)


@pytest.mark.parametrize(
    ('action', 'key'),
    [
        ('menu', 'esc'),
        ('map', 'n'),
        ('map_3d', 'm'),
        ('minimap', 'tab'),
        ('compendium', 'f2'),
        ('function_menu', '`'),
    ],
)
def test_locked_cursor_uses_game_shortcut(viewport, action, key):
    ctrl = object.__new__(MacController)
    ctrl._last_shortcut = None
    ctrl.btn_controller = MagicMock()
    ctrl.btn_controller.require_view.return_value = viewport
    assert ctrl.click(Point(20, 30), pc_alt=True, gamepad_key=action)
    ctrl.btn_controller.press.assert_called_once_with(key, 0.1)
    assert not ctrl.click(Point(-1, 30), pc_alt=True, gamepad_key=action)
    ctrl.btn_controller.mouse.press.assert_not_called()


@pytest.mark.parametrize('pc_alt', [False, True])
def test_missed_event_area_click_retries_without_mouse_down(monkeypatch, viewport, pc_alt):
    controller = object.__new__(MacController)
    buttons = MagicMock()
    controller.btn_controller = buttons
    buttons.require_view.return_value = viewport
    # 云客户端仍锁定光标，系统没有把指针移动到请求的事件区域。
    cursor = PropertyMock(return_value=viewport.point(Point(10, 10)))
    monkeypatch.setattr(type(buttons.mouse), 'position', cursor, raising=False)
    monkeypatch.setattr(mac.time, 'sleep', lambda _: None)
    area = SimpleNamespace(center=Point(80, 45), pc_alt=pc_alt, gamepad_key=None)
    loader = SimpleNamespace(get_area=Mock(return_value=area))
    op = Operation(SimpleNamespace(controller=controller, screen_loader=loader))

    def click_event(current):
        return current.round_by_click_area('零号空洞-事件', '空白')

    op._current_node = OperationNode('画面识别', click_event, screenshot_before_round=False)
    result = op._execute_one_round()

    assert result.result == OperationRoundResultEnum.RETRY
    assert result.status == '点击失败 空白'
    loader.get_area.assert_called_once_with('零号空洞-事件', '空白')
    cursor.assert_any_call(viewport.point(area.center))
    assert buttons.press.call_args_list == ([call('alt', None)] if pc_alt else [])
    assert buttons.release.call_args_list == ([call('alt')] if pc_alt else [])


def test_resize_between_move_and_press_sends_no_mouse_down(viewport):
    ctrl = object.__new__(MacController)
    ctrl.btn_controller = MagicMock()
    ctrl.btn_controller.require_view.side_effect = [viewport, None]
    assert ctrl.click(Point(12, 15)) is False
    ctrl.btn_controller.press.assert_not_called()


@pytest.mark.parametrize('device_error', [RuntimeError, OSError])
def test_mouse_device_error_propagates_and_releases_alt(monkeypatch, viewport, device_error):
    ctrl = object.__new__(MacController)
    ctrl.btn_controller = MagicMock()
    ctrl.btn_controller.require_view.return_value = viewport
    cursor = PropertyMock(side_effect=device_error('模拟设备故障'))
    monkeypatch.setattr(type(ctrl.btn_controller.mouse), 'position', cursor, raising=False)
    monkeypatch.setattr(mac.time, 'sleep', lambda _: None)

    with pytest.raises(device_error, match='模拟设备故障'):
        ctrl.click(Point(10, 10), pc_alt=True)

    ctrl.btn_controller.press.assert_called_once_with('alt', None)
    ctrl.btn_controller.release.assert_called_once_with('alt')


@pytest.mark.parametrize('interruption', ['window_changed', 'button_released'])
def test_drag_stops_and_releases_before_destination(
    monkeypatch, viewport, input_controller, interruption,
):
    from pynput.mouse import Button

    buttons = input_controller.btn_controller
    start, end = Point(20, 10), Point(100, 50)

    def interrupt_after_move(_):
        if buttons.mouse.position == viewport.point(start):
            return
        if interruption == 'window_changed':
            input_controller.game_win.input_view.return_value = replace(viewport, pid=99)
        else:
            buttons.reset()

    clock = SimpleNamespace(
        sleep=interrupt_after_move, monotonic=Mock(side_effect=[0, 0.2, 1])
    )
    monkeypatch.setattr(mac, 'time', clock)
    with pytest.raises(RuntimeError, match='拖动期间窗口发生变化'):
        input_controller.drag_to(end, start, timing=mac.DragTiming(0, 0.4, 0))
    assert buttons.mouse.position == viewport.point(Point(60, 30))
    buttons.mouse.press.assert_called_once_with(Button.left)
    buttons.mouse.release.assert_called_once_with(Button.left)
    assert not buttons.is_held('mouse_left')


@pytest.mark.parametrize('pause', [True, False], ids=['pause_at_end', 'complete'])
def test_team_scroll_requires_holding_until_release(
    monkeypatch, viewport, input_controller, pause,
):
    from pynput.mouse import Button
    from test.harness.fixture_controller import fast_sleep

    from zzz_od.macos.context import MacCloudContext
    from zzz_od.operation.choose_predefined_team import ChoosePredefinedTeam

    ctx = SimpleNamespace(controller=input_controller)
    view = replace(viewport, width=1920, height=1080)
    input_controller.game_win.input_view.return_value = view
    buttons = input_controller.btn_controller
    op = ChoosePredefinedTeam(ctx, shiyu_target_list=[])
    op._scan_team_page = Mock(return_value=False)

    def wait(seconds):
        if seconds == op.TEAM_DRAG_TIMING.release_wait:
            assert buttons.mouse.position == view.point(op.TEAM_DRAG_END)
            assert buttons.is_held('mouse_left')
            if pause:
                MacCloudContext._release_inputs(ctx, None)

    clock = SimpleNamespace(sleep=Mock(side_effect=wait), monotonic=Mock(side_effect=[0, 1]))
    monkeypatch.setattr(mac, 'time', clock)
    with fast_sleep(op):
        if pause:
            with pytest.raises(RuntimeError, match='拖动'):
                op.choose_team()
        else:
            assert op.choose_team().result == OperationRoundResultEnum.WAIT
    assert op.current_scroll_page == (0 if pause else 1)
    clock.sleep.assert_called_with(op.TEAM_DRAG_TIMING.release_wait)
    buttons.mouse.release.assert_called_once_with(Button.left)
    assert not buttons.is_held('mouse_left')


@pytest.mark.parametrize(
    ('start', 'end'),
    [(Point(-1, 10), Point(100, 50)), (Point(20, 10), Point(160, 50))],
    ids=['outside_start', 'outside_end'],
)
def test_drag_rejects_out_of_bounds_before_press(input_controller, start, end):
    with pytest.raises(ValueError, match='拖动位置超出'):
        input_controller.drag_to(end, start)
    input_controller.btn_controller.mouse.press.assert_not_called()


def test_direct_mouse_press_outside_game_keeps_cursor(viewport):
    buttons = object.__new__(MacButtons)
    buttons.require_view = lambda: viewport
    buttons.mouse = MagicMock()
    buttons.mouse.position = (2, 3)
    with pytest.raises(RuntimeError):
        buttons.press('mouse_left')
    assert buttons.mouse.position == (2, 3)
    buttons.mouse.press.assert_not_called()


def test_relative_motion_does_not_run_into_window_edge(monkeypatch):
    view = Viewport(9, Rect(0, 0, 160, 90), Rect(0, 0, 160, 90), 160, 90)
    ctrl = object.__new__(mac.MacController)
    ctrl.standard_width, ctrl.standard_height = 160, 90
    ctrl.btn_controller = Mock()
    ctrl.btn_controller.require_view.return_value = view
    post = Mock()
    monkeypatch.setattr(mac.cg, 'CGEventPost', post)
    monkeypatch.setattr(mac.time, 'sleep', lambda _: None)
    ctrl.move_mouse_relative(113, -41)
    events = [call.args[1] for call in post.call_args_list]
    assert len(events) == 4
    for field, expected in [
        (mac.cg.kCGMouseEventDeltaX, 113),
        (mac.cg.kCGMouseEventDeltaY, -41),
    ]:
        parts = [mac.cg.CGEventGetIntegerValueField(e, field) for e in events]
        assert sum(parts) == expected
        assert max(map(abs, parts)) <= 30
    assert all(tuple(mac.cg.CGEventGetLocation(e)) == (80, 45) for e in events)
    ctrl.btn_controller.require_view.side_effect = [view, None]
    post.reset_mock()
    with pytest.raises(RuntimeError):
        ctrl.move_mouse_relative(80, 0)
    assert post.call_count == 1


@pytest.mark.parametrize('down', [3, -2, 0])
def test_wheel_keeps_direction_and_notches(monkeypatch, down):
    view = Viewport(12, Rect(1, 4, 161, 94), Rect(1, 4, 161, 94), 160, 90)
    ctrl = object.__new__(mac.MacController)
    ctrl.btn_controller = Mock()
    ctrl.btn_controller.require_view.return_value = view
    post = Mock()
    monkeypatch.setattr(mac.cg, 'CGEventPost', post)
    monkeypatch.setattr(mac.time, 'sleep', lambda _: None)
    ctrl.scroll(down, Point(86, 41))
    events = [call.args[1] for call in post.call_args_list]
    assert len(events) == abs(down)
    assert (
        sum(
            mac.cg.CGEventGetIntegerValueField(e, mac.cg.kCGScrollWheelEventDeltaAxis1)
            for e in events
        )
        == down
    )
    assert all(tuple(mac.cg.CGEventGetLocation(e)) == (87, 45) for e in events)


@pytest.mark.parametrize('trusted, reason', [(False, '辅助功能'), (True, '无法激活')])
def test_start_reports_permission_or_activation_failure(monkeypatch, trusted, reason):
    ctrl = object.__new__(MacController)
    ctrl.game_win = MagicMock(is_win_valid=True)
    ctrl.game_win.active.return_value = False
    ctrl.btn_controller = MagicMock()
    monkeypatch.setattr(mac.ax, 'AXIsProcessTrusted', lambda: trusted)
    monkeypatch.setattr(mac.cg, 'CGPreflightPostEventAccess', lambda: True)
    monkeypatch.setattr(mac.cg, 'CGPreflightScreenCaptureAccess', lambda: True)

    assert ctrl.init_before_context_run() is False
    assert reason in ctrl.run_start_error
    assert ctrl.game_win.active.called == trusted
