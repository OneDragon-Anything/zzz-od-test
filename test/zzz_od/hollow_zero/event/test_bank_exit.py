"""零号银行只允许用明确的离开选项补救漏检。"""
from unittest.mock import DEFAULT, Mock, patch

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import FixtureController, fast_sleep

from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.event.normal_event_handler import NormalEventHandler
from zzz_od.hollow_zero.game_data.hollow_zero_event import HallowZeroEvent
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService


@pytest.fixture
def bank(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> HallowZeroEvent:
    data = HallowZeroDataService()
    data.reload()
    monkeypatch.setattr(test_context.withered_domain, 'data_service', data)
    event = data.get_normal_event_by_name('零号银行')
    assert event is not None
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('零号空洞-事件', '零号银行')}])
    monkeypatch.setattr(test_context, 'controller', ctrl)
    monkeypatch.setattr(test_context.withered_domain, 'force_only_boss', False)
    return event


def _text(*rows: tuple[str, int]) -> dict[str, MatchResultList]:
    """相对于右侧事件区域的识别结果。"""
    results = {}
    for text, y in rows:
        boxes = MatchResultList()
        boxes.append(MatchResult(1, 170, y, 44, 20))
        results[text] = boxes
    return results


def _options(ctrl: FixtureController) -> list[tuple[int, int]]:
    return [(p.x, p.y) for p in ctrl.recorded_clicks if p.y > 400]


@pytest.mark.parametrize('rush', [False, True])
@pytest.mark.parametrize('miss_exit', [False, True])
def test_bank_exit_from_screenshot(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch, bank: HallowZeroEvent, rush: bool, miss_exit: bool,
) -> None:
    """存款置灰，取款和规则可选，实际应点第四行离开。"""
    monkeypatch.setattr(test_context.withered_domain, 'force_only_boss', rush)
    op = NormalEventHandler(test_context, bank)
    op.screenshot()
    assert hollow_event_utils.check_event_at_right(test_context, op.last_screenshot, set()) == '零号银行'
    if miss_exit:
        # 压缩后的截图可能已能认出「离开」。固定首轮漏检，后续仍跑原图 OCR。
        masked = _text(('零号银行', 140), ('取款', 546), ('查看积分福利', 680))
        replay = Mock(wraps=test_context.ocr.run_ocr, side_effect=[masked, DEFAULT])
        monkeypatch.setattr(test_context.ocr, 'run_ocr', replay)
    with fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '离开'
    clicks = _options(test_context.controller)
    assert len(clicks) == 1
    assert 1390 < clicks[0][0] < 1480 and 760 < clicks[0][1] < 810


@pytest.mark.parametrize('last_option', ['取款', '查看积分福利', '翻看长达十多页的银行规则'])
@pytest.mark.parametrize('raw_has_options', [False, True])
def test_bank_does_not_click_last_text(
    test_context: TestContext, bank: HallowZeroEvent, last_option: str, raw_has_options: bool,
) -> None:
    """两轮都没读到离开时不能按最后一个文字点取款或规则，也不能选原图里的灰色存款。"""
    op = NormalEventHandler(test_context, bank)
    op.screenshot()
    masked = _text(('零号银行', 140), (last_option, 660))
    raw = _text(('零号银行', 140), ('存款', 440), (last_option, 660)) if raw_has_options else {}
    with patch.object(test_context.ocr, 'run_ocr', side_effect=[masked, raw]), fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not test_context.controller.recorded_clicks


def test_bank_recheck_needs_title(test_context: TestContext, bank: HallowZeroEvent) -> None:
    """画面已经切换，不能仅凭原图里的离开文字点击。"""
    op = NormalEventHandler(test_context, bank)
    op.screenshot()
    with patch.object(test_context.ocr, 'run_ocr', side_effect=[{}, _text(('离开', 770))]), fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not test_context.controller.recorded_clicks


def test_bank_dialogue_advances_with_blank_click(test_context: TestContext, bank: HallowZeroEvent) -> None:
    """只有对话的过渡帧继续点击空白处，不点对话文字。"""
    op = NormalEventHandler(test_context, bank)
    op.screenshot()
    rows = [_text(('零号银行', 140), ('嗯呢嗯呢', 440)) for _ in range(2)]
    with patch.object(test_context.ocr, 'run_ocr', side_effect=rows), fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '事件文本'
    assert len(test_context.controller.recorded_clicks) == 1
    assert not _options(test_context.controller)


def test_bank_keeps_enabled_deposit(test_context: TestContext, bank: HallowZeroEvent) -> None:
    """正常识别出可用存款时，保留原配置优先顺序。"""
    op = NormalEventHandler(test_context, bank)
    op.screenshot()
    rows = _text(('零号银行', 140), ('存款', 440), ('离开', 770))
    with patch.object(test_context.ocr, 'run_ocr', return_value=rows) as ocr, fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '存款'
    assert _options(test_context.controller) == [(1422, 454)]
    ocr.assert_called_once()


def test_other_event_keeps_bottom_fallback(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch, bank: HallowZeroEvent,
) -> None:
    """其他事件的速刷兜底点击照旧。"""
    monkeypatch.setattr(test_context.withered_domain, 'force_only_boss', True)
    event = HallowZeroEvent('其他事件')
    op = NormalEventHandler(test_context, event)
    op.screenshot()
    rows = _text(('其他事件', 140), ('未配置选项', 660))
    with patch.object(test_context.ocr, 'run_ocr', return_value=rows) as ocr, fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '事件文本'
    assert _options(test_context.controller) == [(1422, 674)]
    ocr.assert_called_once()
