"""全自动医疗仓菜单与暂时离开后的对话。"""
from unittest.mock import patch

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import FixtureController, fast_sleep

from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.hollow_zero.event import hollow_event_utils as events
from zzz_od.hollow_zero.event.normal_event_handler import NormalEventHandler
from zzz_od.hollow_zero.hollow_zero_data_service import HallowZeroDataService


@pytest.fixture
def pod(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> TestContext:
    data = HallowZeroDataService()
    data.reload()
    monkeypatch.setattr(test_context.withered_domain, 'data_service', data)
    monkeypatch.setattr(test_context.withered_domain, 'force_only_boss', False)
    monkeypatch.setattr(test_context, 'controller', FixtureController(test_context))
    return test_context


def _operation(ctx: TestContext, frame: str) -> NormalEventHandler:
    ctx.controller.set_phases([{'frame': ('零号空洞-事件', frame)}])
    event = ctx.withered_domain.data_service.get_normal_event_by_name('全自动医疗仓')
    assert event is not None
    op = NormalEventHandler(ctx, event)
    op.screenshot()
    return op


def _rows(*words: str) -> dict[str, MatchResultList]:
    result = {}
    for i, word in enumerate(words):
        boxes = MatchResultList()
        boxes.append(MatchResult(1, 200, 125 + 50 * i, 80, 20))
        result[word] = boxes
    return result


@pytest.mark.parametrize('debug', [True, False])
@pytest.mark.parametrize('rush', [True, False])
def test_medical_pod_follows_configured_priority(
    pod: TestContext, monkeypatch: pytest.MonkeyPatch, debug: bool, rush: bool,
) -> None:
    monkeypatch.setattr(pod.withered_domain, 'force_only_boss', rush)
    op = _operation(pod, '全自动医疗仓')
    assert events.check_event_at_right(pod, op.last_screenshot, set()) == '全自动医疗仓'
    with patch.object(type(pod.env_config), 'is_debug', new=debug), fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == ('暂时离开' if rush else '启动医疗仓')
    clicks = [p for p in pod.controller.recorded_clicks if p.y > 400]
    assert len(clicks) == 1
    assert 1390 < clicks[0].x < 1510 and abs(clicks[0].y - (679 if rush else 560)) < 18


@pytest.mark.parametrize('rush', [True, False])
def test_departure_is_dialogue_instead_of_map(
    pod: TestContext, monkeypatch: pytest.MonkeyPatch, rush: bool,
) -> None:
    monkeypatch.setattr(pod.withered_domain, 'force_only_boss', rush)
    op = _operation(pod, '医疗仓离开')
    assert events.check_screen(pod, op.last_screenshot, set()) == '全自动医疗仓'
    with fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '事件文本'
    clicks = pod.controller.recorded_clicks
    assert len(clicks) == 1 and clicks[0].y < 300


@pytest.mark.parametrize('frame', ['全自动医疗仓', '医疗仓离开'])
def test_repeated_pod_recovers_missing_white_text(
    pod: TestContext, monkeypatch: pytest.MonkeyPatch, frame: str,
) -> None:
    op = _operation(pod, frame)
    monkeypatch.setattr(pod.withered_domain, 'had_been_entry', lambda name: name == '全自动医疗仓')
    run_ocr = pod.ocr.run_ocr
    calls = []

    def miss_first(image):
        calls.append(1)
        return {} if len(calls) == 1 else run_ocr(image)

    with patch.object(pod.ocr, 'run_ocr', side_effect=miss_first):
        assert events.check_event_at_right(pod, op.last_screenshot, set()) == '全自动医疗仓'
    assert len(calls) == 2


@pytest.mark.parametrize('words', [
    ('离开', '现在就离开此处'),
    ('暂时离开',),
    ('智能医疗仓弃置已久，还是不要贸然启动了',),
    ('离开', '其他事件的医疗仓'),
])
def test_other_departures_are_not_pod_events(pod: TestContext, words: tuple[str, ...]) -> None:
    op = _operation(pod, '医疗仓离开')
    with patch.object(pod.ocr, 'run_ocr', return_value=_rows(*words)) as ocr:
        assert events.check_event_at_right(pod, op.last_screenshot, set()) != '全自动医疗仓'
    assert ocr.call_count == 1


def test_departure_respects_ignored_events(pod: TestContext) -> None:
    op = _operation(pod, '医疗仓离开')
    assert events.check_event_at_right(pod, op.last_screenshot, {'全自动医疗仓'}) != '全自动医疗仓'


@pytest.mark.parametrize('noise', [False, True])
def test_disabled_start_does_not_get_clicked(pod: TestContext, noise: bool) -> None:
    """原图仍有启动文字，但文字已置灰，只能选第二行。"""
    op = _operation(pod, '全自动医疗仓')
    frame = op.last_screenshot.copy()
    frame[536:579, 1395:1520] //= 2
    if noise:
        frame[559, 1449] = 255
    op.last_screenshot = frame
    with fast_sleep(op):
        result = op.check_screen()
    assert result.is_success and result.status == '暂时离开'
    assert not any(530 < p.y < 590 for p in pod.controller.recorded_clicks)


def test_medical_pod_retries_if_no_option_is_enabled(pod: TestContext) -> None:
    op = _operation(pod, '全自动医疗仓')
    frame = op.last_screenshot.copy()
    frame[530:720, 1395:1520] //= 2
    op.last_screenshot = frame
    with fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not pod.controller.recorded_clicks


def test_pod_rechecks_title_after_transition(pod: TestContext) -> None:
    op = _operation(pod, '全自动医疗仓')
    with patch.object(pod.ocr, 'run_ocr', return_value=_rows('启动医疗仓', '暂时离开')), fast_sleep(op):
        result = op.check_screen()
    assert result.result == OperationRoundResultEnum.RETRY
    assert not pod.controller.recorded_clicks
