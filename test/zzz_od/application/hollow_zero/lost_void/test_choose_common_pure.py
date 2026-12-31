"""LostVoidChooseCommon 候选排序、优先级来源与单选决策测试。

这两个方法不依赖画面/YOLO,只需 op 实例 + ctx.lost_void 配置。
- sort_candidates:排序 key = (is_primary_name, level_rank, center.x, center.y)。
- has_priority_rule:动态、配置一、配置二和战斗组均可独立生效。
"""

from unittest.mock import Mock

import pytest
from test.conftest import TestContext

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.application.hollow_zero.lost_void.context.lost_void_artifact import (
    LostVoidArtifact,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidChallengeConfig,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_artifact_pos import (
    LostVoidArtifactPos,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_choose_common import (
    LostVoidChooseCommon,
)


def _setup_op(test_context: TestContext) -> LostVoidChooseCommon:
    """加载藏品数据 + 挑战配置,返回 op 实例。"""
    test_context.lost_void.load_artifact_data()
    test_context.lost_void.load_challenge_config()
    return LostVoidChooseCommon(test_context)


def _make_pos(
    name: str, level: str, x1: int, is_primary: bool = True, category: str = '异常',
) -> LostVoidArtifactPos:
    """构造最小可用的 LostVoidArtifactPos(rect 宽 10,中心 x = x1+5)。"""
    art = LostVoidArtifact(category=category, name=name, level=level)
    return LostVoidArtifactPos(
        art=art, rect=Rect(x1, 0, x1 + 10, 10), is_primary_name=is_primary,
    )


# ---------------- sort_candidates ----------------

def test_sort_candidates_empty(test_context: TestContext) -> None:
    """空列表 -> 空列表。"""
    op = _setup_op(test_context)
    assert op.sort_candidates([]) == []


def test_sort_candidates_single(test_context: TestContext) -> None:
    """单元素 -> 原样返回。"""
    op = _setup_op(test_context)
    pos = _make_pos('x', 'S', 100)
    assert op.sort_candidates([pos]) == [pos]


def test_sort_candidates_order(test_context: TestContext) -> None:
    """排序优先级:is_primary_name > level(S<A<B) > center.x > center.y。

    构造:
    - pS: primary, S 级, x=100  -> key (0, 0, 105, 5)
    - pA: primary, A 级, x=50   -> key (0, 1, 55, 5)
    - pB_np: 非 primary, B 级    -> key (1, 2, 15, 5)
    期望顺序:[pS, pA, pB_np]
    """
    op = _setup_op(test_context)
    pS = _make_pos('S', 'S', 100, is_primary=True)
    pA = _make_pos('A', 'A', 50, is_primary=True)
    pB_np = _make_pos('B', 'B', 10, is_primary=False)

    result = op.sort_candidates([pB_np, pA, pS])
    assert result == [pS, pA, pB_np]


def test_sort_candidates_level_breaks_tie(test_context: TestContext) -> None:
    """同为 primary 时,按 level 排序:S < A < B。"""
    op = _setup_op(test_context)
    pB = _make_pos('B', 'B', 100, is_primary=True)
    pS = _make_pos('S', 'S', 100, is_primary=True)
    pA = _make_pos('A', 'A', 100, is_primary=True)
    result = op.sort_candidates([pB, pA, pS])
    assert [i.artifact.name for i in result] == ['S', 'A', 'B']


def test_sort_candidates_unknown_level_ranked_last(test_context: TestContext) -> None:
    """未知 level(非 S/A/B)rank=9,排在已知 level 之后。"""
    op = _setup_op(test_context)
    p_known = _make_pos('known', 'B', 100, is_primary=True)
    p_unknown = _make_pos('unk', '?', 100, is_primary=True)
    result = op.sort_candidates([p_unknown, p_known])
    assert result == [p_known, p_unknown]


# ---------------- has_priority_rule ----------------

@pytest.fixture
def priority_op(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidChooseCommon:
    """每个用例从空规则开始，避免修改会话中的配置和磁盘上的预设。"""
    cfg = LostVoidChallengeConfig('test', is_mock=True)
    monkeypatch.setattr(test_context.lost_void, 'challenge_config', cfg)
    monkeypatch.setattr(test_context.lost_void, 'dynamic_priority_list', [])
    return LostVoidChooseCommon(test_context)


def test_has_priority_rule_all_empty(priority_op: LostVoidChooseCommon) -> None:
    """四处优先级来源均空 -> False。"""
    assert priority_op.has_priority_rule() is False


def test_has_priority_rule_dynamic(priority_op: LostVoidChooseCommon) -> None:
    """dynamic_priority_list 非空 -> True。"""
    priority_op.ctx.lost_void.dynamic_priority_list.append('异常')
    assert priority_op.has_priority_rule() is True


def test_has_priority_rule_priority_1(priority_op: LostVoidChooseCommon) -> None:
    """artifact_priority 非空 -> True。"""
    priority_op.ctx.lost_void.challenge_config.artifact_priority = ['异常']
    assert priority_op.has_priority_rule() is True


def test_has_priority_rule_priority_2(priority_op: LostVoidChooseCommon) -> None:
    """artifact_priority_2 非空 -> True。"""
    priority_op.ctx.lost_void.challenge_config.artifact_priority_2 = ['异常']
    assert priority_op.has_priority_rule() is True


def test_battle_priority_cleared_between_runs(priority_op: LostVoidChooseCommon) -> None:
    cfg = priority_op.ctx.lost_void.challenge_config
    cfg.artifact_priority_in_battle.append('击破')
    assert priority_op.has_priority_rule()
    cfg.clear_artifact_priority_in_battle()
    assert not priority_op.has_priority_rule()


@pytest.mark.parametrize(('other_new', 'configured', 'expected_x'), [
    (False, False, 305),  # 仅战斗组生效，匹配右侧的「异常·击破」。
    (True, False, 105),   # NEW 仍优先。
    (False, True, 105),   # 配置中的类别仍排在战斗组之前。
])
def test_select_with_battle_priority(
    priority_op: LostVoidChooseCommon, monkeypatch: pytest.MonkeyPatch,
    other_new: bool, configured: bool, expected_x: int,
) -> None:
    op = priority_op
    cfg = op.ctx.lost_void.challenge_config
    cfg.artifact_priority_in_battle.append('击破')
    cfg.artifact_priority_new = True
    if configured:
        cfg.artifact_priority = ['通用']
    left = _make_pos('能量恢复器Ⅱ型', 'A', 100, category='通用')
    left.is_new = other_new
    right = _make_pos('爆裂试管', 'A', 300, category='异常·击破')
    click = Mock(return_value=True)
    monkeypatch.setattr(op.ctx.controller, 'click', click)
    monkeypatch.setattr(op.ctx.controller, 'screenshot', Mock(return_value=(0, None)))
    monkeypatch.setattr(op, 'get_artifact_pos', Mock(return_value=([left, right], [])))
    monkeypatch.setattr(op, '_get_chosen_count_from_confirm_button', Mock(side_effect=[0, 1]))

    assert op.select_by_layers(1)
    click.assert_called_once()
    assert click.call_args.args[0].x == expected_x
