from pathlib import Path
from types import SimpleNamespace

import pytest

from one_dragon.utils import os_utils
from zzz_od.gui.view.devtools.agent_template_generator_interface import (
    AgentTemplateGeneratorInterface,
)


def test_can_save_with_only_one_template() -> None:
    """单个变体只截一张模板也允许保存。"""
    interface = SimpleNamespace(agent_id='new_agent', crops=[object(), None, None, None, None, None])

    assert AgentTemplateGeneratorInterface._can_save(interface)


def test_can_save_requires_agent_id_and_template() -> None:
    """代理人名称和本次截图缺一不可。"""
    without_agent_id = SimpleNamespace(agent_id=None, crops=[object(), None, None, None, None, None])
    without_template = SimpleNamespace(agent_id='new_agent', crops=[None, None, None, None, None, None])

    assert not AgentTemplateGeneratorInterface._can_save(without_agent_id)
    assert not AgentTemplateGeneratorInterface._can_save(without_template)


def test_local_agent_ids_include_partial_non_battle_templates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """只有非战斗模板的变体也能出现在列表里，参考模板不会被当成角色。"""
    template_root = tmp_path / 'assets' / 'template'
    (template_root / 'hollow' / 'avatar_partial').mkdir(parents=True)
    (template_root / 'hollow' / 'avatar_hollow_template').mkdir()
    (template_root / 'battle' / 'avatar_1_template').mkdir(parents=True)
    monkeypatch.setattr(
        os_utils,
        'get_path_under_work_dir',
        lambda *parts: str(template_root / parts[-1]),
    )
    interface = SimpleNamespace(
        _agent_id_from_template_name=AgentTemplateGeneratorInterface._agent_id_from_template_name,
    )

    assert AgentTemplateGeneratorInterface._local_agent_ids(interface) == ['partial']
