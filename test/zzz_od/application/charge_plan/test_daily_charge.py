from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.utils import os_utils
from zzz_od.application.charge_plan.charge_plan_app import ChargePlanApp
from zzz_od.application.charge_plan.charge_plan_config import (
    ChargePlanConfig,
    ChargePlanItem,
    RestoreChargeEnum,
)
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import (
    DailyCharge,
    daily_charge_left,
    read_resources,
    tier_reached,
)
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.compendium.area_patrol import AreaPatrol
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.restore_charge import RestoreCharge


def _ocr(*items: tuple[str, int, int, int]) -> dict[str, MatchResultList]:
    matches: dict[str, MatchResultList] = {}
    for text, x, y, w in items:
        matches.setdefault(text, MatchResultList(only_best=False)).append(MatchResult(1, x, y, w, 28))
    return matches


@pytest.mark.parametrize(('cap', 'final', 'progress', 'x', 'expected'), [
    ('400', 100, '进度：0/60', 848, 60),
    ('400', 100, '进度:40/60', 848, 20),
    ('400', 400, '进度：0/60', 848, 0),
    ('0400', 400, '进度：0/60', 848, 0),
    ('0400', 300, '进度：20 / 60', 848, 40),
    ('40', 100, '进度：0/60', 848, None),
    ('400', 100, '进度：60/60', 848, 0),
    ('400', 100, '进度：0/60', 1170, None),
    ('400', 100, '进度：0/1', 848, None),
    ('400', 100, '进度：0/160', 848, None),
    ('400', 100, '进度：80/60', 848, None),
    ('?', 100, '进度：0/60', 848, None),
    ('400', None, '进度：0/60', 848, None),
])
def test_daily_progress_must_belong_to_the_charge_card(
    cap: str, final: int | None, progress: str, x: int, expected: int | None,
) -> None:
    ocr = _ocr(
        ('今日最大活跃度', 430, 260, 180), (cap, 505, 300, 60),
        ('400', 1530, 315, 50), ('今日消耗60点电量', 837, 480, 220),
        (progress, x, 432, 125), ('进度：0/1', 1500, 430, 120),
    )
    assert daily_charge_left(ocr, activity=final) == expected


def test_last_tier_excludes_red_badge_and_numeric_cap() -> None:
    marker = np.zeros((100, 70, 3), dtype=np.uint8)
    cv2.circle(marker, (17, 15), 8, (255, 0, 0), -1)
    cv2.putText(marker, '400', (15, 95), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255))
    assert tier_reached(marker) is None
    cv2.circle(marker, (35, 50), 12, (165, 165, 165), -1)
    assert tier_reached(marker) is False
    cv2.circle(marker, (35, 50), 12, (96, 188, 60), -1)
    assert tier_reached(marker) is True
    cv2.circle(marker, (35, 50), 8, (165, 165, 165), -1)
    assert tier_reached(marker) is None


def test_claimed_header_with_unfinished_cards_stops_recovery(test_context: TestContext) -> None:
    screen = test_context.load_screen('快捷手册-日常', '默认')
    assert daily_charge_left(test_context.ocr.run_ocr(screen)) == 0


def test_opt_in_does_not_change_earlier_restore_modes() -> None:
    cfg = ChargePlanConfig.__new__(ChargePlanConfig)
    cfg.data = {}
    cfg.save = MagicMock()
    assert not cfg.is_restore_charge_enabled
    for mode in RestoreChargeEnum:
        cfg.restore_charge = mode.value.value
        assert cfg.daily_charge_only is (mode == RestoreChargeEnum.DAILY)


@pytest.mark.parametrize(('charge', 'reserve', 'cells', 'cost', 'expected'), [
    (0, 0, 1, 60, ('以太电池', 1)),
    (10, 50, 5, 60, ('储蓄电量', 50)),
    (5, 49, 1, 60, ('以太电池', 1)),
    (0, 0, 0, 60, None),
    (30, 20, 0, 60, None),
    (60, 0, 2, 60, None),
    (61, 0, 2, 60, None),
    (0, 0, 1, 100, None),
    (0, 200, 1, 0, None),
])
def test_only_enough_for_the_next_battle(
    charge: int, reserve: int, cells: int, cost: int, expected: tuple[str, int] | None,
) -> None:
    quote = DailyCharge.plan((charge, reserve, cells), cost)
    assert ((quote.source, quote.quantity) if quote else None) == expected


def test_unknown_or_duplicate_stock_never_means_zero() -> None:
    charge = ('000/240', 110, 25, 120)
    backup = ('0', 340, 25, 16)
    battery = ('1', 477, 25, 16)
    assert read_resources(_ocr(charge, backup, battery)) == (0, 0, 1)
    assert read_resources(_ocr(('003 / 240', 110, 25, 120), backup, battery)) == (3, 0, 1)
    assert read_resources(_ocr(backup, battery)) is None
    assert read_resources(_ocr(charge, battery)) is None
    assert read_resources(_ocr(charge, backup, battery, ('2', 470, 25, 25))) is None
    assert read_resources(_ocr(('1/240', 110, 25, 120), backup, ('菲林', 477, 25, 60))) is None
    assert read_resources(_ocr(charge, ('2401', 310, 25, 80), battery)) is None
    assert read_resources(_ocr(charge, backup, ('401', 460, 25, 50))) is None
    low = _ocr(charge, backup, battery)
    low['1'][0].confidence = .85
    assert read_resources(low) is None


def test_short_stock_is_not_exact_and_source_must_match() -> None:
    quote = DailyCharge.plan((0, 20, 1), 60)
    assert quote is not None
    assert quote.quick_use({'快捷使用', '以太电池×1', '兑换数量'}, 1, 1)
    for item in ['储蓄电量×1', '菲林×1', '以太电池×10', '以太电池']:
        assert not quote.quick_use({'快捷使用', item, '兑换数量'}, 1, 1)
    assert not quote.quick_use({'快捷使用', '以太电池×1', '兑换数量'}, 1, 2)


def test_actual_backup_quick_use_screenshot(test_context: TestContext) -> None:
    screen = test_context.load_screen('恢复电量', '快捷使用')
    labels = set(test_context.ocr.run_ocr(screen))
    quote = DailyCharge.plan((43, 2400, 6), 60)
    assert quote is not None and quote.quick_use(labels, 2400, 17)
    assert not quote.quick_use(labels, 2400, 18)


def test_opt_in_round_trips_per_instance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def isolated_dir(*parts: str) -> str:
        target = tmp_path.joinpath(*parts)
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', isolated_dir)
    cfg = ChargePlanConfig(1, 'one_dragon')
    cfg.restore_charge = RestoreChargeEnum.DAILY.value.value
    assert ChargePlanConfig(1, 'one_dragon').daily_charge_only
    assert not ChargePlanConfig(2, 'one_dragon').is_restore_charge_enabled


@pytest.fixture
def daily_app(test_context: TestContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[ChargePlanApp]:
    controller = FixtureController(test_context)
    monkeypatch.setattr(test_context, 'controller', controller)
    monkeypatch.setattr(test_context.run_context, 'is_app_need_notify', lambda *args, **kwargs: False)
    app = ChargePlanApp(test_context)
    for key in ('dt', 'run_status', 'run_time', 'run_time_float'):
        monkeypatch.setattr(app.run_record, key, getattr(app.run_record, key))
    for obj, name in [(app.config, 'config.yml'), (app.run_record, 'record.yml')]:
        monkeypatch.setattr(obj, 'data', {})
        monkeypatch.setattr(obj, 'file_path', str(tmp_path / name))
        monkeypatch.setattr(obj, '_write_file_path', str(tmp_path / name))
    for key, value in [('daily_charge', None), ('daily_left', 60), ('daily_dt', app.run_record.get_current_dt())]:
        monkeypatch.setattr(app.run_record, key, value)
    app.config.update('restore_charge', RestoreChargeEnum.DAILY.value.value, save=False)
    monkeypatch.setattr(app.config, 'plan_list', [ChargePlanItem(card_num='5', plan_times=3)])
    app.current_plan = app.config.plan_list[0]
    enter_running_state(test_context)
    try:
        yield app
    finally:
        reset_running_state(test_context, app)


def _execute(op: ChargePlanApp | RestoreCharge) -> OperationResult:
    enter_running_state(op.ctx)
    try:
        with fast_sleep(op):
            return op.execute()
    finally:
        reset_running_state(op.ctx, op)


def test_restore_operation_on_reference_frames(daily_app: ChargePlanApp) -> None:
    app = daily_app
    controller = app.ctx.controller
    controller.set_phases([
        {'frame': ('恢复电量', '主弹窗'), 'exit': ('on_click_in', '恢复电量', '确认')},
        {'frame': ('恢复电量', '快捷使用'), 'exit': ('on_click_in', '恢复电量', '确认')},
        {'frame': ('恢复电量', '获得')},
    ])
    record = app.run_record
    record.daily_charge = DailyCharge.plan((43, 2400, 6), 60)
    op = RestoreCharge(app.ctx)
    result = _execute(op)
    assert result.success and result.status == RestoreCharge.STATUS_VERIFY_DAILY
    assert controller.phase_idx == 2
    assert op.confirm_after_restore().is_success
    assert len(controller.recorded_clicks) == 4
    assert not record.verify_daily_restore((60, 2400, 6))
    assert not record.verify_daily_restore((43, 2383, 6))
    assert record.verify_daily_restore((60, 2383, 6))
    assert not record.can_plan_daily_charge(app.ctx.current_instance_idx)


def test_full_activity_stops_before_training(daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch) -> None:
    app = daily_app
    app.ctx.controller.set_phases([{'frame': ('快捷手册-日常', '默认')}])
    monkeypatch.setattr(BackToNormalWorld, 'execute', lambda self: OperationResult(True))
    goto = MagicMock(return_value=app.round_success())
    monkeypatch.setattr(app, 'round_by_goto_screen', goto)
    result = _execute(app)
    assert result.success and result.status == '日常无需补电'
    goto.assert_called_once_with(screen_name='快捷手册-日常')
    stale = _ocr(
        ('今日最大活跃度', 430, 260, 180), ('400', 505, 300, 60),
        ('今日消耗60点电量', 837, 480, 220), ('进度：0/60', 848, 432, 125),
    )
    monkeypatch.setattr(app.ctx.ocr, 'run_ocr', lambda image: stale)
    monkeypatch.setattr('zzz_od.application.charge_plan.charge_plan_app.activity_points', lambda image, rect: 100)
    app.last_screenshot = app.ctx.controller.current_frame
    with fast_sleep(app):
        assert app.check_daily_charge().status == '复核耗电日常进度'
        assert app.check_daily_charge().status == '日常进度与已完成记录不符'
    assert app.run_record.daily_left == 0
    assert not app.ctx.controller.recorded_clicks


def test_one_battle_and_preserve_user_plan(daily_app: ChargePlanApp) -> None:
    app = daily_app
    app.run_record.daily_left = 40
    app._last_resources = (0, 0, 1)
    assert app._prepare_daily_plan()
    assert app._daily_plan.card_num == '2' and app._daily_plan.plan_times == 1
    assert app.current_plan.card_num == '5' and app.current_plan.plan_times == 3
    assert app._daily_charge.source == '以太电池'
    battle = MagicMock()
    battle.plan = app._daily_plan

    def finish() -> OperationResult:
        assert app.run_record.daily_charge == app._daily_charge
        app.config.add_plan_run_times(app._daily_plan)
        return OperationResult(True)

    battle.execute.side_effect = finish
    assert app._run_challenge(battle).is_success
    assert app.run_record.daily_charge is None
    assert app.current_plan.run_times == 1


def test_wait_for_activity_animation(daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch) -> None:
    app = daily_app
    daily = _ocr(
        ('今日最大活跃度', 430, 260, 180), ('400', 505, 300, 60),
        ('今日消耗60点电量', 837, 480, 220), ('进度：0/60', 848, 432, 125),
    )
    monkeypatch.setattr(app.ctx.ocr, 'run_ocr', lambda screen: daily)
    area = app.ctx.screen_loader.get_area('快捷手册', '活跃度奖励-4').rect
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    app.last_screenshot = screen
    with fast_sleep(app):
        for index, points in enumerate((200, 300, None, 300, 300)):
            screen.fill(0)
            if points is not None:
                for i in range(4):
                    x = area.center.x - (3 - i) * 273
                    y = area.center.y
                    reached = i * 100 < points
                    if i:
                        color = (96, 188, 60) if reached else (42, 42, 42)
                        cv2.line(screen, (x-245, y), (x-25, y), color, 16)
                    cv2.circle(screen, (x, y), 12, (96, 188, 60) if reached else (165, 165, 165), -1)
            result = app.check_daily_charge()
            assert result.is_success is (index == 4)
            if index < 4:
                assert app.run_record.daily_left == 0
        assert result.is_success and app.run_record.daily_left == 60
        assert not app.ctx.controller.recorded_clicks


def test_pending_survives_restart_and_wrong_instance(daily_app: ChargePlanApp) -> None:
    record = daily_app.run_record
    record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
    idx = daily_app.ctx.current_instance_idx
    assert not record.begin_daily_restore(idx + 1)
    assert record.begin_daily_restore(idx)
    record.reset_record()
    assert not record.begin_daily_restore(idx)
    assert not record.verify_daily_restore((60, 0, 1))
    assert not record.verify_daily_restore((1, 0, 0))
    assert record.verify_daily_restore((61, 0, 0))
    assert not record.begin_daily_restore(idx)
    record.daily_dt = '20000101'
    assert not record.begin_daily_restore(idx)
    assert not record.verify_daily_restore((60, 0, 0))


@pytest.mark.parametrize('change', ['fee', 'identity', 'inventory', 'count', 'activity', 'date', 'bad-card', 'done'])
def test_recheck_one_battle_before_dispatch(daily_app: ChargePlanApp, change: str) -> None:
    app = daily_app
    app._last_resources = (0, 0, 1)
    assert app._prepare_daily_plan()
    battle = MagicMock()
    battle.plan = app._daily_plan
    if change == 'fee':
        battle.plan.card_num = '2'
    elif change == 'identity':
        battle.plan = app.current_plan
    elif change == 'inventory':
        app._last_resources = (0, 60, 1)
    elif change == 'count':
        battle.plan.plan_times = 2
    elif change == 'activity':
        app.run_record.daily_left = 0
    elif change == 'date':
        app.run_record.daily_dt = '20000101'
    elif change == 'bad-card':
        battle.plan.card_num = '1/2'
    else:
        app.run_record.update('daily_charge_done_dt', app.run_record.daily_dt)
    assert app._run_challenge(battle).is_fail
    battle.execute.assert_not_called()
    assert 'daily_restore' not in app.run_record.data


def test_pending_restore_is_durable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def isolated_dir(*parts: str) -> str:
        target = tmp_path.joinpath(*parts)
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    def reopen() -> ChargePlanRunRecord:
        record = ChargePlanRunRecord(1)
        record.daily_dt = record.get_current_dt()
        record.daily_left = 60
        record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
        return record

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', isolated_dir)
    assert reopen().begin_daily_restore(1)
    assert not reopen().begin_daily_restore(1)
    assert not reopen().verify_daily_restore((60, 0, 1))
    assert not reopen().verify_daily_restore((0, 0, 0))
    assert reopen().verify_daily_restore((60, 0, 0))
    assert not reopen().begin_daily_restore(1)
    record = reopen()
    record.daily_left = 20
    assert record.can_plan_daily_charge(1)
    record.update('daily_charge_done_dt', record.daily_dt)
    assert not record.can_plan_daily_charge(1)
    assert not reopen().can_plan_daily_charge(1)
    monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: '20990101')
    assert reopen().can_plan_daily_charge(1)


def test_old_modes_do_not_spend_the_last_item(daily_app: ChargePlanApp) -> None:
    for mode in (RestoreChargeEnum.ETHER_ONLY, RestoreChargeEnum.BACKUP_ONLY, RestoreChargeEnum.BOTH):
        daily_app.config.update('restore_charge', mode.value.value, save=False)
        op = RestoreCharge(daily_app.ctx)
        assert not op._should_confirm_restore(1, 1)
        assert op._should_confirm_restore(2, 1)
        assert not op._should_confirm_restore(1, 2)


@pytest.mark.parametrize(('charge', 'reserve', 'cards', 'source'), [
    (20, 0, '1', None),
    (40, 0, '2', None),
    (59, 124, '2', None),
    (0, 20, '1', '储蓄电量'),
    (0, 60, '3', '储蓄电量'),
    (0, 19, '3', '以太电池'),
])
def test_affordable_cards_first(
    daily_app: ChargePlanApp, charge: int, reserve: int, cards: str, source: str | None,
) -> None:
    daily_app._last_resources = (charge, reserve, 1)
    daily_app.battery_charge = charge
    daily_app.backup_battery_charge = reserve
    assert daily_app._prepare_daily_plan()
    assert daily_app._daily_plan.card_num == cards
    budget = daily_app._daily_charge
    assert (budget.source if budget is not None else None) == source


def test_uncertain_restore_does_not_block_natural_charge(daily_app: ChargePlanApp) -> None:
    record = daily_app.run_record
    record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
    assert record.begin_daily_restore(daily_app.ctx.current_instance_idx)
    daily_app._last_resources = (0, 0, 1)
    assert not daily_app._prepare_daily_plan()
    daily_app._last_resources = (20, 0, 1)
    daily_app.battery_charge = 20
    assert daily_app._prepare_daily_plan()
    assert daily_app._daily_charge is None


@pytest.mark.parametrize('invalid', ['1/10', '1x', '×1', '1.0', '-1', '1 + 1', ''])
def test_quantity_must_be_plain_digits(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, invalid: str,
) -> None:
    op = RestoreCharge(daily_app.ctx)
    op.last_screenshot = daily_app.ctx.load_screen('恢复电量', '快捷使用')
    monkeypatch.setattr(daily_app.ctx.ocr, 'run_ocr_single_line', lambda image: invalid)
    assert op._get_amount_by_area('兑换数量-数字输入框') is None


def test_only_one_cell_when_confirmed(daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch) -> None:
    """用合成选框和 OCR 输入覆盖库存恰好为一、误选菲林、无按钮与同窗重复确认。"""
    ctx = daily_app.ctx
    record = daily_app.run_record
    record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
    op = RestoreCharge(ctx)
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    selected = _ocr(
        ('恢复电量', 900, 355, 120), ('使用后获得60点电量', 860, 406, 200),
        ('以太电池', 920, 608, 80), ('1', 955, 580, 10), ('菲林', 1080, 608, 40),
        ('取消', 798, 760, 60), ('确认', 1100, 760, 60),
    )
    monkeypatch.setattr(ctx.ocr, 'run_ocr', lambda image: selected)
    with fast_sleep(op):
        cv2.rectangle(op.last_screenshot, (1040, 450), (1160, 570), (255, 220, 0), 3)
        assert not op.confirm_charge_source().is_success
        assert not ctx.controller.recorded_clicks
        op.last_screenshot.fill(0)
        cv2.rectangle(op.last_screenshot, (900, 450), (1020, 570), (255, 220, 0), 3)
        assert op.confirm_charge_source().is_success
        quick = _ocr(('快捷使用', 596, 309, 120), ('以太电池×1', 790, 435, 180), ('兑换数量', 790, 610, 88))
        monkeypatch.setattr(ctx.ocr, 'run_ocr', lambda image: quick)
        monkeypatch.setattr(ctx.ocr, 'run_ocr_single_line', lambda image: '1')
        assert not op.confirm_restore_charge().is_success
        assert 'daily_restore' not in record.data
        quick.update(_ocr(('确认', 931, 737, 59)))
        for label in ('快捷使用', '兑换数量', '以太电池×1', '确认'):
            quick[label][0].confidence = .85
            assert not op.confirm_restore_charge().is_success
            quick[label][0].confidence = 1
        quick['确认'][0].x = 10
        assert not op.confirm_restore_charge().is_success
        quick['确认'][0].x = 931
        reset_running_state(ctx, op)
        assert not op.confirm_restore_charge().is_success
        enter_running_state(ctx)
        assert 'daily_restore' not in record.data
        assert op.confirm_restore_charge().is_success
        assert not op.confirm_restore_charge().is_success
        assert not op.confirm_after_restore().is_success
        assert len(ctx.controller.recorded_clicks) == 2
        assert record.verify_daily_restore((60, 0, 0))


def test_return_to_handbook_before_one_battle(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """实际执行体力计划与恢复节点。模拟手册数值和战斗结果，弹窗使用存档画面。"""
    app = daily_app
    ctx = app.ctx
    controller = ctx.controller
    app.current_plan.category_name = '区域巡防'
    handbook = [{'frame': ('快捷手册-日常', '默认')}]
    controller.set_phases(handbook)
    manual = controller.current_frame
    native_ocr = ctx.ocr.run_ocr
    states = []

    def daily_ocr(screen: np.ndarray, *args: object, **kwargs: object) -> dict[str, MatchResultList]:
        if screen is not manual:
            return native_ocr(screen, *args, **kwargs)
        return _ocr(
            ('今日最大活跃度', 430, 260, 180), ('400', 505, 300, 60),
            ('今日消耗60点电量', 837, 480, 220), ('进度：0/60', 848, 432, 125),
        )

    def resources(name: str, screen: np.ndarray) -> SimpleNamespace:
        assert name == '电量检测' and screen is manual
        return SimpleNamespace(ocr_result=_ocr(
            ('060/240' if states else '043/240', 110, 25, 120),
            ('2383' if states else '2400', 320, 25, 56), ('6', 477, 25, 16),
        ))

    def patrol(self: AreaPatrol) -> OperationResult:
        if not states:
            controller.set_phases([
                {'frame': ('恢复电量', '主弹窗'), 'exit': ('on_click_in', '恢复电量', '确认')},
                {'frame': ('恢复电量', '快捷使用'), 'exit': ('on_click_in', '恢复电量', '确认')},
                {'frame': ('恢复电量', '获得')},
            ])
            result = self.restore_charge()
            assert result.is_success and result.status == RestoreCharge.STATUS_VERIFY_DAILY
            assert len(controller.recorded_clicks) == 4
            controller.set_phases(handbook)
            states.append('补电')
            return OperationResult(True, result.status)
        assert states == ['补电']
        assert app.battery_charge == 60 and app.backup_battery_charge == 2383
        assert 'expected' not in app.run_record.data['daily_restore']
        assert app.current_plan.run_times == 0
        self.config.add_plan_run_times(self.plan)
        states.append('战斗')
        return OperationResult(True)

    monkeypatch.setattr(ctx.ocr, 'run_ocr', daily_ocr)
    monkeypatch.setattr(ctx.cv_service, 'run_pipeline', resources)
    monkeypatch.setattr(BackToNormalWorld, 'execute', lambda self: OperationResult(True))
    monkeypatch.setattr(TransportByCompendium, 'execute', lambda self: OperationResult(True))
    monkeypatch.setattr(AreaPatrol, 'execute', patrol)
    monkeypatch.setattr(app, 'round_by_goto_screen', MagicMock(return_value=app.round_success()))
    monkeypatch.setattr(
        'zzz_od.application.charge_plan.charge_plan_app.activity_points', lambda image, rect: 400 if len(states) == 2 else 300,
    )
    result = _execute(app)
    assert result.success and result.status == '日常无需补电'
    assert states == ['补电', '战斗']
    assert app.current_plan.run_times == 1


@pytest.mark.parametrize('category,mission', [
    ('合成电池', '合成电池'), ('实战模拟室', '代理人方案培养'), ('未知', '未知'),
])
def test_other_operations_cannot_borrow_budget(daily_app: ChargePlanApp, category: str, mission: str) -> None:
    daily_app.current_plan.category_name = category
    daily_app.current_plan.mission_type_name = mission
    daily_app._last_resources = (0, 0, 2)
    assert not daily_app._prepare_daily_plan()
    assert daily_app._daily_charge is None


@pytest.mark.parametrize('warning', [
    '支付', '支付 50', '确认进行支付', '补购', '消耗现金', '消耗菲林', '付 费', '购买', '合成数量', '道具处理',
    '付', '价格', '¥100',
])
def test_paid_overlay_never_confirms(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, warning: str,
) -> None:
    ctx = daily_app.ctx
    daily_app.run_record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
    op = RestoreCharge(ctx)
    op.last_screenshot = ctx.load_screen('恢复电量', '快捷使用')
    labels = _ocr(
        ('快捷使用', 596, 309, 120), ('以太电池×1', 790, 435, 180), ('兑换数量', 790, 610, 88),
        ('确认', 931, 737, 59), (warning, 860, 670, 200),
    )
    monkeypatch.setattr(ctx.ocr, 'run_ocr', lambda image: labels)
    monkeypatch.setattr(ctx.ocr, 'run_ocr_single_line', lambda image: '1')
    assert op.confirm_restore_charge().is_fail
    labels.pop('快捷使用')
    labels.update(_ocr(('获得', 930, 403, 60), ('电量', 940, 610, 40), ('60', 945, 580, 30)))
    assert op.confirm_after_restore().is_fail
    assert not ctx.controller.recorded_clicks
    assert 'daily_restore' not in daily_app.run_record.data


@pytest.mark.parametrize('other_mode', [RestoreChargeEnum.BOTH, RestoreChargeEnum.NONE])
def test_daily_mode_cannot_fall_back_to_default_group(
    daily_app: ChargePlanApp, other_mode: RestoreChargeEnum, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = daily_app.ctx
    daily_app.config.update('restore_charge', other_mode.value.value, save=False)
    app = ctx.run_context.get_application('charge_plan', ctx.current_instance_idx, 'daily_test')
    assert app.config is not daily_app.config
    monkeypatch.setattr(app.config, 'data', {'restore_charge': RestoreChargeEnum.DAILY.value.value})
    app.current_plan = ChargePlanItem(category_name='区域巡防')
    app._last_resources = (0, 0, 1)
    assert app._prepare_daily_plan()
    battle = AreaPatrol(ctx, app._daily_plan)

    def transition() -> OperationResult:
        assert battle.config is app.config
        restore = RestoreCharge(ctx)
        assert restore.config is app.config and restore._can_confirm_daily()
        app.config.update('restore_charge', RestoreChargeEnum.BOTH.value.value, save=False)
        assert RestoreCharge(ctx).click_charge_text().is_fail
        assert restore.click_charge_text().is_fail
        return OperationResult(False)

    monkeypatch.setattr(battle, 'execute', transition)
    assert app._run_challenge(battle).is_fail
    assert app.run_record.challenge_config is None and not app.run_record.daily_challenge
    assert not ctx.controller.recorded_clicks
