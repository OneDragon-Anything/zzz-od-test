"""委托助手跳过剧情时，用 OCR 返回的文字和坐标重放确认框。"""

import time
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


def test_confirmation_has_priority_over_visible_skip(app):
    choose_skip(app, [])
    dialog = [word('跳过', 1750, 75), word('确定', 1120, 640)]
    app.last_screenshot = dialog
    app.ctx.controller.screenshot.return_value = (0, dialog)
    assert app.story_mode().status == '跳过剧情'
    assert clicked_positions(app) == [(1750, 75), (1120, 640)]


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


def test_expired_skip_does_not_confirm(app, monkeypatch):
    clock = Mock(wraps=time)
    clock.time.return_value = clock.monotonic.return_value = 10
    monkeypatch.setattr(commission_assistant_app, 'time', clock)
    choose_skip(app, [])
    clock.time.return_value = clock.monotonic.return_value = 15.01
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
