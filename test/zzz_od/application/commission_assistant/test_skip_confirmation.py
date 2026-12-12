"""委托助手跳过剧情时，用 OCR 返回的文字和坐标重放确认框。"""

import time
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.base.matcher.match_result import MatchResultList
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.base.matcher.ocr.ocr_service import OcrService
from one_dragon.base.screen.screen_loader import ScreenContext
from one_dragon.utils import cal_utils
from zzz_od.application.commission_assistant import commission_assistant_app
from zzz_od.application.commission_assistant.commission_assistant_app import (
    CommissionAssistantApp,
)
from zzz_od.application.commission_assistant.commission_assistant_config import (
    DialogOptionEnum,
    StoryMode,
)


def word(text, x, y):
    return OcrMatchResult(1, x - 10, y - 6, 20, 12, data=text)


def visible_words(image, rect=None, **kwargs):
    return [w for w in image if rect is None or cal_utils.cal_overlap_percent(w.rect, rect, base=w.rect) > 0.7]


@pytest.fixture(scope='module')
def screen_loader():
    screens = ScreenContext()
    screens.reload()
    return screens


@pytest.fixture
def app(screen_loader, monkeypatch):
    ctx = Mock()
    ctx.screen_loader = screen_loader
    ctx.ocr_service = OcrService(Mock())
    monkeypatch.setattr(ctx.ocr_service, 'get_ocr_result_list', visible_words)
    ctx.tm.crop_and_match_template.return_value = MatchResultList()
    ctx.controller.click.return_value = True
    ctx.run_context.get_config.return_value = SimpleNamespace(
        story_mode=StoryMode.SKIP.value.value, pause_in_background=False, dialog_click_interval=0.5,
        dialog_option=DialogOptionEnum.FIRST.value.value,
    )
    op = CommissionAssistantApp(ctx)
    monkeypatch.setattr(op, '_after_round_wait', Mock())
    return op


def choose_skip(app, next_frame):
    app.last_screenshot = [word('菜单', 1750, 75)]
    assert app.story_mode().status == '点击剧情按钮 菜单'
    app.ctx.controller.click.reset_mock()
    app.last_screenshot = [word('跳过', 1750, 75)]
    app.ctx.controller.screenshot.return_value = (0, next_frame)
    return app.story_mode()


def clicked_positions(app):
    return [call.args[0].tuple() for call in app.ctx.controller.click.call_args_list]


@pytest.fixture
def set_time(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    clock = Mock(wraps=time)
    monkeypatch.setattr(commission_assistant_app, 'time', clock)

    def set_seconds(value: float) -> None:
        clock.time.return_value = clock.monotonic.return_value = value

    set_seconds(10)
    return set_seconds


def show(app: CommissionAssistantApp, *words: OcrMatchResult) -> None:
    app.last_screenshot = list(words)
    app.ctx.controller.screenshot.return_value = (0, app.last_screenshot)


@pytest.mark.parametrize(('text', 'position', 'accepted'), [
    ('确认', (1120, 640), True),
    ('确定', (1120, 640), True),
    ('取消', (1120, 640), False),
    ('确', (1120, 640), False),
    ('不确定', (1120, 640), False),
    ('确定', (900, 640), False),
])
def test_story_skip_confirmation(app, text, position, accepted):
    result = choose_skip(app, [word(text, *position)])
    assert clicked_positions(app) == ([(1750, 75), position] if accepted else [(1750, 75)])
    assert (result.status == '跳过剧情') == accepted


@pytest.mark.parametrize(('node', 'status'), [('story_mode', '跳过剧情'), ('dialog_mode', '对话框确认')])
def test_delayed_confirmation(app, node, status):
    choose_skip(app, [])
    app.last_screenshot = [word('菜单', 1750, 75)]
    app.ctx.controller.screenshot.return_value = (0, app.last_screenshot)
    app.story_mode()
    assert clicked_positions(app) == [(1750, 75)]
    dialog = [word('菜单', 1750, 75), word('确定', 1120, 640)]
    app.last_screenshot = dialog
    app.ctx.controller.screenshot.return_value = (0, dialog)
    assert getattr(app, node)().status == status
    assert clicked_positions(app) == [(1750, 75), (1120, 640)]


def test_visible_skip_is_retried_without_a_confirmation(app):
    choose_skip(app, [])
    direct_skip = [word('跳过', 1750, 75)]
    app.last_screenshot = direct_skip
    app.ctx.controller.screenshot.return_value = (0, direct_skip)
    app.story_mode()
    assert clicked_positions(app) == [(1750, 75), (1750, 75)]


def test_persistent_skip_yields_to_visible_dialog_options(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    choose_skip(app, [])
    skip = word('跳过', 1750, 75)
    show(app, skip, word('继续', 1600, 700))
    for tick in (10.7, 11.4, 14.9):
        set_time(tick)
        assert app.story_mode().status == '等待跳过键和确认框'
    assert clicked_positions(app) == [(1750, 75), (1750, 75)]

    # 原有的菜单保护到期后，普通对话持续可点，下一轮跳过仍能及时补点。
    for tick, option, expect_skip in [
        (15.1, '继续', False), (16.1, '是的', True), (16.8, '出发', True),
        (17.5, '好', False), (22.0, '回去', True),
    ]:
        set_time(tick)
        show(app, skip, word(option, 1600, 700))
        app.ctx.controller.click.reset_mock()
        assert app.story_mode().status == '点击右方选项'
        assert clicked_positions(app) == ([(1750, 75), (1600, 700)] if expect_skip else [(1600, 700)])


@pytest.mark.parametrize('node', ['story_mode', 'dialog_mode'])
def test_successful_skip_retry_accepts_late_confirmation(
    app: CommissionAssistantApp, set_time: Callable[[float], None], node: str,
) -> None:
    choose_skip(app, [])
    set_time(14.6)
    show(app, word('跳过', 1750, 75))
    app.story_mode()
    set_time(15.5)
    show(app, word('确定', 1120, 640), word('继续', 1600, 700))
    getattr(app, node)()
    assert clicked_positions(app) == [(1750, 75), (1750, 75), (1120, 640)]


def test_failed_retry_does_not_extend_confirmation(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    choose_skip(app, [])
    set_time(14.6)
    show(app, word('跳过', 1750, 75))
    app.ctx.controller.click.return_value = False
    app.story_mode()
    set_time(15.5)
    app.ctx.controller.click.return_value = True
    show(app, word('确定', 1120, 640), word('继续', 1600, 700))
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app) == [(1750, 75), (1750, 75), (1600, 700)]


def test_confirmation_alias_expires_five_seconds_after_retry(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    choose_skip(app, [])
    set_time(14.6)
    show(app, word('跳过', 1750, 75))
    app.story_mode()
    set_time(19.61)
    show(app, word('确定', 1120, 640), word('继续', 1600, 700))
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app) == [(1750, 75), (1750, 75), (1600, 700)]


def test_direct_skip_and_retry_do_not_block_dialog_options(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    """未点击菜单时，直接跳过和补点后都能在同一轮处理新画面的选项。"""
    skip = word('跳过', 1750, 75)
    option = (1600, 700)
    show(app, skip)
    app.ctx.controller.screenshot.return_value = (0, [word('继续', *option)])
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app) == [(1750, 75), option]

    set_time(10.8)
    show(app, skip)
    app.ctx.controller.screenshot.side_effect = [(0, [skip]), (0, [word('出发', *option)])]
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app) == [(1750, 75), option, (1750, 75), option]


def test_skip_does_not_extend_existing_menu_wait(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    """点击菜单数秒后才出现跳过按钮，仍按菜单的点击时刻恢复普通对话。"""
    show(app, word('菜单', 1750, 75))
    assert app.story_mode().status == '点击剧情按钮 菜单'
    set_time(14)
    show(app, word('跳过', 1750, 75), word('继续', 1600, 700))
    assert app.story_mode().status == '等待跳过键和确认框'
    set_time(14.7)
    assert app.story_mode().status == '等待跳过键和确认框'
    assert clicked_positions(app) == [(1750, 75)] * 3
    set_time(15.1)
    show(app, word('继续', 1600, 700))
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app)[-1] == (1600, 700)


def test_new_skip_after_button_disappears_does_not_block_dialog(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    choose_skip(app, [])
    skip = word('跳过', 1750, 75)
    option = word('继续', 1600, 700)
    set_time(15.1)
    show(app, skip, option)
    assert app.story_mode().status == '点击右方选项'
    set_time(20.2)
    show(app, word('回去', 1600, 700))
    assert app.story_mode().status == '点击右方选项'
    set_time(21.0)
    show(app, skip, option)
    assert app.story_mode().status == '点击右方选项'
    set_time(21.7)
    show(app, skip, word('出发', 1600, 700))
    assert app.story_mode().status == '点击右方选项'
    assert clicked_positions(app)[-4:] == [(1750, 75), (1600, 700)] * 2


def test_skip_retry_uses_fresh_frame_before_selecting_dialog(
    app: CommissionAssistantApp, set_time: Callable[[float], None],
) -> None:
    """普通对话恢复后，补点引出的确认框应取代上一帧的选项。"""
    choose_skip(app, [])
    skip = word('跳过', 1750, 75)
    set_time(15.1)
    show(app, skip, word('继续', 1600, 700))
    app.story_mode()
    set_time(15.8)
    show(app, skip, word('出发', 1600, 700))
    app.ctx.controller.screenshot.side_effect = [
        (0, app.last_screenshot), (0, [word('确定', 1120, 640)]),
    ]
    app.ctx.controller.click.reset_mock()
    assert app.story_mode().status == '跳过剧情'
    assert clicked_positions(app) == [(1750, 75), (1120, 640)]


@pytest.mark.parametrize('text', ['确认', '确定'])
@pytest.mark.parametrize('node', ['story_mode', 'dialog_mode'])
def test_failed_late_confirmation_does_not_click_dialog_option(
    app: CommissionAssistantApp, set_time: Callable[[float], None], text: str, node: str,
) -> None:
    """补点后仍在等确认时，点击失败不得穿过弹窗点击普通选项。"""
    choose_skip(app, [])
    set_time(11)
    show(app, word('跳过', 1750, 75))
    app.story_mode()
    set_time(15.5)
    show(app, word(text, 1120, 640), word('继续', 1600, 700))
    app.ctx.controller.click.reset_mock()
    app.ctx.controller.click.side_effect = [False, True]
    assert getattr(app, node)().status == '等待跳过键和确认框'
    assert clicked_positions(app) == [(1120, 640)]
    assert app.story_mode().status == '跳过剧情'
    assert clicked_positions(app) == [(1120, 640), (1120, 640)]


def test_confirmation_expires_during_capture(
    app: CommissionAssistantApp, set_time: Callable[[float], None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """截图期间已过期的「确定」不能被点击。"""
    choose_skip(app, [])
    set_time(14.99)

    def capture() -> tuple[float, list[OcrMatchResult]]:
        set_time(15.5)
        return 15.5, [word('确定', 1120, 640)]

    app.ctx.controller.screenshot.side_effect = capture
    monkeypatch.setattr(app, 'check_and_update_current_screen', Mock(return_value='大世界-普通'))
    assert app.dialog_mode().status == '大世界-普通'
    assert clicked_positions(app) == [(1750, 75)]


def test_confirmation_has_priority_over_visible_skip(app):
    choose_skip(app, [])
    dialog = [word('跳过', 1750, 75), word('确定', 1120, 640)]
    app.last_screenshot = dialog
    app.ctx.controller.screenshot.return_value = (0, dialog)
    assert app.story_mode().status == '跳过剧情'
    assert clicked_positions(app) == [(1750, 75), (1120, 640)]


@pytest.mark.parametrize('original_click_succeeds', [True, False])
def test_original_confirmation_has_priority_over_alternate(
    app: CommissionAssistantApp, original_click_succeeds: bool,
) -> None:
    """优先尝试原确认按钮，点击失败后保留原有的重试时机。"""
    original_position = (1150, 650)
    app.ctx.controller.click.side_effect = (
        lambda point, **kwargs: point.tuple() != original_position or original_click_succeeds
    )
    result = choose_skip(app, [word('确定', 1060, 640), word('确认', *original_position)])

    assert clicked_positions(app) == [(1750, 75), original_position]
    assert (result.status == '跳过剧情') is original_click_succeeds


def test_confirmation_click_can_be_retried(app, monkeypatch):
    app.ctx.controller.click.side_effect = [True, True, False, True]
    result = choose_skip(app, [word('确定', 1120, 640)])
    assert result.status == '等待跳过键和确认框'
    assert app.dialog_mode().status == '对话框确认'
    monkeypatch.setattr(app, 'check_and_update_current_screen', Mock(return_value='大世界-普通'))
    app.ctx.controller.screenshot.return_value = (0, [])
    app.dialog_mode()
    app.ctx.controller.screenshot.return_value = (0, [word('确定', 1120, 640)])
    assert app.dialog_mode().status == '大世界-普通'
    assert clicked_positions(app) == [(1750, 75), (1120, 640), (1120, 640)]


def test_confirmation_stays_visible_after_click(app, monkeypatch):
    monkeypatch.setattr(app, 'check_and_update_current_screen', Mock(return_value='大世界-普通'))
    dialog = [word('确定', 1120, 640)]
    assert choose_skip(app, dialog).status == '跳过剧情'
    assert app.dialog_mode().status == '对话框确认'
    assert clicked_positions(app) == [(1750, 75), (1120, 640), (1120, 640)]
    app.ctx.controller.screenshot.return_value = (0, [])
    app.dialog_mode()
    app.ctx.controller.screenshot.return_value = (0, dialog)
    app.dialog_mode()
    assert clicked_positions(app) == [(1750, 75), (1120, 640), (1120, 640)]


def test_failed_skip_does_not_confirm(app):
    app.ctx.controller.click.side_effect = [True, False, True]
    result = choose_skip(app, [word('确定', 1120, 640)])
    assert result.status != '跳过剧情'
    assert clicked_positions(app) == [(1750, 75)]


def test_expired_skip_does_not_confirm(app, set_time, monkeypatch):
    choose_skip(app, [])
    set_time(15.01)
    app.last_screenshot = [word('确定', 1120, 640)]
    app.ctx.controller.screenshot.return_value = (0, app.last_screenshot)
    monkeypatch.setattr(app, 'check_game_tutorial', Mock(return_value=app.round_success('玩法引导')))
    app.story_mode()
    assert clicked_positions(app) == [(1750, 75)]


@pytest.mark.parametrize('mode', [StoryMode.CLICK, StoryMode.AUTO, StoryMode.SKIP])
@pytest.mark.parametrize(('text', 'expected_clicks'), [('确定', []), ('确认', [(1120, 640)])])
def test_dialog_without_skip(app, mode, text, expected_clicks, monkeypatch):
    app.config.story_mode = mode.value.value
    app.ctx.controller.screenshot.return_value = (0, [word(text, 1120, 640)])
    monkeypatch.setattr(app, 'check_and_update_current_screen', Mock(return_value='大世界-普通'))
    app.dialog_mode()
    assert clicked_positions(app) == expected_clicks
