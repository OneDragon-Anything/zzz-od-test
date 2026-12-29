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
from zzz_od.operation.compendium.combat_simulation import CombatSimulation
from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.deploy import Deploy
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
    for description in ('使用后获得60点电量', '使用后恢复60电量'):
        labels = {'快捷使用', '以太电池×1', '兑换数量', description}
        assert quote.quick_use(labels, 1, 1)
        assert not quote.quick_use(labels | {'60'}, 1, 1)
        assert not quote.quick_use(labels | {'是否消耗50兑换'}, 1, 1)
    for item in ['储蓄电量×1', '菲林×1', '以太电池×10', '以太电池']:
        assert not quote.quick_use({'快捷使用', item, '兑换数量'}, 1, 1)
    assert not quote.quick_use({'快捷使用', '以太电池×1', '兑换数量'}, 1, 2)


def test_actual_backup_quick_use_screenshot(test_context: TestContext) -> None:
    screen = test_context.load_screen('恢复电量', '快捷使用')
    labels = set(test_context.ocr.run_ocr(screen))
    quote = DailyCharge.plan((43, 2400, 6), 60)
    assert quote is not None and quote.quick_use(labels, 2400, 17)
    assert not quote.quick_use(labels, 2400, 18)
    for extra in ('是否消耗50兑换', '额外消耗50', '50', '补差', '追加支出'):
        assert not quote.quick_use(labels | {extra}, 2400, 17)


@pytest.mark.parametrize('warning', [
    '消耗50', '消耗 ５０', '是否消耗50兑换', '额外消耗50', '扣除50', '还需50', '加价50', '50兑换',
    '额外消耗', '是否消耗', '追加支出', '50', '５０', '1 3', '50.00', '消耗储蓄电量，可获得等额数量的电量。另需50',
])
def test_no_currency_name_still_requires_an_unambiguous_free_offer(warning: str) -> None:
    quote = DailyCharge.plan((7, 53, 1), 20)
    labels = {'快捷使用', '兑换数量', '储蓄电量×53', '确认', '消耗储蓄电量，可获得等额数量的电量。'}
    assert quote is not None and quote.quick_use(labels, 53, 13)
    assert not quote.quick_use(labels | {warning}, 53, 13)


@pytest.mark.parametrize('warning', ['消耗50', '50', '1', '17', '240', '是否消耗50兑换', '追加支出'])
def test_extra_label_in_the_last_frame_stops_confirmation(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, warning: str,
) -> None:
    ctx = daily_app.ctx
    record = daily_app.run_record
    record.daily_charge = DailyCharge.plan((43, 2400, 6), 60)
    op = RestoreCharge(ctx)
    op.last_screenshot = ctx.load_screen('恢复电量', '快捷使用')
    latest = op.last_screenshot.copy()
    read = ctx.ocr.run_ocr

    def injected(screen):
        labels = read(screen)
        if screen is latest:
            labels = dict(labels)
            labels.update(_ocr((warning, 945, 724, 48)))
        return labels

    monkeypatch.setattr(ctx.ocr, 'run_ocr', injected)
    monkeypatch.setattr(ctx.controller, 'screenshot', lambda **kw: (0, latest))
    assert op.confirm_restore_charge().is_fail
    assert not ctx.controller.recorded_clicks and not record.get('daily_restore')


@pytest.mark.parametrize('warning', ['是否消耗50兑换', '额外消耗50', '50'])
def test_source_rechecked_before_first_confirmation(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, warning: str,
) -> None:
    ctx = daily_app.ctx
    daily_app.run_record.daily_charge = DailyCharge.plan((43, 2400, 6), 60)
    op = RestoreCharge(ctx)
    op.last_screenshot = ctx.load_screen('恢复电量', '主弹窗')
    latest = op.last_screenshot.copy()
    read = ctx.ocr.run_ocr

    def injected(screen):
        labels = read(screen)
        if screen is latest:
            labels = {**labels, **_ocr((warning, 945, 724, 48))}
        return labels

    monkeypatch.setattr(ctx.ocr, 'run_ocr', injected)
    monkeypatch.setattr(ctx.controller, 'screenshot', lambda **kw: (0, latest))
    assert op.confirm_charge_source().is_fail
    assert not ctx.controller.recorded_clicks and not daily_app.run_record.get('daily_restore')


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


@pytest.mark.parametrize('damaged', [False, True])
def test_full_activity_stops_before_training(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, damaged: bool,
) -> None:
    app = daily_app
    if damaged:
        Path(app.run_record.file_path).write_bytes(b'daily_deploy: [')
    app.ctx.controller.set_phases([{'frame': ('快捷手册-日常', '默认')}])
    monkeypatch.setattr(BackToNormalWorld, 'execute', lambda self: OperationResult(True))
    goto = MagicMock(return_value=app.round_success())
    monkeypatch.setattr(app, 'round_by_goto_screen', goto)
    result = _execute(app)
    assert result.success and result.status == '日常无需补电'
    goto.assert_called_once_with(screen_name='快捷手册-日常')
    if damaged:
        assert not app.ctx.controller.recorded_clicks
        assert Path(app.run_record.file_path).read_bytes() == b'daily_deploy: ['
        return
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


@pytest.mark.parametrize(('left', 'progress', 'after', 'settled'), [
    (60, 0, 7, False), (40, 0, 7, False), (20, 0, 7, False), (60, 0, 8, False),
    (60, None, 7, False), (60, 20, None, False), (60, 20, 27, False),
    (60, 20, 7, True), (60, 20, 8, True), (40, 40, 7, True), (20, 60, 7, True),
    (60, 40, 7, False), (40, 20, 7, False), (60, 'changed', 7, False),
    (60, 'other', 7, False), (60, 'uncertain', 7, False),
    (60, 'claim', 7, False), (60, 'tomorrow', 7, False),
    (60, 'between', 7, False), (60, 'sensor', 7, False), (60, 'disk', 7, False),
])
def test_full_handbook_receipt(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch,
    left: int, progress: int | str | None, after: int | None, settled: bool,
) -> None:
    """满档结束日常，出战单据另按本场实际进度和余额结算。"""
    app, record = daily_app, daily_app.run_record
    idx = app.ctx.current_instance_idx
    monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: '20990101')
    record.daily_dt, record.daily_left = record.get_current_dt(), left
    monkeypatch.setattr(record, 'daily_cost', 20)
    monkeypatch.setattr(record, 'daily_resources', (27, 53, 1))
    assert record.begin_daily_deploy()
    original = record.get('daily_deploy').copy()
    monkeypatch.setattr(ChargePlanRunRecord, '_get_yaml_file_paths',
                        lambda self: (record.file_path, record.file_path, None))
    if progress == 'tomorrow':
        monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: '20990102')
    app.run_record = reopened = ChargePlanRunRecord(idx, 4)
    reopened.daily_dt = reopened.get_current_dt()
    app.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr('zzz_od.application.charge_plan.charge_plan_app.activity_points', lambda *_: 400)
    stock = {} if after is None else _ocr(
        (f'{after}/240', 110, 25, 120), ('53', 340, 25, 16), ('1', 477, 25, 16),
    )
    # 相邻两份单据的电量都在自然恢复 1 点的容差内。
    replacement = {**original, 'expected': [6, 53, 1]}

    def inventory(*_):
        if progress in ('sensor', 'disk'):
            writer = reopened if progress == 'sensor' else ChargePlanRunRecord(idx, 4)
            writer.update('daily_deploy', replacement)
        return SimpleNamespace(ocr_result=stock)

    monkeypatch.setattr(app.ctx.cv_service, 'run_pipeline', inventory)
    labels = _ocr(
        ('今日最大活跃度', 430, 260, 180), ('400', 505, 300, 60),
        ('领取' if progress == 'claim' else '活跃度已满', 670, 600, 125),
        ('今日消耗60点电量', 837, 480, 220),
    )
    if progress is not None:
        done = progress if isinstance(progress, int) else (0 if progress in ('claim', 'changed') else 20)
        text = f'进度：{done}/60'
        labels.update(_ocr((text, 1170 if progress == 'other' else 848, 432, 125)))
        if progress == 'uncertain':
            labels[text][0].confidence = .5
    monkeypatch.setattr(app.ctx.ocr, 'run_ocr', lambda *_: labels)
    with fast_sleep(app):
        assert app.check_daily_charge().status == '复核耗电日常进度'
        if progress == 'changed':
            labels.pop('进度：0/60')
            labels.update(_ocr(('进度：20/60', 848, 432, 125)))
        if progress == 'between':
            ChargePlanRunRecord(idx, 4).update('daily_deploy', replacement)
        assert app.check_daily_charge().status == '日常无需补电'
    assert reopened.daily_left == 0 and not app.ctx.controller.recorded_clicks
    latest = ChargePlanRunRecord(idx, 4)
    latest.daily_dt, latest.daily_left = latest.get_current_dt(), 60
    assert latest.get('daily_charge_done_dt') == latest.daily_dt
    expected = replacement if progress in ('sensor', 'disk', 'between') else original
    assert latest.get('daily_deploy') == ({**expected, 'settled': True} if settled else expected)
    assert not latest.can_plan_daily_charge(idx)
    if progress is None:
        # 再次启动时，同日已满也允许用补齐的进度核实原单。
        app.run_record, app._last_daily = latest, None
        labels.update(_ocr(('进度：20/60', 848, 432, 125)))
        with fast_sleep(app):
            assert app.check_daily_charge().status == '复核耗电日常进度'
            assert app.check_daily_charge().status == '日常无需补电'
        assert ChargePlanRunRecord(idx, 4).get('daily_deploy') == {**original, 'settled': True}
        assert not app.ctx.controller.recorded_clicks
    monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: '20990103')
    latest.daily_dt = latest.get_current_dt()
    latest.daily_left = 60
    assert latest.can_plan_daily_charge(idx) is (settled or progress is None)


def test_one_battle_and_preserve_user_plan(daily_app: ChargePlanApp) -> None:
    app = daily_app
    app.run_record.daily_left = 40
    app._last_resources = (0, 0, 1)
    assert app._prepare_daily_plan()
    assert app._daily_plan.card_num == '1' and app._daily_plan.plan_times == 1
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


@pytest.mark.parametrize('source', ['simulation', 'hunt'])
@pytest.mark.parametrize('result', [
    'sent', 'not-found', 'cancel', 'lost', 'receipt', 'write-failed', 'background-uncertain',
])
def test_daily_deploy_survives_restart(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, source: str, result: str,
) -> None:
    """同日未结算的出战不能先补电。未识别到按钮或明确拒绝点击时可以重试。"""
    app, run = daily_app, daily_app.ctx.run_context
    idx = app.ctx.current_instance_idx
    if source == 'hunt':
        app.current_plan.category_name = '恶名狩猎'
    else:
        app.current_plan.card_num = '1'
    cost = 60 if source == 'hunt' else 20
    app._last_resources = (cost, 0, 1)
    assert app._prepare_daily_plan() and app._daily_cost == cost
    monkeypatch.setattr(run, 'current_app_id', 'charge_plan')
    monkeypatch.setattr(run, 'current_instance_idx', idx)
    op = (NotoriousHunt(app.ctx, app._daily_plan, use_charge_power=True) if source == 'hunt'
          else Deploy(app.ctx))
    button = op.click_start if source == 'hunt' else op.deploy
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)

    def screenshot(**kw):
        if result == 'receipt':
            Path(app.run_record.file_path).write_bytes(b'daily_deploy: [')
        return 0, op.last_screenshot.copy()

    monkeypatch.setattr(app.ctx.controller, 'screenshot', screenshot)
    if result == 'background-uncertain':
        monkeypatch.setattr(app.ctx.controller, 'background_mode', True, raising=False)
    if result == 'write-failed':
        monkeypatch.setattr('os.replace', MagicMock(side_effect=PermissionError))
    monkeypatch.setattr(app.ctx.ocr, 'run_ocr', lambda image: _ocr(('出战', 1690, 1010, 78)))
    shown = app.round_retry() if result == 'not-found' else app.round_success()
    monkeypatch.setattr(op, 'round_by_find_area', lambda *a, **kw: shown)
    calls = []

    def click(*args, **kwargs):
        calls.append(1)
        if result in ('cancel', 'background-uncertain'):
            return app.round_retry()
        if result == 'lost':
            raise TimeoutError('点击后中断')
        op.node_clicked = True
        return app.round_success()

    monkeypatch.setattr(op, 'round_by_find_and_click_area', click)
    battle = MagicMock(plan=app._daily_plan)

    def interrupted() -> OperationResult:
        button()
        if result == 'sent':
            button()  # 出战动画中按钮尚未消失
        return OperationResult(False)

    battle.execute.side_effect = interrupted
    with fast_sleep(app):
        if result == 'lost':
            with pytest.raises(TimeoutError):
                app._run_challenge(battle)
        else:
            app._run_challenge(battle)
    if result == 'receipt':
        assert not calls
        assert Path(app.run_record.file_path).read_bytes() == b'daily_deploy: ['
        return
    assert len(calls) == (0 if result in ('not-found', 'write-failed') else 1)
    record = app.run_record
    record.reset_record()
    # 重新从磁盘加载，丢弃进程内的控制器和进度缓存。
    monkeypatch.setattr(ChargePlanRunRecord, '_get_yaml_file_paths',
                        lambda self: (record.file_path, record.file_path, None))
    restarted = ChargePlanRunRecord(idx, record.game_refresh_hour_offset)
    restarted.daily_dt, restarted.daily_left = record.daily_dt, 60
    app.run_record, app._last_fought_left = restarted, None
    app._last_resources = (0, 0, 1)
    sent = result in ('sent', 'lost', 'background-uncertain')
    assert app._prepare_daily_plan() is not sent
    if sent:
        assert not restarted.can_plan_daily_charge(idx)
        app._last_resources = (cost, 0, 1)
        assert not app._prepare_daily_plan()
        restarted.daily_left = 60 - cost + 1
        assert not app._prepare_daily_plan()
        if cost < 60:
            restarted.daily_left = 60 - cost
            app._last_resources = (0, 0, 1)
            assert app._prepare_daily_plan() and app._daily_charge is not None
        restarted.daily_left = 60
        restarted.daily_dt = '20010102'
        monkeypatch.setattr(restarted, 'get_current_dt', lambda: '20010102')
        assert app._prepare_daily_plan()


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


def test_ordinary_deployment_and_free_hunt_keep_existing_controls(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, run = daily_app, daily_app.ctx.run_context
    monkeypatch.setattr(run, 'current_app_id', 'charge_plan')
    monkeypatch.setattr(run, 'current_instance_idx', app.ctx.current_instance_idx)
    for mode in RestoreChargeEnum:
        app.config.update('restore_charge', mode.value.value, save=False)
        free = mode == RestoreChargeEnum.DAILY
        op = NotoriousHunt(app.ctx, app.current_plan, use_charge_power=False) if free else Deploy(app.ctx)
        press = MagicMock(return_value=op.round_success())
        monkeypatch.setattr(op, 'round_by_find_and_click_area', press)
        assert (op.click_start() if free else op.deploy()).is_success
        press.assert_called_once()
        assert 'daily_deploy' not in app.run_record.data


@pytest.mark.parametrize(('charge', 'reserve', 'cards', 'source'), [
    (20, 0, '1', None),
    (40, 0, '2', None),
    (59, 124, '2', None),
    (0, 20, '1', '储蓄电量'),
    (0, 60, '1', '储蓄电量'),
    (7, 53, '1', '储蓄电量'),
    (7, 23, '1', '储蓄电量'),
    (0, 19, '1', '以太电池'),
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
    if budget is not None:
        assert budget.quantity == (20 - charge if source == '储蓄电量' else 1)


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


@pytest.mark.parametrize('background', [False, True])
def test_only_one_cell_when_confirmed(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, background: bool,
) -> None:
    """用合成选框和 OCR 输入覆盖库存恰好为一、误选菲林、无按钮与同窗重复确认。"""
    ctx = daily_app.ctx
    record = daily_app.run_record
    record.daily_charge = DailyCharge.plan((0, 0, 1), 60)
    op = RestoreCharge(ctx)
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(ctx.controller, 'screenshot', lambda **kw: (0, op.last_screenshot.copy()))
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
        with monkeypatch.context() as cancelled:
            cancelled.setattr(ctx.controller, 'background_mode', background, raising=False)
            cancelled.setattr(ctx.controller, 'click', lambda *a, **kw: False)
            assert op.confirm_restore_charge().is_fail
            if background:
                assert not record.can_plan_daily_charge(ctx.current_instance_idx)
                assert not op.confirm_restore_charge().is_success
                return
            assert record.can_plan_daily_charge(ctx.current_instance_idx)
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
    '付', '价格', '¥100', '是否消耗50兑换', '消耗50', '额外消耗50', '50',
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


@pytest.mark.parametrize('kind', ['restore', 'deploy'])
@pytest.mark.parametrize('age', ['20000101', '20000107'])
def test_previous_day_still_needs_a_receipt(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, kind: str, age: str,
) -> None:
    app, record = daily_app, daily_app.run_record
    idx = app.ctx.current_instance_idx
    # 重启后换日，7 点电量与 23 点储蓄不能成为重复确认的依据。
    record.update('daily_' + kind, {'dt': age, 'left': 20, 'max_left': 0, 'expected': [7, 10, 1]})
    monkeypatch.setattr(ChargePlanRunRecord, '_get_yaml_file_paths',
                        lambda self: (record.file_path, record.file_path, None))
    restarted = ChargePlanRunRecord(idx, record.game_refresh_hour_offset)
    restarted.daily_dt, restarted.daily_left = restarted.get_current_dt(), 60
    app.run_record = restarted
    app._last_resources = (7, 23, 1)
    assert restarted.verify_daily_restore(app._last_resources) is (kind != 'restore')
    assert not app._prepare_daily_plan() and app._daily_charge is None
    app._last_resources = (20, 23, 1)
    assert app._prepare_daily_plan() and app._daily_charge is None
    # 单独的余额变化不能代替库存。核实原订单后才可补充新一场。
    app._last_resources = (8, 10, 1)
    assert restarted.verify_daily_restore(app._last_resources)
    assert app._prepare_daily_plan() and app._daily_charge.source == '以太电池'


@pytest.mark.parametrize('issue', ['button', 'price', 'crystal', 'inventory', 'quantity', 'pause', 'stop', 'day',
                                   'receipt'])
def test_no_confirmation_if_offer_changes_after_saving(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, issue: str,
) -> None:
    ctx, record = daily_app.ctx, daily_app.run_record
    record.daily_charge = DailyCharge.plan((0, 0, 1), 20)
    op = RestoreCharge(ctx)
    op.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    ocr = _ocr(('快捷使用', 596, 309, 120), ('以太电池×1', 790, 435, 180),
               ('兑换数量', 790, 610, 88), ('确认', 931, 737, 59))
    monkeypatch.setattr(ctx.controller, 'screenshot', lambda **kw: (0, op.last_screenshot.copy()))
    monkeypatch.setattr(ctx.ocr, 'run_ocr', lambda image: ocr)
    monkeypatch.setattr(ctx.ocr, 'run_ocr_single_line', lambda image: '1')
    save = record.begin_daily_restore

    def changed(idx: int) -> bool:
        assert save(idx)
        if issue == 'receipt':
            Path(record.file_path).write_bytes(b'daily_restore: [')
        elif issue == 'button':
            ocr['确认'][0].x += 40
        elif issue in ('price', 'crystal'):
            ocr.update(_ocr(('支付' if issue == 'price' else '消耗晶体', 500, 500, 40)))
        elif issue == 'inventory':
            ocr['以太电池×5'] = ocr.pop('以太电池×1')
        elif issue == 'quantity':
            monkeypatch.setattr(ctx.ocr, 'run_ocr_single_line', lambda image: '2')
        elif issue == 'pause':
            op.pause_start_time += 1
        elif issue == 'stop':
            monkeypatch.setattr(ctx.run_context, '_run_state', type(ctx.run_context._run_state).STOP)
        else:
            monkeypatch.setattr(record, 'get_current_dt', lambda: '20991231')
        return True

    monkeypatch.setattr(record, 'begin_daily_restore', changed)
    assert op.confirm_restore_charge().is_fail
    assert not ctx.controller.recorded_clicks
    if issue == 'receipt':
        assert Path(record.file_path).read_bytes() == b'daily_restore: ['
    else:
        assert not record.get('daily_restore', {})


@pytest.mark.parametrize('change', ['none', 'wrong', 'slot', 'gap', 'cost', 'balance', 'payment', 'overlay', 'stale'])
def test_daily_simulation_requires_the_selected_card_and_price(
    daily_app: ChargePlanApp, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    app = daily_app
    app._last_resources = (7, 53, 1)
    assert app._prepare_daily_plan() and app._daily_charge.quantity == 13
    op = CombatSimulation(app.ctx, app._daily_plan)
    op.config = app.config
    assert op.restore_charge().is_fail
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    if change != 'overlay':
        cv2.rectangle(image, (87, 484), (292, 584), (255, 230, 8), 3)
    op.last_screenshot = cv2.resize(image, (1920, 1080))

    def labels(frame):
        h, w = frame.shape[:2]
        if (h, w) == (1080, 1920):
            return _ocr(('购买', 50, 50, 100)) if change == 'payment' else {}
        if h == 36:
            return _ocr(('其他' if change == 'wrong' else op.plan.mission_name, 10, 5, 85))
        if h == 76:
            return _ocr(('RANDOM', 62, 31, 80), ('RANDOM', 300, 31, 80)) if change == 'slot' else _ocr(
                ('RANDOM', 300 if change == 'gap' else 62, 31, 80),
            )
        if h == 30:
            return _ocr(('下一步', 21, 2, 54))
        assert (h, w) == (100, 308)
        return _ocr(({'balance': '08/20', 'cost': '07/40'}.get(change, '07/20'), 90, 20, 100))

    monkeypatch.setattr(app.ctx.ocr, 'run_ocr', labels)
    monkeypatch.setattr(op, 'round_by_find_area', lambda *args: op.round_retry())
    click = MagicMock(return_value=op.round_success())
    monkeypatch.setattr(op, 'round_by_find_and_click_area', click)
    monkeypatch.setattr(app.ctx.controller, 'mouse_move', lambda *a: None, raising=False)

    def inspect() -> OperationResult:
        assert op.restore_charge().is_fail
        with fast_sleep(op):
            result = op.click_next()
        if change in ('none', 'stale'):
            assert not result.is_fail and click.call_count == 1
            assert op._daily_offer is app._daily_charge
            if change == 'stale':
                app.run_record.daily_charge = None
                assert op.restore_charge().is_fail
        else:
            assert result.is_fail
            click.assert_not_called()
            assert op.restore_charge().is_fail
        return OperationResult(False)

    monkeypatch.setattr(op, 'execute', inspect)
    app._run_challenge(op)
    assert not app.ctx.controller.recorded_clicks


@pytest.mark.parametrize('pending', ['待领取', '点击领取', '领取', '可领'])
def test_check_unclaimed_activity_first(pending: str) -> None:
    labels = _ocr(
        ('今日最大活跃度', 430, 260, 180), ('400', 505, 300, 60),
        ('今日消耗60点电量', 837, 480, 220), ('进度：0/60', 848, 432, 125), (pending, 670, 600, 125),
    )
    assert daily_charge_left(labels, activity=300) is None
    assert daily_charge_left(labels, activity=400) == 0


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
