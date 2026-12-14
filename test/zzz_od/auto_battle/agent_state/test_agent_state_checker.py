from unittest.mock import Mock

import numpy as np

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.auto_battle.agent_state.agent_state_checker import check_length_by_foreground_gray
from zzz_od.game_data.agent import AgentStateCheckWay, AgentStateDef


def test_foreground_gray_distinguishes_missing_columns_from_empty_bar() -> None:
    """分隔色占满整条时跳过该帧，有效列全是背景时才报空条。"""
    ctx = Mock()
    template = ctx.template_loader.get_template.return_value
    template.get_template_rect_by_point.return_value = Rect(0, 0, 5, 1)
    state = AgentStateDef(
        state_name="测试状态条",
        check_way=AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
        template_id="test_bar",
        lower_color=200,
        upper_color=255,
        split_color_range=[90, 110],
        max_length=120,
    )

    def read(columns: list[int]) -> int:
        screen = np.repeat(np.array(columns, dtype=np.uint8)[None, :, None], 3, axis=2)
        return check_length_by_foreground_gray(ctx, screen, state)

    assert read([100, 100, 100, 100, 100]) == -1
    assert read([0, 0, 100, 0, 0]) == 0
    assert read([255, 255, 100, 0, 0]) == 60
