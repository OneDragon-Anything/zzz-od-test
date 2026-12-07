from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from cv2.typing import MatLike

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.auto_battle.auto_battle_agent_context import AutoBattleAgentContext
from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
from zzz_od.game_data.agent import Agent, AgentTypeEnum, DmgTypeEnum, RareTypeEnum


class _FakeTemplateLoader:

    def __init__(self, existing_template_ids: set[str]) -> None:
        self.existing_template_ids: set[str] = existing_template_ids
        self.calls: list[tuple[str, str]] = []

    def get_template(self, sub_dir: str, template_id: str) -> object | None:
        self.calls.append((sub_dir, template_id))
        return object() if template_id in self.existing_template_ids else None


class _FakeTemplateMatcher:

    def __init__(self, hit_template_id: str) -> None:
        self.hit_template_id: str = hit_template_id
        self.calls: list[str] = []

    def match_template(
        self,
        source: MatLike,
        template_sub_dir: str,
        template_id: str,
        threshold: float = 0.5,
    ) -> SimpleNamespace:
        assert template_sub_dir == 'battle'
        assert threshold == 0.8
        self.calls.append(template_id)
        if template_id == self.hit_template_id:
            return SimpleNamespace(max=SimpleNamespace(confidence=0.9))
        return SimpleNamespace(max=None)


def _make_agent() -> Agent:
    return Agent(
        agent_id='synthetic_agent',
        agent_name='测试角色',
        rare_type=RareTypeEnum.A,
        agent_type=AgentTypeEnum.ATTACK,
        dmg_type=DmgTypeEnum.PHYSICAL,
        template_id_list=['missing', 'variant_a', 'variant_b'],
    )


def _make_auto_battle_context(
    template_loader: _FakeTemplateLoader,
    tm: _FakeTemplateMatcher,
) -> AutoBattleContext:
    context = object.__new__(AutoBattleContext)
    context.ctx = SimpleNamespace(template_loader=template_loader, tm=tm)
    return context


def _make_agent_context(
    template_loader: _FakeTemplateLoader,
    tm: _FakeTemplateMatcher,
) -> AutoBattleAgentContext:
    context = object.__new__(AutoBattleAgentContext)
    context.ctx = SimpleNamespace(template_loader=template_loader, tm=tm)
    return context


@pytest.mark.parametrize(
    ('method_name', 'prefix'),
    [
        ('_match_chain_agent_in', 'avatar_chain_'),
        ('_match_quick_assist_agent_in', 'avatar_quick_'),
    ],
    ids=['chain', 'quick_assist'],
)
def test_assist_match_falls_back_when_specific_template_missing(
    method_name: str,
    prefix: str,
) -> None:
    """上次命中的模板缺失时，连携和快速支援都继续扫描同一角色的其他变体。"""
    agent = _make_agent()
    template_loader = _FakeTemplateLoader({prefix + 'variant_a', prefix + 'variant_b'})
    tm = _FakeTemplateMatcher(prefix + 'variant_b')
    context = _make_auto_battle_context(template_loader, tm)

    result = getattr(context, method_name)(
        np.zeros((10, 10, 3), dtype=np.uint8),
        [(agent, 'missing')],
        Rect(0, 0, 10, 10),
    )

    assert result is agent
    assert template_loader.calls == [
        ('battle', prefix + 'missing'),
        ('battle', prefix + 'variant_a'),
        ('battle', prefix + 'variant_b'),
    ]
    assert tm.calls == [prefix + 'variant_a', prefix + 'variant_b']


@pytest.mark.parametrize(
    ('method_name', 'prefix'),
    [
        ('_match_chain_agent_in', 'avatar_chain_'),
        ('_match_quick_assist_agent_in', 'avatar_quick_'),
    ],
    ids=['chain', 'quick_assist'],
)
def test_assist_match_stops_after_specific_template_hit(
    method_name: str,
    prefix: str,
) -> None:
    """上次命中的模板命中后，不再扫描后续变体。"""
    agent = _make_agent()
    template_loader = _FakeTemplateLoader({prefix + 'variant_a', prefix + 'variant_b'})
    tm = _FakeTemplateMatcher(prefix + 'variant_a')
    context = _make_auto_battle_context(template_loader, tm)

    result = getattr(context, method_name)(
        np.zeros((10, 10, 3), dtype=np.uint8),
        [(agent, 'variant_a')],
        Rect(0, 0, 10, 10),
    )

    assert result is agent
    assert template_loader.calls == [('battle', prefix + 'variant_a')]
    assert tm.calls == [prefix + 'variant_a']


@pytest.mark.parametrize(
    ('is_front', 'prefix'),
    [(True, 'avatar_1_'), (False, 'avatar_2_')],
    ids=['front', 'backup'],
)
def test_agent_match_skips_missing_template_and_returns_same_agent(
    is_front: bool,
    prefix: str,
) -> None:
    """前台和后台识别都跳过缺失模板，并返回同一角色的其他可用变体。"""
    agent = _make_agent()
    template_loader = _FakeTemplateLoader({prefix + 'variant_a', prefix + 'variant_b'})
    tm = _FakeTemplateMatcher(prefix + 'variant_b')
    context = _make_agent_context(template_loader, tm)

    result_agent, result_template_id = context._match_agent_in(
        np.zeros((10, 10, 3), dtype=np.uint8),
        is_front,
        [(agent, 'missing')],
        Rect(0, 0, 10, 10),
    )

    assert result_agent is agent
    assert result_template_id == 'variant_b'
    assert template_loader.calls == [
        ('battle', prefix + 'missing'),
        ('battle', prefix + 'variant_a'),
        ('battle', prefix + 'variant_b'),
    ]
    assert tm.calls == [prefix + 'variant_a', prefix + 'variant_b']
