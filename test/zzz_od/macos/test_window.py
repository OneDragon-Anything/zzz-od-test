"""云窗口可见性、实机坐标与窗口专属截图。"""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image, ImageCms

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect

if sys.platform != 'darwin':
    pytest.skip('需要 macOS 云客户端适配', allow_module_level=True)

from zzz_od.macos.controller import MacButtons
from zzz_od.macos.window import CloudWindow, Viewport


@pytest.mark.parametrize('scale', [1, 2])
@pytest.mark.parametrize('tagged', [True, False])
def test_retina_title_and_coordinates(viewport, scale, tagged):
    image = np.zeros((106 * scale, 160 * scale, 3), np.uint8)
    image[: 16 * scale] = (255, 0, 0)
    image[16 * scale :] = (9, 20, 200)
    profile = (
        ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
        if tagged
        else None
    )
    rgb = viewport.crop(image, profile)
    assert rgb.shape == (90, 160, 3)
    assert (rgb == [9, 20, 200]).all()
    assert viewport.point(Point(0, 0)) == (100, 56)
    assert viewport.point(Point(159, 89)) == (259, 145)
    assert viewport.point(Point(160, 89)) is None
    assert viewport.point(Point(-1, 2)) is None
    assert viewport.crop(np.zeros_like(image)) is None
    assert viewport.crop(image[:, :100]) is None


def test_no_input_after_focus_loss_or_black_frame(monkeypatch, viewport):
    win = CloudWindow(160, 90)
    layout = Mock(side_effect=[viewport, None])
    capture = Mock(return_value=None)
    monkeypatch.setattr(win, 'layout', layout)
    monkeypatch.setattr(win, 'capture', capture)
    assert win.input_view() is None
    assert win.input_view() is None
    capture.assert_called_once()
    buttons = SimpleNamespace(window=win, reset=Mock())
    monkeypatch.setattr(win, 'input_view', lambda: None)
    with pytest.raises(RuntimeError):
        MacButtons.require_view(buttons)
    buttons.reset.assert_called_once()


@pytest.fixture
def native_window(monkeypatch):
    """仅替换系统窗口树和屏幕采集，保留内容区计算与前后台校验。"""
    from zzz_od.macos import window

    group = {'AXRole': 'AXGroup', 'frame': Rect(100, 80, 1060, 680)}
    focused = {'AXChildren': [group], 'frame': Rect(100, 40, 1060, 680)}
    root = {'AXFrontmost': True, 'AXFocusedWindow': focused, 'AXWindows': [focused]}
    app = SimpleNamespace(processIdentifier=lambda: 11)
    monkeypatch.setattr(window, '_application', lambda: app)
    monkeypatch.setattr(window.ax, 'AXUIElementCreateApplication', lambda _: root)
    monkeypatch.setattr(window.ax, 'AXUIElementSetMessagingTimeout', lambda *_: None)
    monkeypatch.setattr(window, '_attr', dict.get)
    monkeypatch.setattr(window, '_frame', lambda element: element['frame'])
    windows = [{
        'kCGWindowOwnerPID': 11, 'kCGWindowLayer': 0, 'kCGWindowNumber': 37,
        'kCGWindowBounds': {'X': 100, 'Y': 40, 'Width': 960, 'Height': 640},
    }]
    monkeypatch.setattr(window.cg, 'CGWindowListCopyWindowInfo', lambda *_: windows)
    win = CloudWindow(160, 90)
    image = np.full((90, 160, 3), 128, np.uint8)
    monkeypatch.setattr(win, '_capture_png', Mock(return_value=image))
    return win, focused, windows


def test_only_matching_quartz_window_allows_input(native_window):
    win, _, windows = native_window
    game = windows.pop()
    # 台前调度缩略图仍可能沿用游戏窗口号，其他进程或浮层也可能与游戏同尺寸。
    windows.extend([
        {**game, 'kCGWindowBounds': {'X': 0, 'Y': 0, 'Width': 240, 'Height': 160}},
        {**game, 'kCGWindowOwnerPID': 99, 'kCGWindowNumber': 38},
        {**game, 'kCGWindowLayer': 1, 'kCGWindowNumber': 39},
    ])
    assert win.input_view() is None
    assert win.capture() is None
    win._capture_png.assert_not_called()

    windows.append(game)
    view = win.input_view()
    assert view.content == Rect(100, 110, 1060, 650)
    win._capture_png.assert_called_once_with(view, 37)


def test_movement_during_capture_invalidates_previous_frame(monkeypatch, native_window):
    win, focused, _ = native_window
    monkeypatch.setattr('zzz_od.macos.window.time', SimpleNamespace(monotonic=lambda: 1.0))
    assert win.capture() is not None
    original = focused['frame']

    def move_window(view, wid):
        focused['frame'] = Rect(100, 41, 1060, 681)
        return win._capture_png.return_value

    win._capture_png.side_effect = move_window
    assert win.capture() is None
    # 即使窗口立即回到原位，也不能凭移动前的缓存帧继续输入。
    focused['frame'] = original
    win._capture_png.side_effect = None
    win._capture_png.return_value = None
    assert win.input_view() is None


@pytest.mark.parametrize('needs_activation', [False, True])
def test_task_activates_only_when_game_view_needs_focus(monkeypatch, viewport, needs_activation):
    from zzz_od.macos import window

    win = CloudWindow(160, 90)
    layouts = [None, None, viewport] if needs_activation else [viewport, viewport]
    layout = Mock(side_effect=layouts)
    monkeypatch.setattr(win, 'layout', layout)
    cloud_app = Mock()
    cloud_app.processIdentifier.return_value = 37
    monkeypatch.setattr(window, '_application', lambda: cloud_app)
    monkeypatch.setattr(window, 'cloud_client_url', lambda: 'installed')
    monkeypatch.setattr(window.ax, 'AXUIElementCreateApplication', lambda _: 'cloud-app')
    monkeypatch.setattr(window, '_attr', lambda _, name: 'cloud-window' if name == 'AXMainWindow' else None)
    raise_window = Mock()
    monkeypatch.setattr(window.ax, 'AXUIElementPerformAction', raise_window)
    launch = Mock()
    monkeypatch.setattr(window.subprocess, 'run', launch)
    monkeypatch.setattr(window.time, 'sleep', lambda _: None)

    assert win.active()
    assert all(c.kwargs == {'foreground': True} for c in layout.call_args_list)
    if needs_activation:
        launch.assert_called_once_with(['/usr/bin/open', '-b', window.BUNDLE_ID], check=True, timeout=10)
        cloud_app.unhide.assert_called_once_with()
        cloud_app.activateWithOptions_.assert_called_once_with(window.AppKit.NSApplicationActivateIgnoringOtherApps)
        raise_window.assert_called_once_with('cloud-window', 'AXRaise')
    else:
        launch.assert_not_called()
        raise_window.assert_not_called()


@pytest.mark.parametrize(
    ('launcher_in_front', 'window_exists', 'expected'),
    [(True, True, True), (False, True, False), (True, False, False)],
)
def test_entry_only_restores_an_existing_window_from_its_launcher(
    monkeypatch, viewport, launcher_in_front, window_exists, expected,
):
    from zzz_od.macos import window

    win = CloudWindow(160, 90)
    launcher_refs = Mock(return_value='launcher')
    monkeypatch.setattr(window.ax, 'AXUIElementCreateApplication', launcher_refs)
    probe = Mock(return_value=launcher_in_front)
    monkeypatch.setattr(window, '_attr', probe)
    monkeypatch.setattr(win, 'layout', lambda: viewport if window_exists else None)
    open_window = Mock()
    monkeypatch.setattr(win, 'open', open_window)

    assert win.recover_entry_focus() is expected
    launcher_refs.assert_called_once_with(window.os.getpid())
    probe.assert_called_once_with('launcher', 'AXFrontmost')
    assert open_window.called is expected


@pytest.mark.parametrize('focused_role', ['AXMenu', 'AXMenuItem', 'AXMenuBarItem'])
def test_game_menu_cannot_receive_character_input(monkeypatch, focused_role):
    from zzz_od.macos import window

    monkeypatch.setattr(window, '_application', lambda: SimpleNamespace(processIdentifier=lambda: 37))
    monkeypatch.setattr(window.ax, 'AXUIElementCreateApplication', lambda _: 'app')
    monkeypatch.setattr(window.ax, 'AXUIElementSetMessagingTimeout', lambda *_: None)
    attrs = {('app', 'AXFrontmost'): True, ('app', 'AXFocusedUIElement'): 'menu',
             ('menu', 'AXRole'): focused_role}
    monkeypatch.setattr(window, '_attr', lambda e, name: attrs[e, name])
    assert CloudWindow(160, 90).input_view() is None


def test_missing_application_reports_installation_before_launch(monkeypatch):
    from zzz_od.macos import window

    win = CloudWindow(160, 90)
    monkeypatch.setattr(win, 'layout', Mock(return_value=None))
    monkeypatch.setattr(window, 'cloud_client_url', lambda: None)
    launch = Mock()
    monkeypatch.setattr(window.subprocess, 'run', launch)
    with pytest.raises(FileNotFoundError, match='未找到已安装的云·绝区零客户端'):
        win.open()
    launch.assert_not_called()


def test_activation_timeout_is_a_failed_start(monkeypatch):
    from zzz_od.macos import window

    win = CloudWindow(160, 90)
    monkeypatch.setattr(window, '_application', Mock(return_value=object()))
    monkeypatch.setattr(win, 'open', Mock(side_effect=window.subprocess.TimeoutExpired('open', 10)))
    assert not win.active()


def test_lossless_window_capture_has_bounded_wait(monkeypatch):
    view = Viewport(22, Rect(0, 0, 16, 9), Rect(0, 0, 16, 9), 16, 9)
    rgb = np.arange(16 * 9 * 3, dtype=np.uint8).reshape(9, 16, 3)

    def capture(command, **kwargs):
        assert command[command.index('-l') + 1] == '37'
        assert command[command.index('-t') + 1] == 'png'
        assert 0 < kwargs['timeout'] <= 2
        Image.fromarray(rgb).save(command[-1])

    monkeypatch.setattr('zzz_od.macos.window.subprocess.run', capture)
    np.testing.assert_array_equal(CloudWindow._capture_png(view, 37), rgb)
