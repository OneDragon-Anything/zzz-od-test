"""纯坐标区域向调用者报告控制器的实际点击结果。"""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_utils import OcrClickResultEnum, find_and_click_area


@pytest.mark.parametrize(
    'clicked,expected',
    [(True, OcrClickResultEnum.OCR_CLICK_SUCCESS), (False, OcrClickResultEnum.OCR_CLICK_FAIL)],
)
def test_coordinate_area_reports_actual_click_result(clicked, expected):
    area = ScreenArea('空白', pc_rect=Rect(1, 1, 5, 5), pc_alt=True)
    click = Mock(return_value=clicked)
    ctx = SimpleNamespace(
        screen_loader=SimpleNamespace(get_area=Mock(return_value=area)),
        controller=SimpleNamespace(click=click),
    )

    result = find_and_click_area(ctx, np.zeros((8, 8, 3), np.uint8), '零号空洞-事件', '空白')

    assert result is expected
    click.assert_called_once()
    assert click.call_args.args[0].tuple() == (3, 3)
    assert click.call_args.kwargs == {'pc_alt': True, 'gamepad_key': None}
