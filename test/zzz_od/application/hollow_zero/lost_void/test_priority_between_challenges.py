"""只在确认通关回到入口时清掉上一局的临时优先级。"""
from unittest.mock import Mock, patch

import pytest
from test.conftest import TestContext

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.application.hollow_zero.lost_void.context.lost_void_artifact import (
    LostVoidArtifact,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_app import LostVoidApp
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidChallengeConfig,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_artifact_pos import (
    LostVoidArtifactPos,
)


@pytest.fixture
def app(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> LostVoidApp:
    lv = test_context.lost_void
    cfg = LostVoidChallengeConfig('test', is_mock=True)
    monkeypatch.setattr(lv, 'challenge_config', cfg)
    monkeypatch.setattr(lv, 'dynamic_priority_list', [])
    monkeypatch.setattr(lv, 'dynamic_abandon_list', [])
    monkeypatch.setattr(lv, 'priority_updated', True)
    op = LostVoidApp(test_context)
    op.run_record = Mock()
    return op


def test_second_challenge_uses_current_gear(app: LostVoidApp) -> None:
    lv = app.ctx.lost_void
    cfg = lv.challenge_config
    first = LostVoidArtifactPos(LostVoidArtifact('终结', '养气香囊', 'A'), Rect(400, 450, 600, 500))
    second = LostVoidArtifactPos(LostVoidArtifact('异常·击破', '爆裂试管', 'A'), Rect(1100, 450, 1300, 500))
    assert lv.remove_overlapping_artifacts([first, second]) == [first, second]
    cfg.artifact_priority_in_battle.append('终结')
    assert lv.get_artifact_by_priority([first, second], 1) == [first]

    with patch.object(app, '_wait_for_lost_void_entry', return_value=app.round_success()):
        assert app.after_complete().is_success

    cfg.artifact_priority_in_battle.append('击破')
    assert lv.get_artifact_by_priority([first, second], 1) == [second]
    assert cfg.artifact_priority_in_battle == ['击破']


@pytest.mark.parametrize('back_at_entry', [False, True])
def test_keep_config_and_only_clear_after_entry_confirmed(app: LostVoidApp, back_at_entry: bool) -> None:
    lv = app.ctx.lost_void
    cfg = lv.challenge_config
    cfg.artifact_priority = ['通用']
    cfg.artifact_priority_2 = ['机敏']
    cfg.artifact_priority_in_battle.extend(['击破', '防护'])
    lv.dynamic_priority_list.append('终结')
    lv.dynamic_abandon_list.append('异常')
    result = app.round_success() if back_at_entry else app.round_retry()
    with patch.object(app, '_wait_for_lost_void_entry', return_value=result):
        assert app.after_complete().is_success == back_at_entry

    assert cfg.artifact_priority == ['通用']
    assert cfg.artifact_priority_2 == ['机敏']
    assert cfg.artifact_priority_in_battle == ([] if back_at_entry else ['击破', '防护'])
    assert lv.dynamic_priority_list == ([] if back_at_entry else ['终结'])
    assert lv.dynamic_abandon_list == ([] if back_at_entry else ['异常'])
    assert lv.priority_updated == (not back_at_entry)
    assert app.run_record.add_complete_times.call_count == int(back_at_entry)
