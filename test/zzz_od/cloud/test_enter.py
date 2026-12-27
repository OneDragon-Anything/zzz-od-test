"""云大厅和游戏使用同一 Operation，截图脚本不接触本机窗口。"""

from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image
from test.harness.fixture_controller import (
    FixtureController,
    WatchdogOperationMixin,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_loader import ScreenContext
from zzz_od.cloud import session
from zzz_od.cloud.client import configure_cloud_client
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.enter_game.enter_game import EnterGame
from zzz_od.operation.enter_game.open_game import OpenGame
from zzz_od.operation.enter_game.switch_account import SwitchAccount


class _Enter(WatchdogOperationMixin, EnterGame):
    pass


@pytest.fixture
def cloud(test_context, monkeypatch):
    ctrl = FixtureController(test_context)
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(test_context, 'screen_loader', test_context.screen_loader)
    monkeypatch.setattr(test_context, 'cv_service', test_context.cv_service)
    # FixtureController 的脚本画面由 screenshot() 推进；设备层取帧也应读取同一阶段。
    monkeypatch.setattr(ctrl, 'get_screenshot', lambda: ctrl.screenshot()[1])
    monkeypatch.setattr(ctrl, 'cloud_window', ctrl.game_win, raising=False)
    configure_cloud_client(test_context, ctrl)
    return test_context, ctrl


def test_cloud_compendium_matches_only_selected_tab(cloud):
    ctx, _ = cloud
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    area = ctx.screen_loader.get_area('快捷手册', 'TAB列表').rect
    with Image.open(Path(__file__).with_name('compendium_daily.webp')) as strip:
        frame[area.y1 : area.y2, area.x1 : area.x2] = strip
    matches = [
        tab
        for tab in ('目标', '日常', '训练', '作战', '战术')
        if screen_utils.is_target_screen(ctx, frame, f'快捷手册-{tab}')
    ]
    assert matches == ['日常']


@pytest.mark.parametrize(
    'filename,page,marker',
    [
        ('session_support.webp', '云绝区零-代理人加入队伍', '加入队伍'),
        ('session_result.webp', '云绝区零-式舆挑战结果', '挑战结果'),
        ('session_preparation.webp', '云绝区零-式舆防线准备', '挑战目标'),
    ],
)
def test_session_resumes_only_on_known_ingame_panels(cloud, filename, page, marker):
    ctx, _ = cloud
    with Image.open(Path(__file__).with_name(filename)) as im:
        frame = np.array(im.convert('RGB'))
    assert session.session_screen(ctx, frame) == page
    area = ctx.screen_loader.get_area(page, marker).rect
    other_frame = frame.copy()
    other_frame[area.y1 : area.y2, area.x1 : area.x2] = 0
    assert not screen_utils.is_target_screen(ctx, other_frame, page)


def test_running_battle_is_an_open_session(cloud):
    ctx, ctrl = cloud
    image = ctx.load_screen('战斗画面', '精英')
    assert session.session_screen(ctx, image) == '战斗画面'
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = image
    result = op.check_screen()
    assert result.result == OperationRoundResultEnum.SUCCESS
    assert result.status == '战斗画面'
    assert not ctrl.recorded_clicks


def test_hollow_grid_can_resume_without_logging_in(cloud):
    ctx, _ = cloud
    image = np.zeros((1080, 1920, 3), np.uint8)
    area = ctx.screen_loader.get_area('零号空洞-事件', '背包')
    with Image.open(Path(__file__).with_name('hollow_bag.webp')) as strip:
        image[area.y1 : area.y2, area.x1 : area.x2] = strip
    assert session.session_screen(ctx, image) == '零号空洞-事件'


def test_cloud_hunt_starts_battle_only_with_boss_gauge(cloud):
    ctx, _ = cloud
    image = np.zeros((1080, 1920, 3), np.uint8)
    area = ctx.screen_loader.get_area('恶名狩猎', '标识-BOSS血条')
    with Image.open(Path(__file__).with_name('notorious_boss_gauge.webp')) as strip:
        image[area.y1 : area.y2, area.x1 : area.x2] = strip
    assert (
        screen_utils.find_area_in_screen(ctx, image, area)
        == screen_utils.FindAreaResultEnum.TRUE
    )
    for other in [
        ctx.load_screen('大世界', '普通'),
        ctx.load_screen('战斗画面', '默认'),
    ]:
        assert (
            screen_utils.find_area_in_screen(ctx, other, area)
            == screen_utils.FindAreaResultEnum.FALSE
        )


def test_cloud_matching_keeps_shared_screen_data(cloud):
    ctx, _ = cloud
    original = ScreenContext()
    original.reload()
    for page in ('恶名狩猎', '快捷手册-日常', '迷失之地-入口-周期'):
        assert (
            ctx.screen_loader.get_screen(page).to_dict()
            == original.get_screen(page).to_dict()
        )


def test_return_from_battle_defeat(cloud):
    ctx, ctrl = cloud
    ctrl.set_phases(
        [
            {
                'frame': ('迷失之地-战斗失败', '撤退'),
                'exit': ('on_click_in', '迷失之地-战斗失败', '按钮-撤退'),
            },
            {'frame': ('大世界', '普通')},
        ]
    )
    op = BackToNormalWorld(ctx)
    enter_running_state(ctx)
    try:
        with fast_sleep(op):
            result = op.execute()
    finally:
        reset_running_state(ctx, op)
    assert result.success and result.status == '大世界-普通'
    assert len(ctrl.recorded_clicks) == 1
    assert ctrl.click_hit_area('迷失之地-战斗失败', '按钮-撤退')


def test_cloud_periodic_entry_can_switch_to_standard(cloud):
    ctx, _ = cloud
    image = np.zeros((1080, 1920, 3), np.uint8)
    area = ctx.screen_loader.get_area('迷失之地-入口-周期', '按钮-常规')
    with Image.open(Path(__file__).with_name('lost_void_standard_tab.webp')) as strip:
        image[area.y1 : area.y2, area.x1 : area.x2] = strip
    assert (
        screen_utils.find_area_in_screen(ctx, image, area)
        == screen_utils.FindAreaResultEnum.TRUE
    )


@pytest.mark.parametrize(
    'steps',
    [
        [
            (session.IDLE, '普通', '退出游戏'),
            (session.HOME, '普通', '开始游戏'),
            ('打开游戏', 'ready', '点击进入游戏'),
        ],
        [
            (session.DAILY_GIFT, '普通', '关闭赠送提示'),
            (session.HOME, '普通', '开始游戏'),
            ('打开游戏', 'ready', '点击进入游戏'),
            (session.MONTHLY, '普通', '今日到账'),
        ],
        [('菜单', '菜单', '返回')],
        [('地图', '区域选择', '左上角返回')],
        [('快捷手册-日常', '默认', '按钮-关闭')],
        [],
    ],
    ids=[
        'reconnect',
        'first-login-today',
        'menu',
        'map',
        'compendium',
        'already-in-world',
    ],
)
def test_enter_reaches_world(cloud, steps):
    ctx, ctrl = cloud
    phases = [
        {'frame': (page, frame), 'exit': ('on_click_in', page, button)}
        for page, frame, button in steps
    ]
    ctrl.set_phases([*phases, {'frame': ('大世界', '普通')}])
    op = _Enter(ctx)
    op._init_watchdog()
    enter_running_state(ctx)
    try:
        with fast_sleep(op):
            result = op.execute()
    finally:
        reset_running_state(ctx, op)
    assert result.success and result.status == '大世界-普通'
    assert len(ctrl.recorded_clicks) == len(steps)
    assert all(ctrl.click_hit_area(page, button) for page, _, button in steps)


def test_entry_retries_rejected_click_on_new_page_only(cloud, monkeypatch):
    """首页点击成功后，赠送弹窗首次失焦，恢复后应只成功关闭一次。"""
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    click = Mock(side_effect=[True, False, True])
    monkeypatch.setattr(ctrl, 'click', click)
    with fast_sleep(op):
        op.last_screenshot = ctx.load_screen(session.HOME, '普通')
        assert op.check_screen().status == '开始游戏'
        op.last_screenshot = ctx.load_screen(session.DAILY_GIFT, '普通')
        assert op.check_screen().status == '点击失败 关闭赠送提示'
        assert op.check_screen().status == '关闭赠送提示'
        assert op.check_screen().status == '等待云客户端切换画面'
    assert click.call_count == 3


def test_stalled_lobby_retries_with_a_grace_period_and_a_limit(cloud, monkeypatch):
    """系统接收了点击，但客户端仍停在大厅。期间不能连点或无限点击。"""
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = ctx.load_screen(session.HOME, '普通')
    monkeypatch.setattr(EnterGame, 'operation_usage_time', property(lambda self: elapsed))
    with fast_sleep(op):
        for elapsed, clicks in [(0, 1), (2, 1), (6, 2), (8, 2), (12, 3), (20, 3)]:
            op.check_screen()
            assert len(ctrl.recorded_clicks) == clicks, f'入场后 {elapsed} 秒'
        op.last_screenshot = ctx.load_screen(session.DAILY_GIFT, '普通')
        assert op.check_screen().status == '关闭赠送提示'
    assert len(ctrl.recorded_clicks) == 4


@pytest.mark.parametrize('page', list(session.ENTRY_ACTIONS))
def test_client_pages_are_distinct(cloud, page):
    ctx, _ = cloud
    image = ctx.load_screen(page, '普通')
    assert screen_utils.is_target_screen(ctx, image, page)
    for other in session.ENTRY_ACTIONS.keys() - {page}:
        assert not screen_utils.is_target_screen(ctx, image, other)
    assert not screen_utils.is_target_screen(
        ctx, ctx.load_screen('大世界', '普通'), page
    )


@pytest.mark.parametrize('forced', [False, True])
def test_unknown_or_forced_login_sends_no_input(cloud, forced):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.force_login = forced
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    op.round_by_find_and_click_area = Mock(side_effect=AssertionError('未知画面不应尝试点击通用按钮'))
    with fast_sleep(op):
        result = op.check_screen()
    expected = (
        OperationRoundResultEnum.FAIL if forced else OperationRoundResultEnum.RETRY
    )
    assert result.result == expected
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


@pytest.mark.parametrize(
    'frame',
    ['扫码登录', '扫码成功', '验证码登录', '账号密码登录', '账号确认', '账号确认-下拉'],
)
def test_explicit_login_is_rejected_before_input(cloud, monkeypatch, frame):
    ctx, ctrl = cloud
    image = ctx.load_screen('打开游戏', frame)
    monkeypatch.setattr(ctrl, 'get_screenshot', lambda: image)
    assert not ctrl.cloud_session.is_ready()
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = image
    result = op.check_screen()
    assert result.is_fail and result.status == session.LOGIN_REQUIRED
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


@pytest.mark.parametrize('frame', ['登录服务器中', '登录成功'])
def test_login_transition_waits_without_requesting_manual_login(cloud, frame):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = ctx.load_screen('打开游戏', frame)
    with fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.WAIT
    assert result.status != session.LOGIN_REQUIRED
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


@pytest.mark.parametrize(
    ('text', 'page'),
    [('请先登录', session.LOGIN_REQUIRED), ('正在排队', session.QUEUE), ('登录', None)],
)
def test_login_and_queue_require_explicit_evidence(cloud, monkeypatch, text, page):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    # 弹窗背后仍可见“开始游戏”。
    monkeypatch.setattr(screen_utils, 'get_match_screen_name', Mock(return_value=session.HOME))
    monkeypatch.setattr(ctx.ocr_service, 'get_ocr_result_list', Mock(return_value=[Mock(data=text)]))
    with fast_sleep(op):
        result = op.check_screen()
    if page == session.QUEUE:
        assert result.result == OperationRoundResultEnum.WAIT and result.status == page
    elif page == session.LOGIN_REQUIRED:
        assert result.is_fail and result.status == page
    else:
        assert result.result in (OperationRoundResultEnum.RETRY, OperationRoundResultEnum.WAIT)
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


def test_queue_times_out_without_clicking_through_lobby(cloud, monkeypatch):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op.last_screenshot = ctx.load_screen(session.HOME, '普通')
    monkeypatch.setattr(ctx.ocr_service, 'get_ocr_result_list', Mock(return_value=[Mock(data='正在排队')]))
    elapsed = 300
    monkeypatch.setattr(EnterGame, 'operation_usage_time', property(lambda self: elapsed))
    with fast_sleep(op):
        waiting = op.check_screen()
        assert waiting.result == OperationRoundResultEnum.WAIT and waiting.status == session.QUEUE
        elapsed = 301
        result = op.check_screen()
    assert result.is_fail and '入场超时' in result.status
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


def test_partial_title_match_cannot_submit_login(cloud):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    op.check_enter_click_status_text = Mock(return_value=('点击进入游戏', [Mock(data='进入游戏')]))
    op.round_by_find_and_click_area = Mock(side_effect=AssertionError('不能提交登录表单'))
    with fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


@pytest.mark.parametrize('recovered', [False, True])
def test_entry_waits_for_fresh_frame_after_launcher_recovers_focus(cloud, monkeypatch, recovered):
    ctx, ctrl = cloud
    op = EnterGame(ctx)
    op._init_before_execute()
    op.last_screenshot = None
    monkeypatch.setattr(ctrl.game_win, 'recover_entry_focus', lambda: recovered, raising=False)
    with fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert result.status == ('切回云客户端，等待窗口画面' if recovered else '云游戏窗口不可见或没有有效画面')
    assert not ctrl.recorded_clicks and not ctrl.recorded_inputs


@pytest.mark.parametrize('ready_on', [1, 3, None], ids=['immediate', 'delayed', 'never'])
def test_cloud_open_uses_window_and_skips_native_hdr(cloud, monkeypatch, ready_on):
    ctx, controller = cloud
    open_window = Mock()
    monkeypatch.setattr(controller.game_win, 'open', open_window, raising=False)
    monkeypatch.setattr(controller, 'init_game_win', Mock(), raising=False)
    monkeypatch.setattr(
        FixtureController, 'is_game_window_ready',
        property(lambda self: ready_on is not None and self.init_game_win.call_count >= ready_on),
    )
    monkeypatch.setattr(controller, 'active_window', Mock())
    disable_hdr = Mock()
    enable_hdr = Mock()
    monkeypatch.setattr('zzz_od.operation.enter_game.open_game.DisableAutoHDR', disable_hdr)
    monkeypatch.setattr('zzz_od.operation.enter_game.open_game.EnableAutoHDR', enable_hdr)
    op = OpenGame(ctx)
    enter_running_state(ctx)
    try:
        with fast_sleep(op):
            result = op.execute()
    finally:
        reset_running_state(ctx, op)
    open_window.assert_called_once_with()
    if ready_on is None:
        assert not result.success and '等待云客户端窗口' in result.status
        assert controller.init_game_win.call_count > 1
        controller.active_window.assert_not_called()
    else:
        assert result.success and controller.init_game_win.call_count == ready_on
        controller.active_window.assert_called_once_with()
    disable_hdr.assert_not_called()
    enable_hdr.assert_not_called()


def test_cloud_switch_refuses_before_menu_or_login(cloud):
    ctx, controller = cloud
    op = SwitchAccount(ctx)
    assert not op.need_check_game_win
    result = op.open_menu()
    assert result.is_fail and result.status == '云客户端仅支持当前已登录账号'
    assert not controller.recorded_clicks and not controller.recorded_inputs


@pytest.mark.parametrize('failure', [OSError('路径不存在'), RuntimeError('发现同名窗口')])
def test_cloud_open_reports_device_error_to_task(cloud, monkeypatch, failure):
    ctx, ctrl = cloud
    monkeypatch.setattr(ctrl.game_win, 'open', Mock(side_effect=failure), raising=False)
    op = OpenGame(ctx)
    result = op.open_game()
    assert result.is_fail
    assert str(failure) in result.status
