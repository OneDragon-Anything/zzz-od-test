"""迷失之地导航在同一轮里多次读取真实控制器截图。"""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.operation.operation_node import OperationNode
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.hollow_zero.lost_void.context.lost_void_context import (
    LostVoidContext,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation import lost_void_move_by_det
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import (
    LostVoidMoveByDet,
)


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS 云窗口截图控制器')
def test_lost_void_battle_probe_retries_on_lost_frame_then_resumes(monkeypatch):
    from zzz_od.macos.controller import MacController

    controller = object.__new__(MacController)
    ControllerBase.__init__(controller)
    frame = np.ones((2, 3, 3), dtype=np.uint8)
    recovered = np.full_like(frame, 17)
    capture = Mock(side_effect=[frame, frame, None, recovered, recovered, recovered])
    controller.game_win = SimpleNamespace(capture=capture, is_win_valid=False)
    controller.btn_controller = Mock()
    controller.stop_moving_forward = Mock()
    ctx = SimpleNamespace(controller=controller)
    ctx.lost_void = LostVoidContext(ctx)
    # 原始故障在无目标节点的第三次截图：此处模拟图像识别的 ndarray 契约。
    recognize = Mock(side_effect=lambda image, _: image.shape == recovered.shape)
    monkeypatch.setattr(ctx.lost_void, 'check_battle_encounter', recognize)
    op = LostVoidMoveByDet(ctx, LostVoidRegionType.ENTRY, '0000-感叹号')
    op._current_node = OperationNode('无目标处理', LostVoidMoveByDet.handle_no_target)
    monkeypatch.setattr(lost_void_move_by_det.time, 'sleep', lambda _: None)
    monkeypatch.setattr(op, '_after_round_wait', lambda **_: None)

    missing = op._execute_one_round()

    assert missing.result == OperationRoundResultEnum.RETRY
    assert missing.status == '未取得有效的游戏画面'
    assert op.last_screenshot is None
    recognize.assert_not_called()

    resumed = op._execute_one_round()

    assert resumed.is_success and resumed.status == LostVoidMoveByDet.STATUS_IN_BATTLE
    assert op.last_screenshot is recovered
    recognize.assert_called_once()
    assert recognize.call_args.args[0] is recovered
    assert capture.call_count == 6
