"""快捷手册的剧情提醒和普通传送是两次独立确认。"""

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import FixtureController, fast_sleep

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_round_result import OperationRoundResultEnum
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.application.notorious_hunt.notorious_hunt_app import NotoriousHuntApp
from zzz_od.operation.compendium.compendium_choose_mission_type import (
    CompendiumChooseMissionType,
)
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium

# 来自两帧实测 OCR 的文字和中心点。与画面配置独立，避免错配区域也能通过。
STORY = [
    ('提示', 959, 458),
    ('此关卡内的敌人和游戏剧情有较大关联，在未体验相关剧情的情况下进入关卡，有可能造成一定程度的剧', 946, 504),
    ('透，仍要进入该关卡吗？', 550, 533),
    ('不再提示', 974, 585),
    ('取消', 827, 694),
    ('确认', 1130, 693),
]
TELEPORT = [('是否立即传送？', 952, 523), ('取消', 827, 625), ('确认', 1130, 626)]


@pytest.fixture
def rows() -> list[tuple[str, int, int]]:
    return STORY.copy()


@pytest.fixture
def dialog(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
    rows: list[tuple[str, int, int]],
) -> FixtureController:
    controller = FixtureController(test_context)
    monkeypatch.setattr(test_context, 'controller', controller)

    def read(rect: Rect, **kwargs: object) -> list[OcrMatchResult]:
        return [
            OcrMatchResult(1, x - 10, y - 10, 20, 20, data=text)
            for text, x, y in rows
            if rect.x1 <= x < rect.x2 and rect.y1 <= y < rect.y2
        ]

    monkeypatch.setattr(test_context.ocr_service, 'get_ocr_result_list', read)
    return controller


@pytest.mark.parametrize('mission', ['新生之结·无名容盏', '代理人方案培养'])
def test_story_warning_requires_consent(
    test_context: TestContext, dialog: FixtureController, mission: str,
) -> None:
    target = test_context.compendium_service.get_mission_type_data('训练', '恶名狩猎', mission)
    op = CompendiumChooseMissionType(test_context, target)
    with fast_sleep(op):
        result = op.confirm()

    assert result.is_fail and '剧透' in result.status and '手动' in result.status
    assert dialog.recorded_clicks == []


@pytest.mark.parametrize(('prompt', 'expected'), [
    ('是否立即传送？', OperationRoundResultEnum.SUCCESS),
    ('是否消耗电量？', OperationRoundResultEnum.FAIL),
    ('是否购买？', OperationRoundResultEnum.RETRY),
])
def test_hunt_needs_the_teleport_question(
    test_context: TestContext, dialog: FixtureController, rows: list[tuple[str, int, int]],
    prompt: str, expected: OperationRoundResultEnum,
) -> None:
    rows[:] = [(prompt, 952, 523), *TELEPORT[1:]]
    target = test_context.compendium_service.get_mission_type_data('训练', '恶名狩猎', '代理人方案培养')
    op = CompendiumChooseMissionType(test_context, target)
    with fast_sleep(op):
        result = op.confirm()
    assert result.result == expected
    if result.is_success:
        assert result.status == '传送确认'
        assert [(p.x, p.y) for p in dialog.recorded_clicks] == [(1130, 626)]
    else:
        assert dialog.recorded_clicks == []


@pytest.mark.parametrize('mission', ['新生之结·无名容盏', '代理人方案培养'])
def test_opt_in_confirms_once_then_waits_for_teleport(
    test_context: TestContext, dialog: FixtureController, rows: list[tuple[str, int, int]],
    mission: str,
) -> None:
    target = test_context.compendium_service.get_mission_type_data('训练', '恶名狩猎', mission)
    op = CompendiumChooseMissionType(test_context, target, auto_confirm_story_warning=True)
    with fast_sleep(op):
        assert op.confirm().result == OperationRoundResultEnum.WAIT
        # 弹窗停留时不能再点或当成已传送，也不能碰「不再提示」。
        assert op.confirm().result == OperationRoundResultEnum.RETRY
        assert [(p.x, p.y) for p in dialog.recorded_clicks] == [(1130, 693)]
        rows[:] = TELEPORT
        result = op.confirm()

    assert result.is_success and result.status == '传送确认'
    assert [(p.x, p.y) for p in dialog.recorded_clicks] == [(1130, 693), (1130, 626)]


@pytest.mark.parametrize('partial', [
    STORY[:2] + STORY[3:],  # 没有进入关卡的询问
    STORY[:3] + STORY[4:],  # 没有「不再提示」
    STORY[:-1],  # 没有确认按钮
    STORY + TELEPORT,  # 过渡帧同时有两种提示
    [('是否消耗电量立即传送？', 952, 523), *TELEPORT[1:]],
])
def test_incomplete_or_ambiguous_prompt_never_clicks(
    test_context: TestContext, dialog: FixtureController, rows: list[tuple[str, int, int]],
    partial: list[tuple[str, int, int]],
) -> None:
    rows[:] = partial
    target = test_context.compendium_service.get_mission_type_data('训练', '恶名狩猎', '代理人方案培养')
    op = CompendiumChooseMissionType(test_context, target, auto_confirm_story_warning=True)
    with fast_sleep(op):
        assert not op.confirm().is_success
    assert dialog.recorded_clicks == []


def test_uncertain_story_click_stops(
    test_context: TestContext, dialog: FixtureController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = test_context.compendium_service.get_mission_type_data('训练', '恶名狩猎', '代理人方案培养')
    op = CompendiumChooseMissionType(test_context, target, auto_confirm_story_warning=True)
    monkeypatch.setattr(dialog, 'click', lambda *args, **kwargs: False)
    with fast_sleep(op):
        assert op.confirm().is_fail


def test_other_categories_keep_the_original_confirmation(
    test_context: TestContext, dialog: FixtureController, rows: list[tuple[str, int, int]],
) -> None:
    target = test_context.compendium_service.get_mission_type_data('训练', '区域巡防', '迅脊与裂爪')
    op = CompendiumChooseMissionType(test_context, target)
    rows[:] = TELEPORT[1:]  # 没识别到问题正文时，其他分类也沿用现有确认按钮。
    with fast_sleep(op):
        assert op.confirm().is_success
    assert [(p.x, p.y) for p in dialog.recorded_clicks] == [(1130, 626)]


@pytest.mark.parametrize('weekly', [False, True])
def test_only_the_active_hunt_group_can_opt_in(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch, dialog: FixtureController,
    rows: list[tuple[str, int, int]], weekly: bool,
) -> None:
    """从周本传送入口验证两层传参。跳过前置导航，真实执行弹窗确认。"""
    app = NotoriousHuntApp(test_context)
    app.next_plan = ChargePlanItem(category_name='恶名狩猎', mission_type_name='代理人方案培养')
    run = test_context.run_context
    group = application_const.DEFAULT_GROUP_ID if weekly else 'other'
    monkeypatch.setattr(run, 'current_group_id', group)
    monkeypatch.setitem(app.config.data, 'auto_confirm_story_warning', True)
    if not weekly:
        other = run.get_config(app.app_id, test_context.current_instance_idx, group)
        monkeypatch.setitem(other.data, 'auto_confirm_story_warning', False)

    def skip_navigation(op: TransportByCompendium) -> OperationResult:
        result = op.choose_mission_type()
        return OperationResult(result.is_success, result.status)

    def start_at_dialog(op: CompendiumChooseMissionType) -> OperationResult:
        with fast_sleep(op):
            result = op.confirm()
            if result.result == OperationRoundResultEnum.WAIT:
                rows[:] = TELEPORT
                result = op.confirm()
            return OperationResult(result.is_success, result.status)

    monkeypatch.setattr(TransportByCompendium, 'execute', skip_navigation)
    monkeypatch.setattr(CompendiumChooseMissionType, 'execute', start_at_dialog)
    # 共享快捷手册的其他调用方（如电量计划）不能继承周本授权。
    direct = TransportByCompendium(test_context, '训练', '恶名狩猎', '代理人方案培养')
    assert direct.choose_mission_type().is_fail
    assert not dialog.recorded_clicks

    result = app.transport()
    assert result.is_success is weekly
    assert len(dialog.recorded_clicks) == (2 if weekly else 0)
