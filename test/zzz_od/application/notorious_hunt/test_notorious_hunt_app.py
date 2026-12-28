from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

import numpy as np
from test.harness.fixture_controller import (
    FixtureController,
    WatchdogOperationMixin,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.matcher.match_result import MatchResult
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.utils.i18_utils import gt
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.application.notorious_hunt.notorious_hunt_app import NotoriousHuntApp
from zzz_od.application.notorious_hunt.notorious_hunt_config import NotoriousHuntConfig
from zzz_od.application.notorious_hunt.notorious_hunt_run_record import (
    NotoriousHuntRunRecord,
)
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.restore_charge import RestoreCharge

if TYPE_CHECKING:
    import pytest
    from cv2.typing import MatLike
    from test.conftest import TestContext

    from one_dragon.base.geometry.rectangle import Rect


class _WatchedNotoriousHuntApp(WatchdogOperationMixin, NotoriousHuntApp):
    watchdog_max_rounds: int = 25


def test_exhausted_free_hunt_claims_rewards_with_bad_ocr(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """剩余次数始终误读，补电开启时也应取消弹窗并领完周奖励。"""
    ctx = test_context
    plan = ChargePlanItem(category_name='恶名狩猎', mission_type_name='代理人方案培养')
    config = NotoriousHuntConfig.__new__(NotoriousHuntConfig)
    config.plan_list = [plan]
    config.data = {}
    record = Mock(spec=NotoriousHuntRunRecord, left_times=2)
    charge_config = Mock(is_restore_charge_enabled=True)

    def get_config(app_id: str, instance_idx: int, group_id: str) -> object:
        return charge_config if app_id == charge_plan_const.APP_ID else config

    ctrl = FixtureController(ctx)
    ctrl.set_phases([
        {'frame': ('恶名狩猎', '详情'), 'exit': ('on_click_in', '实战模拟室', '下一步')},
        {'frame': ('恢复电量', '主弹窗'), 'exit': ('on_click_in', '恢复电量', '取消')},
        {'frame': ('恶名狩猎', '详情'), 'exit': ('on_click_in', '菜单', '返回')},
        {'frame': ('恶名狩猎', '列表'), 'exit': ('on_click_in', '恶名狩猎', '奖励入口')},
        {'frame': ('恶名狩猎', '奖励'), 'exit': ('on_click_in', '恶名狩猎', '全部领取')},
        {'frame': ('恶名狩猎', '奖励已领')},
    ])

    # 恢复电量使用存档，其余画面用建档区域模拟识别结果。
    load_screen = ctx.load_screen
    blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
    read_ocr = ctx.ocr_service.get_ocr_result_list
    visible_areas = {
        0: [('恶名狩猎', '按钮-街区'), ('实战模拟室', '下一步')],
        2: [('恶名狩猎', '按钮-街区')],
        3: [('恶名狩猎', '当期剩余奖励次数')],
        4: [('恶名狩猎', '全部领取')],
    }

    def load_frame(screen_name: str, state: str) -> MatLike:
        return load_screen(screen_name, state) if screen_name == '恢复电量' else blank

    def recognize(image: MatLike, rect: Rect, **kwargs: object) -> list[MatchResult]:
        if image is not blank:
            return read_ocr(image=image, rect=rect, **kwargs)
        for screen_name, area_name in visible_areas.get(ctrl.phase_idx, []):
            area = ctx.screen_loader.get_area(screen_name, area_name)
            if rect == area.rect:
                return [MatchResult(1, area.center.x, area.center.y, 0, 0, data=gt(area.text, 'game'))]
        return []

    transport = Mock(return_value=OperationResult(True))
    restore = Mock(return_value=OperationResult(True, RestoreCharge.STATUS_RESTORE_SUCCESS))
    bad_reading = Mock(return_value='61')
    monkeypatch.setattr(ctx, 'controller', ctrl)
    monkeypatch.setattr(ctx, 'load_screen', load_frame)
    monkeypatch.setattr(ctx.ocr_service, 'get_ocr_result_list', recognize)
    monkeypatch.setattr(ctx.ocr, 'run_ocr_single_line', bad_reading)
    monkeypatch.setitem(ctx.__dict__, 'lost_void', Mock())
    monkeypatch.setattr(ctx.run_context, 'get_config', get_config)
    monkeypatch.setattr(ctx.run_context, 'get_run_record', Mock(return_value=record))
    monkeypatch.setattr(ctx.run_context, 'is_app_need_notify', Mock(return_value=False))
    monkeypatch.setattr(TransportByCompendium, 'execute', transport)
    monkeypatch.setattr(BackToNormalWorld, 'execute', Mock(return_value=OperationResult(True)))
    monkeypatch.setattr(RestoreCharge, 'execute', restore)

    app = _WatchedNotoriousHuntApp(ctx)
    enter_running_state(ctx)
    try:
        with fast_sleep(app):
            result = app.execute()
    finally:
        reset_running_state(ctx, app)

    assert result.success
    assert record.left_times == 0
    assert plan.run_times == 0
    assert ctrl.phase_idx == 5
    assert bad_reading.call_count > 1
    transport.assert_called_once()
    restore.assert_not_called()
