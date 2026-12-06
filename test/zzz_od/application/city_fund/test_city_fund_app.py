"""CityFundApp 丽都城募测试。

覆盖:
- ``parse_remaining_seconds``:「本期剩余」文本解析(天 / 小时 / 分钟 / 组合 / 无法识别)。
- ``click_fund``:菜单点丽都城募 tab(命中 / 菜单里没有入口)。
- ``check_period_gap``:找不到丽都城募时判断空档期(空档期跳过 / 非空档期保持原失败状态 / 没有记录)。
- ``check_remaining_time``:读「本期剩余」并记录本期结束时间(命中 / 读不到)。
- ``click_task_claim``:成长任务 tab 点「任务-全部领取」。

未覆盖(留标记):
- ``open_menu``(GotoMenu):多画面导航。
- ``click_task``:依赖「开启丽都城募 / 按钮-确认 / 成长任务」多分支(条件态)。
- ``click_level`` / ``click_level_claim``:等级回馈 tab,等级-全部领取需等级达条件。
- ``back_to_world``:BackToNormalWorld。
- 空档期菜单的真实截图:要等版本末期才能采,现在用 `菜单.webp` 涂掉入口代替。

fixture(`screens/丽都城募/`):`默认.webp`、`成长任务.webp`;(`screens/菜单/`):`菜单.webp`。
"""
import time

import cv2
import pytest
from cv2.typing import MatLike
from test.conftest import TestContext

from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.city_fund.city_fund_app import (
    CityFundApp,
    parse_remaining_seconds,
)

_DAY = 24 * 3600

# 菜单截图里底部「丽都城募」文字的位置(略放大),用来构造空档期没有入口的菜单
_MENU_FUND_TEXT_RECT = (1435, 1020, 1530, 1060)


def _menu_without_fund(test_context: TestContext) -> MatLike:
    """用背景色涂掉菜单底部的「丽都城募」文字,模拟空档期菜单里没有入口。"""
    screen = test_context.load_screen('菜单', '菜单').copy()
    x1, y1, x2, y2 = _MENU_FUND_TEXT_RECT
    bg_color = tuple(int(c) for c in screen[1040, 1545])  # 「丽都城募」和「调频」之间的背景
    cv2.rectangle(screen, (x1, y1), (x2, y2), bg_color, thickness=-1)
    return screen


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('本期剩余15天', 15 * _DAY),
        ('本期剩余 39 天', 39 * _DAY),
        ('本期剩余5小时', 5 * 3600),
        ('本期剩余30分钟', 30 * 60),
        ('本期剩余1天2小时', _DAY + 2 * 3600),
        ('更多', None),
        ('', None),
    ],
    ids=['天', '带空格', '小时', '分钟', '天加小时', '没有数字', '空文本'],
)
def test_parse_remaining_seconds(text: str, expected: int | None) -> None:
    """「本期剩余」文本 → 剩余秒数。"""
    assert parse_remaining_seconds(text) == expected


class TestCityFundApp:
    """丽都城募 app 测试。"""

    def _make_op(self, test_context: TestContext, screen_name: str, state: str) -> CityFundApp:
        test_context.mock_screen(screen_name, state)
        op = CityFundApp(test_context)
        op.screenshot()
        return op

    def test_click_fund(self, test_context: TestContext) -> None:
        """菜单底部有「丽都城募」→ 点击成功。"""
        op = self._make_op(test_context, '菜单', '菜单')
        result = op.click_fund()
        assert result.is_success, '应识别并点击菜单底部的「丽都城募」'
        assert result.status == '丽都城募'

    def test_click_fund_not_found(self, test_context: TestContext) -> None:
        """空档期菜单里没有「丽都城募」→ 重试,状态「找不到 丽都城募」(重试用完后进入「判断空档期」)。"""
        test_context.add_mock_screenshot(_menu_without_fund(test_context))
        op = CityFundApp(test_context)
        op.screenshot()
        result = op.click_fund()
        assert result.result == OperationRoundResultEnum.RETRY
        assert result.status == '找不到 丽都城募'

    def test_check_period_gap_in_gap(self, test_context: TestContext) -> None:
        """记录的结束时间已过 2 天 → 空档期,跳过(成功,下游进「返回大世界」)。"""
        op = CityFundApp(test_context)
        op.run_record.period_end_time = time.time() - 2 * _DAY
        op._previous_round_result = op.round_fail('找不到 丽都城募')  # 模拟上一节点重试用完
        result = op.check_period_gap()
        assert result.is_success
        assert result.status == CityFundApp.STATUS_PERIOD_GAP

    @pytest.mark.parametrize(
        'end_offset',
        [3 * _DAY, 0.0 - 8 * _DAY, None],
        ids=['离结束还有3天', '结束已超过7天', '没有记录'],
    )
    def test_check_period_gap_not_gap(self, test_context: TestContext, end_offset: float | None) -> None:
        """不在空档期 → 失败,状态和改动前一样是上一节点的「找不到 丽都城募」。"""
        op = CityFundApp(test_context)
        op.run_record.period_end_time = 0 if end_offset is None else time.time() + end_offset
        op._previous_round_result = op.round_fail('找不到 丽都城募')  # 模拟上一节点重试用完
        result = op.check_period_gap()
        assert result.result == OperationRoundResultEnum.FAIL
        assert result.status == '找不到 丽都城募'

    @pytest.mark.parametrize('state', ['默认', '成长任务'])
    def test_check_remaining_time(self, test_context: TestContext, state: str) -> None:
        """丽都城募页面左下角「本期剩余15天」→ 记录结束时间 ≈ 现在 + 15 天。"""
        op = self._make_op(test_context, '丽都城募', state)
        op.run_record.period_end_time = 0
        before = time.time()
        result = op.check_remaining_time()
        assert result.is_success
        assert result.status == '本期剩余15天'
        assert before + 15 * _DAY <= op.run_record.period_end_time <= time.time() + 15 * _DAY

    def test_check_remaining_time_not_found(self, test_context: TestContext) -> None:
        """画面上没有「本期剩余」→ 重试,已有记录不变(重试用完后照常去领奖)。"""
        op = self._make_op(test_context, '菜单', '菜单')
        op.run_record.period_end_time = 123.0
        result = op.check_remaining_time()
        assert result.result == OperationRoundResultEnum.RETRY
        assert result.status.startswith('未识别到剩余时间')
        assert op.run_record.period_end_time == 123.0

    def test_click_task_claim(self, test_context: TestContext) -> None:
        """成长任务 tab → 点「任务-全部领取」。"""
        op = self._make_op(test_context, '丽都城募', '成长任务')
        result = op.click_task_claim()
        assert result.is_success, '应识别并点击「任务-全部领取」'
