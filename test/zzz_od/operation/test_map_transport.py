"""MapTransport 地图传送 op 测试(用实拍 fixture)。

覆盖 MapTransport 节点(`src/zzz_od/operation/map_transport.py`):
- ``choose_tp``(选传送点):澄辉坪传送点列表 → OCR 找随便观点 → click。
- ``click_tp``(传送确认弹窗):点 ``地图/确认`` area → success。

fixture(`screens/地图/`):选传送点 / 传送确认弹窗(2026-07-15 实拍,网格/列表传送视图,`map.yml`)。

未覆盖:
- ``choose_area``:选区域(OCR 找区域名 + drag 地图翻页),需默认态 fixture + drag 逻辑复杂。
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test.conftest import TestContext

from one_dragon.base.geometry.point import Point
from one_dragon.base.screen.screen_loader import ScreenContext
from zzz_od.cloud.screens import CloudScreenContext
from zzz_od.operation.map_transport import MapTransport


class TestMapTransport:
    """地图传送 op 测试。"""

    def _make_op(self, test_context: TestContext, state: str) -> MapTransport:
        test_context.mock_screen('地图', state)
        op = MapTransport(test_context, '澄辉坪', '随便观')
        op.screenshot()
        return op

    def test_choose_tp(self, test_context: TestContext) -> None:
        """选传送点列表(澄辉坪,有「随便观」)→ choose_tp OCR 找并点 → success。

        ``choose_tp`` 在传送点列表 OCR 找 ``tp_name``(随便观),命中则 click。
        """
        op = self._make_op(test_context, '选传送点')
        result = op.choose_tp()
        assert result.is_success, '应找到「随便观」传送点并点击'

    def test_click_tp(self, test_context: TestContext) -> None:
        """传送确认弹窗 → click_tp 点 ``地图/确认`` area → success。

        ``click_tp`` = ``round_by_find_and_click_area('地图', '确认')``,点确认 area(@1024,600-1232,708)。
        """
        op = self._make_op(test_context, '传送确认弹窗')
        result = op.click_tp()
        assert result.is_success, '应点 地图/确认 area'


def test_cloud_map_click_calibration_preserves_original_screen():
    loader = ScreenContext()
    loader.reload()
    original = loader.get_area('地图', '主区域名称')
    original_data = original.to_dict()
    mark = Point(1842, 606)
    assert original.matched_click_point(mark) is mark

    cloud_loader = CloudScreenContext()
    cloud_loader.reload()
    calibrated = cloud_loader.get_area('地图', '主区域名称')
    assert calibrated.to_dict() == original_data
    for mark, expected in [
        (Point(5, 92), (320, 230)),
        (Point(1431, 516), (1600, 510)),
        (Point(1842, 606), (1600, 510)),
        (Point(1820, 881), (1600, 790)),
    ]:
        assert calibrated.matched_click_point(mark).tuple() == expected


@pytest.mark.parametrize('click_result', [False, None, True])
def test_map_search_advances_only_after_click(test_context, monkeypatch, click_result):
    op = MapTransport(test_context, '澄辉坪', '随便观')
    mark = Point(1431, 516)
    monkeypatch.setattr(test_context.ocr_service, 'get_ocr_result_list',
                        Mock(return_value=[SimpleNamespace(data='澄辉坪', center=mark)]))
    click = Mock(return_value=click_result)
    monkeypatch.setattr(test_context.controller, 'click', click)
    result = op.choose_area()
    click.assert_called_once_with(mark)
    assert result.is_success is (click_result is not False)
    assert op._area_search_started is (click_result is False)
