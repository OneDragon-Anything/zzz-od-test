"""咖啡店只点已配置的饮品。截图来自 #3264 和原有的片刻闲存档。"""
import logging
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import yaml
from test.conftest import TestContext

from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from one_dragon.utils.log_utils import log
from zzz_od.application.coffee.coffee_app import CoffeeApp
from zzz_od.application.coffee.coffee_config import CoffeeTransportPoint


@pytest.fixture
def coffee(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> CoffeeApp:
    op = CoffeeApp(test_context)
    monkeypatch.setattr(op.config, 'data', {})
    monkeypatch.setattr(op.ctx.controller, 'click', Mock(return_value=True))
    monkeypatch.setattr('time.sleep', lambda _: None)
    return op


def _options(*names: str) -> dict[str, MatchResultList]:
    options: dict[str, MatchResultList] = {}
    for idx, name in enumerate(names):
        rows = options.setdefault(name, MatchResultList(only_best=False))
        rows.append(MatchResult(0.99, 40 + 140 * idx, 170, 80, 30, data=name))
    return options


@pytest.mark.parametrize(('point', 'screen', 'status', 'alternative'), [
    (CoffeeTransportPoint.POINT_2, '对话点单-浓缩咖啡', '已点单', '浓缩咖啡'),
    (CoffeeTransportPoint.POINT_3, '对话点单-选项', '点单后跳过', '鲜萃红茶'),
])
@pytest.mark.parametrize('choice', ['tin_master', 'alternative'])
def test_order_and_confirm(
    coffee: CoffeeApp, point: CoffeeTransportPoint, screen: str, status: str, alternative: str, choice: str,
) -> None:
    coffee.config.data.update(transport_point=point.value.value, coffee_choice=choice)
    coffee.ctx.mock_screen('咖啡店', screen)
    coffee.screenshot()
    result = coffee.dialog_choose_coffee()
    assert result.is_success and result.status == status
    expected = alternative if choice == 'alternative' else '汀曼特调'
    assert coffee.chosen_coffee is coffee.ctx.compendium_service.name_2_coffee[expected]
    assert coffee.had_coffee_list == {expected}
    coffee.ctx.controller.click.assert_called_once()
    pos = coffee.ctx.controller.click.call_args.args[0]
    assert 1438 <= pos.x < 1914
    assert abs(pos.y - (666 if choice == 'alternative' else 588)) < 28
    assert not coffee.chosen_coffee.extra
    # 片刻闲点单后可直接出现电量确认，其余店铺直接进入确认节点。
    if point == CoffeeTransportPoint.POINT_3:
        with patch.object(coffee, 'round_by_find_area', return_value=coffee.round_success('电量确认')):
            assert coffee.skip_after_order().status == '电量确认'
    with patch.object(coffee, 'round_by_find_and_click_area', return_value=coffee.round_success()):
        confirm = coffee.charge_confirm()
        assert confirm.is_success and confirm.status != coffee.STATUS_EXTRA_COFFEE


@pytest.fixture
def decisions(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> pytest.LogCaptureFixture:
    monkeypatch.setattr(log, 'propagate', True)
    caplog.set_level(logging.DEBUG, logger=log.name)
    return caplog


@pytest.mark.parametrize(('names', 'reason'), [
    ((), '未识别到选项'),
    (('不喝了',), '未命中目标'),
    (('鲜萃红茶', '鲜萃红茶'), '目标位置不唯一'),
    (('鲜萃红茶', '来杯「鲜萃红茶」！'), '目标位置不唯一'),
    (('沙罗特调', '沙罗特调'), '匹配位置不唯一'),
    (('汀曼特调 鲜萃红茶',), '混入其他饮品'),
    (('沙罗特调 鲜萃红茶',), '混入其他饮品'),
])
def test_rejected_matches_explain_why(
    coffee: CoffeeApp, decisions: pytest.LogCaptureFixture, names: tuple[str, ...], reason: str,
) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    assert coffee._match_dialog_order(_options(*names)) is None
    records = [r.getMessage() for r in decisions.records if r.levelno == logging.DEBUG and reason in r.getMessage()]
    assert len(records) == 1
    assert all(value in records[0] for value in ('鲜萃红茶', '候选', '选项', *names))


@pytest.mark.parametrize('name', ['沙罗特调', '沙罗特调（淡）', '沙罗特调（浓）'])
def test_extra_with_shared_prefix_is_still_available(coffee: CoffeeApp, name: str) -> None:
    assert coffee._match_dialog_order(_options(name)) == (name, name)
    assert coffee._match_dialog_order(_options(f'{name} 汀曼特调')) is None


def test_log_selection_only_after_accepted_click(coffee: CoffeeApp, decisions: pytest.LogCaptureFixture) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    coffee.ctx.mock_screen('咖啡店', '对话点单-选项')
    coffee.screenshot()
    coffee.ctx.controller.click.return_value = False
    assert coffee.dialog_choose_coffee().result == OperationRoundResultEnum.RETRY
    assert not any('已点击饮品' in msg for msg in decisions.messages)
    coffee.ctx.controller.click.return_value = True
    assert coffee.dialog_choose_coffee().is_success
    hits = [r.getMessage() for r in decisions.records if r.levelno == logging.INFO and '已点击饮品' in r.getMessage()]
    assert len(hits) == 1 and '鲜萃红茶' in hits[0] and '选项' in hits[0]


def test_rejected_dialog_click_only_retries(coffee: CoffeeApp) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    coffee.ctx.mock_screen('咖啡店', '对话点单-选项')
    coffee.screenshot()
    coffee.ctx.controller.click.return_value = False
    assert coffee.dialog_choose_coffee().result == OperationRoundResultEnum.RETRY
    coffee.ctx.controller.click.assert_called_once()
    assert coffee.chosen_coffee is None and not coffee.had_coffee_list


def test_tea_shop_animation_then_charge_confirm(coffee: CoffeeApp) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    coffee.ctx.mock_screen('咖啡店', '对话点单-选项')
    coffee.screenshot()
    assert coffee.dialog_choose_coffee().status == '点单后跳过'
    checks = [coffee.round_retry(), coffee.round_success('点单后跳过')]
    with (
        patch.object(coffee, 'round_by_find_area', side_effect=checks),
        patch.object(coffee.ctx.controller, 'drag_to') as drag,
    ):
        assert coffee.skip_after_order().is_success
        drag.assert_called_once()
        coffee.ctx.controller.click.assert_called_with()
    with patch.object(coffee, 'round_by_find_and_click_area', return_value=coffee.round_success()):
        assert coffee.charge_confirm().status is None
    assert coffee.had_coffee_list == {'鲜萃红茶'}


@pytest.mark.parametrize('choice', [None, 'unknown', True, [], '不喝了'])
def test_old_and_invalid_settings_keep_default(coffee: CoffeeApp, choice: object) -> None:
    if choice is not None:
        coffee.config.data['coffee_choice'] = choice
    assert coffee._get_coffee_to_choose()[-1] == '汀曼特调'


def test_extra_before_regular_reset_on_new_run(coffee: CoffeeApp) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    extra = coffee.ctx.compendium_service.get_extra_coffee_list()
    names = [item.coffee_name for item in extra]
    assert names and coffee._get_coffee_to_choose() == [*names, '鲜萃红茶']
    options = _options('来杯「鲜萃红茶」！', names[0])
    assert coffee._match_dialog_order(options) == (names[0], names[0])
    coffee.had_coffee_list.update(names)
    assert coffee._get_coffee_to_choose() == ['鲜萃红茶']
    coffee.had_coffee_list.add('鲜萃红茶')
    assert not coffee._get_coffee_to_choose()
    coffee.chosen_coffee = extra[0]
    coffee.handle_init()
    assert coffee.chosen_coffee is None and not coffee.had_coffee_list


@pytest.mark.parametrize('text', ['来杯「汀曼特调」！CD', '来杯「汀 曼特调」！', '汀曼特'])
def test_tin_master_with_background_or_spacing(coffee: CoffeeApp, text: str) -> None:
    assert coffee._match_dialog_order(_options(text, '来杯「鲜萃红茶」！', '不喝了')) == ('汀曼特调', text)


@pytest.mark.parametrize('names', [
    ('汀曼特调', '不喝了'), ('红茶', '暂时不用'), ('鲜萃红茶', '鲜萃红茶'), ('鲜萃红茶', '来杯「鲜萃红茶」！'),
    ('汀曼特调 鲜萃红茶',), ('浓缩咖啡',), (),
])
def test_unavailable_or_ambiguous_choice_does_not_spend_daily_order(coffee: CoffeeApp, names: tuple[str, ...]) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    assert coffee._match_dialog_order(_options(*names)) is None


def test_merged_rows_also_protect_default_drink(coffee: CoffeeApp) -> None:
    assert coffee._match_dialog_order(_options('汀曼特调 鲜萃红茶')) is None


def test_stale_coffee_data_never_selects_an_unregistered_drink(
    coffee: CoffeeApp, monkeypatch: pytest.MonkeyPatch, decisions: pytest.LogCaptureFixture,
) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_3.value.value, coffee_choice='alternative')
    monkeypatch.delitem(coffee.ctx.compendium_service.name_2_coffee, '鲜萃红茶', raising=False)
    assert coffee._match_dialog_order(_options('汀曼特调', '鲜萃红茶')) is None
    assert any('目标未登记' in msg and '鲜萃红茶' in msg for msg in decisions.messages)
    assert not coffee.had_coffee_list


@pytest.mark.parametrize(('names', 'choice', 'accept', 'expected'), [
    (('汀曼特调', '浓缩咖啡'), 'alternative', True, '浓缩咖啡'),
    (('浓缩咖啡', '汀曼特调'), 'tin_master', True, '汀曼特调'),
    (('浓缩咖啡', '汀曼特'), 'tin_master', True, '汀曼特调'),
    (('浓缩咖啡', '沙罗特调'), 'alternative', True, '沙罗特调'),
    (('汀曼特调', '浓咖啡'), 'alternative', True, None),
    (('汀曼特调 浓缩咖啡',), 'alternative', True, None),
    (('沙罗特调（淡） 汀曼特调',), 'alternative', True, None),
    (('沙罗特调（浓）',), 'alternative', True, '沙罗特调（浓）'),
    (('沙罗特调（淡）',), 'alternative', True, '沙罗特调（淡）'),
    (('汀曼特调',), 'alternative', True, None),
    (('浓缩咖啡',), 'alternative', False, None),
])
def test_sixth_street_list(
    coffee: CoffeeApp, names: tuple[str, ...], choice: str, accept: bool, expected: str | None,
) -> None:
    coffee.config.data.update(transport_point=CoffeeTransportPoint.POINT_1.value.value, coffee_choice=choice)
    coffee.ctx.mock_screen('咖啡店', '对话点单-选项')
    coffee.screenshot()
    coffee.ctx.controller.click.return_value = accept
    options = _options(*names)
    with patch.object(coffee.ctx.ocr, 'run_ocr', return_value=options):
        result = coffee.choose_coffee()
    if expected is None:
        assert result.result == OperationRoundResultEnum.RETRY and coffee.chosen_coffee is None
        assert coffee.ctx.controller.click.call_count == int(not accept)
        return
    assert result.is_success and result.status == expected
    area = coffee.ctx.screen_loader.get_area('咖啡店', '咖啡列表')
    label = expected if expected in options else '汀曼特'
    assert coffee.ctx.controller.click.call_args.args[0].x == area.left_top.x + options[label].max.center.x
    with patch.object(coffee, 'round_by_find_and_click_area', return_value=coffee.round_success()):
        assert coffee.order_coffee().is_success
    assert coffee.had_coffee_list == {expected}


def test_flyout_follows_shop_and_reloads_preference(
    coffee: CoffeeApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication

    from zzz_od.gui.app_setting.coffee_setting_flyout import CoffeeSettingFlyout

    app = QApplication.instance() or QApplication([])
    path = tmp_path / 'coffee.yml'
    monkeypatch.setattr(coffee.config, 'file_path', str(path))
    monkeypatch.setattr(coffee.config, '_write_file_path', str(path))
    flyout = CoffeeSettingFlyout(coffee.ctx, application_const.DEFAULT_GROUP_ID)
    flyout.init_config()
    # AdapterInitMixin 分别通过两个零延迟定时器读取和应用初值。
    app.processEvents()
    app.processEvents()
    assert not path.exists()
    menu = flyout.coffee_choice_opt.combo_box
    assert menu.currentText() == '汀曼特调'
    menu.setCurrentIndex(1)
    assert menu.currentText() == coffee.config.regular_coffee == '浓缩咖啡'
    flyout.transport_point_opt.combo_box.setCurrentIndex(2)
    assert menu.currentText() == coffee.config.regular_coffee == '鲜萃红茶'
    saved = yaml.safe_load(path.read_text(encoding='utf-8'))
    assert saved == {'transport_point': CoffeeTransportPoint.POINT_3.value.value, 'coffee_choice': 'alternative'}
    coffee.config.data = saved
    reopened = CoffeeSettingFlyout(coffee.ctx, application_const.DEFAULT_GROUP_ID)
    reopened.init_config()
    app.processEvents()
    app.processEvents()
    assert reopened.coffee_choice_opt.combo_box.currentText() == '鲜萃红茶'
    reopened.coffee_choice_opt.combo_box.setCurrentIndex(0)
    assert coffee.config.regular_coffee == '汀曼特调'
    for card in (flyout, reopened):
        card.deleteLater()
