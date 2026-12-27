"""验证云流识别与单个已登录账号的运行前提。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from PIL import Image

from one_dragon.base.config.one_dragon_config import InstanceRun
from zzz_od.application.charge_plan.charge_plan_app import ChargePlanApp
from zzz_od.cloud.screens import CloudCvService
from zzz_od.cloud.session import CloudGameSession


def test_charge_reads_compressed_resource_bar(test_context):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    area = test_context.screen_loader.get_area('快捷手册', '以太电池').rect
    with Image.open(Path(__file__).with_name('compendium_charge.webp')) as strip:
        frame[area.y1 : area.y2, area.x1 : area.x2] = strip
    result = CloudCvService(test_context).run_pipeline('电量检测', frame)
    assert ChargePlanApp._parse_battery_charge_ocr(result.ocr_result) == (
        142,
        2400,
        125,
    )


@pytest.mark.parametrize(
    ('mode', 'indices', 'reject'),
    [
        (InstanceRun.ALL, [2], True),
        (InstanceRun.ALL, [1, 2], True),
        (InstanceRun.CURRENT, [1, 2], False),
        (InstanceRun.ALL, [1], False),
    ],
)
def test_cloud_account_matches_current_instance(mode, indices, reject):
    accounts = SimpleNamespace(
        current_active_instance=SimpleNamespace(idx=1),
        instance_run=mode.value.value,
        instance_list_in_od=[SimpleNamespace(idx=i) for i in indices],
        current_instance_force_login=False,
    )
    ctx = SimpleNamespace(
        game_account_config=SimpleNamespace(game_region='cn'),
        one_dragon_config=accounts,
    )
    if reject:
        with pytest.raises(RuntimeError):
            CloudGameSession(ctx, Mock()).prepare_run()
    else:
        CloudGameSession(ctx, Mock()).prepare_run()


@pytest.mark.parametrize('active', [False, True])
def test_highlight_on_real_cloud_stream(active):
    filename = 'preset_active.png' if active else 'preset_inactive.png'
    with Image.open(Path(__file__).with_name(filename)) as image:
        assert CloudCvService.is_colorful(np.array(image)) is active


@pytest.mark.parametrize(
    ('region', 'force_login', 'message'),
    [('us', False, '仅支持国服'), ('cn', True, '关闭强制重新登录')],
)
def test_invalid_cloud_account_stops_before_driver_start(monkeypatch, region, force_login, message):
    from one_dragon.base.operation.application.application_run_context import (
        ApplicationRunContext,
        RunFinishReason,
    )
    from zzz_od.controller.zzz_pc_controller import PcControllerBase, ZPcController

    driver = object.__new__(ZPcController)
    driver.game_config = Mock()
    driver.sync_game_config = Mock()
    ctx = SimpleNamespace(
        ready_for_application=True,
        controller=driver,
        game_account_config=SimpleNamespace(game_region=region),
        one_dragon_config=SimpleNamespace(
            instance_run=InstanceRun.CURRENT.value.value,
            current_instance_force_login=force_login,
        ),
    )
    ctx.run_context = ApplicationRunContext(ctx)
    ctx.run_context.is_app_registered = Mock(return_value=True)
    driver.cloud_session = CloudGameSession(ctx, Mock())
    start = Mock(return_value=True)
    monkeypatch.setattr(PcControllerBase, 'init_before_context_run', start)
    result = ctx.run_context.run_application('example', 1, 'group')
    assert result.finish_reason == RunFinishReason.NOT_STARTED
    assert ctx.run_context.is_context_stop
    assert message in driver.run_start_error
    driver.sync_game_config.assert_not_called()
    start.assert_not_called()

    ctx.game_account_config.game_region = 'cn'
    ctx.one_dragon_config.current_instance_force_login = False
    assert driver.init_before_context_run()
    start.assert_called_once()
    assert driver.run_start_error is None


@pytest.mark.parametrize('indices', [[2], [1, 2]])
def test_local_start_rejects_cloud_rotation_before_switching(tmp_path, monkeypatch, indices):
    from one_dragon.base.config.game_account_config import GameAccountConfig
    from one_dragon.base.operation.one_dragon_app import OneDragonApp
    from one_dragon.utils import os_utils
    from zzz_od.application.one_dragon_app.zzz_one_dragon_app import ZOneDragonApp

    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    target = GameAccountConfig(2)
    target.client_type = 'cloud'
    app = object.__new__(ZOneDragonApp)
    app.ctx = SimpleNamespace(
        controller=Mock(),
        switch_instance=Mock(),
        one_dragon_config=SimpleNamespace(
            instance_run=InstanceRun.ALL.value.value,
            current_active_instance=SimpleNamespace(idx=1),
            instance_list_in_od=[SimpleNamespace(idx=i) for i in indices],
        ),
    )
    execute = Mock()
    monkeypatch.setattr(OneDragonApp, 'execute', execute)
    result = app.execute()
    assert not result.success and '多账号轮换' in result.status
    execute.assert_not_called()
    app.ctx.switch_instance.assert_not_called()
    app.ctx.controller.close_game.assert_not_called()

    # 只跑当前本地账号、整组均为本地账号都走原先的流程。
    app.ctx.one_dragon_config.instance_run = InstanceRun.CURRENT.value.value
    assert app.execute() is execute.return_value
    app.ctx.one_dragon_config.instance_run = InstanceRun.ALL.value.value
    target.client_type = 'local'
    assert app.execute() is execute.return_value


def test_compressed_badges_exclude_earned_level(test_context):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    with Image.open(Path(__file__).with_name('strategy_badges.webp')) as strip:
        frame[206:358, 2:] = strip
    result = CloudCvService(test_context).run_pipeline('调查战略无等级圈圈', frame)
    centers = []
    for contour in result.contours:
        x, y, w, h = cv2.boundingRect(contour)
        centers.append((x + w // 2, y + h // 2))
    assert len(centers) == 5
    assert all(abs(y - 92) < 5 for _, y in centers)
    assert sorted(x for x, _ in centers) == pytest.approx(
        [88, 434, 780, 1126, 1817], abs=4
    )


def test_ready_is_confirmed_on_new_frame_each_app_and_run(monkeypatch):
    from zzz_od.cloud import session

    ctx = SimpleNamespace(
        game_account_config=SimpleNamespace(game_region='cn'),
        one_dragon_config=SimpleNamespace(
            instance_run=InstanceRun.CURRENT.value.value,
            current_active_instance=None,
            current_instance_force_login=False,
        ),
        controller=Mock(),
        run_context=SimpleNamespace(current_app_id='first'),
    )
    window = Mock()
    cloud = CloudGameSession(ctx, window)
    ctx.controller.get_screenshot.side_effect = [None, 'lobby', 'game', 'lobby', 'game', 'closed', 'game']
    match = Mock(side_effect=[session.HOME, '大世界-普通', session.HOME, '大世界-普通', '打开游戏', '大世界-普通'])
    monkeypatch.setattr(session, 'session_screen', match)
    assert not cloud.is_ready()
    assert not cloud.is_ready()
    assert cloud.is_ready()
    assert cloud.is_ready()
    assert ctx.controller.get_screenshot.call_count == 3
    ctx.run_context.current_app_id = 'second'
    assert not cloud.is_ready()
    assert cloud.is_ready()
    assert cloud.is_ready()
    assert ctx.controller.get_screenshot.call_count == 5
    cloud.prepare_run()
    assert not cloud.is_ready()
    cloud.open()
    window.open.assert_called_once_with()
    assert cloud.is_ready()


def test_pc_instance_switches_between_local_and_cloud_with_same_controller(test_context, monkeypatch):
    from one_dragon.base.config.game_account_config import GameAccountConfig
    from one_dragon.base.config.yaml_operator import YamlOperator
    from one_dragon.base.screen.screen_loader import ScreenContext
    from zzz_od.cloud.client import get_cloud_session
    from zzz_od.cloud.pc import PcCloudWindow
    from zzz_od.cloud.screens import CloudScreenContext
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.controller.zzz_pc_controller import PcControllerBase, ZPcController

    class PcDriver(ZPcController):
        # 不使用宿主 Mac 的内置云窗口，由真实 PC 配置与设备适配器选择窗口。
        cloud_window = None

        def __init__(self):
            self.game_win = Mock()
            self.enable_foreground_mode = Mock()
            self.enable_background_mode = Mock()

        def set_window_title(self, title):
            self.game_win.update_win_title(title)

    ctx = object.__new__(ZContext)
    ctx.__dict__.update(vars(test_context))
    ctx.controller = None
    account = GameAccountConfig.__new__(GameAccountConfig)
    YamlOperator.__init__(account)
    ctx.game_account_config = account
    ctx.game_config = SimpleNamespace(background_mode=True, background_gamepad_type='xbox')
    ctx.one_dragon_config = SimpleNamespace(
        instance_run=InstanceRun.CURRENT.value.value,
        current_active_instance=SimpleNamespace(idx=1),
        current_instance_force_login=False,
    )
    ctx.auto_battle_context = Mock()
    driver = PcDriver()
    ctx.create_pc_controller = lambda: driver
    monkeypatch.setattr(PcControllerBase, 'init_before_context_run', lambda self: True)

    ctx.init_controller()
    assert get_cloud_session(ctx) is None
    assert not driver.retry_on_missing_frame
    ctx.on_switch_instance()
    driver.enable_background_mode.assert_called_once_with('xbox')

    account.update('client_type', 'cloud', save=False)
    ctx.on_switch_instance()
    cloud = get_cloud_session(ctx)
    assert isinstance(cloud, CloudGameSession)
    assert isinstance(cloud.window, PcCloudWindow)
    assert isinstance(ctx.screen_loader, CloudScreenContext)
    assert driver.retry_on_missing_frame
    assert driver.init_before_context_run()
    assert driver.enable_foreground_mode.call_count == 2
    assert ctx.game_config.background_mode
    assert ctx.auto_battle_context.init_screen_area.call_count == 1

    account.update('client_type', 'local', save=False)
    ctx.on_switch_instance()
    assert get_cloud_session(ctx) is None
    assert type(ctx.screen_loader) is ScreenContext
    assert not driver.retry_on_missing_frame
    assert driver.init_before_context_run()
    assert driver.enable_background_mode.call_count == 3
    assert ctx.auto_battle_context.init_screen_area.call_count == 2


@pytest.mark.skipif(sys.platform != 'win32', reason='需要上游 Windows 窗口驱动')
def test_windows_window_loss_keeps_local_error_and_retries_cloud():
    from one_dragon.base.controller.pc_controller_base import PcControllerBase

    driver = SimpleNamespace(is_game_window_ready=False)
    with pytest.raises(RuntimeError, match='窗口未就绪'):
        PcControllerBase.get_screenshot(driver)
    driver.retry_on_missing_frame = True
    assert PcControllerBase.get_screenshot(driver) is None
