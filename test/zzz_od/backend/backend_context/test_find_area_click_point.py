"""_find_area_click_point 的单元测试（ZzzBackendContext 直调；goto_screen 用它定位出口区域的可点击点）。

搭景与 mock 面见 screen_scene.py。OCR 与模板匹配走 ctx 上的 MagicMock（ocr_service / tm），喂一张
预置 ndarray。
"""

from unittest.mock import MagicMock

import numpy as np
import pytest
from screen_scene import make_screen

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.base.screen.screen_area import ScreenArea, ScreenAreaType
from zzz_od.backend.backend_context import ZzzBackendContext

_TEXT_AREA = ScreenArea(area_name='标题', area_type=ScreenAreaType.TEXT,
                        pc_rect=Rect(100, 100, 500, 200), text='邮件')
_TEMPLATE_AREA = ScreenArea(area_name='图标', area_type=ScreenAreaType.TEMPLATE,
                            pc_rect=Rect(100, 200, 300, 400), template_sub_dir='zzz_od',
                            template_id='icon', template_match_threshold=0.8)
_PLAIN_AREA = ScreenArea(area_name='按钮-邮件', pc_rect=Rect(100, 200, 300, 400))


def _ocr(x: int, y: int, w: int, h: int, data: str) -> OcrMatchResult:
    return OcrMatchResult(c=0.9, x=x, y=y, w=w, h=h, data=data)


_OCR_MISS = _ocr(110, 110, 40, 20, '设置')
"""与目标文本「邮件」没有公共字符，不命中。"""

_OCR_HIT = _ocr(200, 120, 60, 30, '前往邮件')
"""命中的 OCR 结果，中心 (230, 135)。"""

_OCR_HIT_LATER = _ocr(400, 120, 60, 30, '邮件')
"""第二条命中的 OCR 结果，中心 (430, 135)；只该取第一条。"""


def _template_match(max_result: MatchResult | None) -> MatchResultList:
    """模板匹配结果；max 为 None 表示未命中。"""
    result_list = MatchResultList()
    result_list.max = max_result
    return result_list


@pytest.mark.parametrize(
    ('area', 'ocr_results', 'template_match', 'expected'),
    [
        (_TEXT_AREA, [_OCR_MISS, _OCR_HIT, _OCR_HIT_LATER], None, (230, 135)),
        (_TEXT_AREA, [_OCR_MISS], None, None),
        # 命中中心在裁剪图内是 (15, 12)，加区域左上角 (100, 200) 换算回画面坐标
        (_TEMPLATE_AREA, [], _template_match(MatchResult(0.9, 5, 7, 20, 10)), (115, 212)),
        (_TEMPLATE_AREA, [], _template_match(None), None),
        (_PLAIN_AREA, [], None, (200, 300)),
    ],
    ids=['文本-命中', '文本-未命中', '模板-命中', '模板-未命中', '纯坐标'],
)
def test_find_area_click_point(
    area: ScreenArea, ocr_results: list[OcrMatchResult],
    template_match: MatchResultList | None, expected: tuple[int, int] | None,
) -> None:
    """按区域类型定位可点击点：文本取首个命中的 OCR 结果中心，模板取命中中心加区域偏移，纯坐标取区域中心。"""
    ctx = MagicMock(name='ZContext')
    ctx.ocr_service.get_ocr_result_list.return_value = ocr_results
    ctx.tm.crop_and_match_template.return_value = template_match
    frame = np.zeros((4, 4, 3), dtype=np.uint8)

    point = ZzzBackendContext(ctx)._find_area_click_point(frame, make_screen('a', 'A'), area)

    assert (point.tuple() if point is not None else None) == expected
    if area.is_text_area:
        assert ctx.ocr_service.get_ocr_result_list.call_count == 1
        assert ctx.ocr_service.get_ocr_result_list.call_args.kwargs['rect'] == area.rect
    elif area.is_template_area:
        call = ctx.tm.crop_and_match_template.call_args
        assert call.args[0] is frame
        assert call.args[1:] == (area.rect, 'zzz_od', 'icon')
        assert call.kwargs == {'threshold': 0.8}
    else:
        ctx.ocr_service.get_ocr_result_list.assert_not_called()
        ctx.tm.crop_and_match_template.assert_not_called()
