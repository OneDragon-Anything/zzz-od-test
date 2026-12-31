"""善战门入口的短标题可能在整个事件区做白字过滤时只剩一字。"""
from unittest.mock import patch

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import FixtureController, fast_sleep

from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.hollow_zero.event.door_battle import DoorBattle
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService


@pytest.fixture
def door(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> DoorBattle:
    data = HallowZeroDataService()
    data.reload()
    monkeypatch.setattr(test_context.withered_domain, 'data_service', data)
    ctrl = FixtureController(test_context)
    ctrl.set_phases([{'frame': ('零号空洞-事件', '善战开门')}])
    monkeypatch.setattr(test_context, 'controller', ctrl)
    op = DoorBattle(test_context)
    op.screenshot()
    return op


def _text(word: str, y: int = 12) -> dict[str, MatchResultList]:
    boxes = MatchResultList()
    boxes.append(MatchResult(1, 10, y, 42, 20))
    return {word: boxes}


@pytest.mark.parametrize('debug', [False, True])
def test_battle_door_from_screenshot(door: DoorBattle, debug: bool) -> None:
    with patch.object(type(door.ctx.env_config), 'is_debug', new=debug), fast_sleep(door):
        result = door.check_screen()
    assert result.is_success and result.status == '开门'
    clicks = [p for p in door.ctx.controller.recorded_clicks if p.y > 400]
    assert len(clicks) == 1
    assert 1392 < clicks[0].x < 1460 and 755 < clicks[0].y < 790


@pytest.mark.parametrize('other', ['进入商店', '进入守门人决斗', '进入危险目标决斗'])
def test_unrelated_entry_is_not_clicked(door: DoorBattle, other: str) -> None:
    """门前画面还未切换时，不让通用兜底点击另一个入口。"""
    with (
        patch.object(door.ctx.ocr, 'run_ocr', return_value=_text(other)),
        patch.object(type(door.ctx.env_config), 'is_debug', new=False),
        fast_sleep(door),
    ):
        result = door.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not door.ctx.controller.recorded_clicks


def test_failed_door_click_retries(door: DoorBattle) -> None:
    with (
        patch.object(door.ctx.ocr, 'run_ocr', return_value=_text('开门')),
        patch.object(door.ctx.controller, 'click', return_value=False) as click,
        fast_sleep(door),
    ):
        result = door.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY and result.status == '点击失败 开门'
    click.assert_called_once()
    assert (click.call_args.args[0].x, click.call_args.args[0].y) == (1423, 772)


@pytest.mark.parametrize('word', ['开', '暂时离开', '上一场守门人战斗获得S评价可通过'])
def test_incomplete_or_unrelated_entry_keeps_quarantine_fallback(
    door: DoorBattle, word: str,
) -> None:
    """门扉禁闭-侵蚀共用此操作，入口区域的单字或说明不能抢占原有选项。"""
    width = door.ctx.screen_loader.get_area('零号空洞-事件', '格子入口选项').rect.width

    def recognize(image):
        return _text(word) if image.shape[1] == width else _text('接受检疫扫描', 445)

    with patch.object(door.ctx.ocr, 'run_ocr', side_effect=recognize), fast_sleep(door):
        result = door.check_screen()
    assert result.is_success and result.status == '接受检疫扫描'


def test_full_event_area_can_still_open_door(door: DoorBattle) -> None:
    width = door.ctx.screen_loader.get_area('零号空洞-事件', '格子入口选项').rect.width

    def recognize(image):
        return {} if image.shape[1] == width else _text('开门', 625)

    with patch.object(door.ctx.ocr, 'run_ocr', side_effect=recognize), fast_sleep(door):
        result = door.check_screen()
    assert result.is_success and result.status == '开门'
