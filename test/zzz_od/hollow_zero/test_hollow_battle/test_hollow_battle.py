from unittest.mock import Mock

import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    FixtureController,
    enter_running_state,
    fast_sleep,
    reset_running_state,
)

from zzz_od.application.hollow_zero.withered_domain.withered_domain_run_record import (
    WitheredDomainRunRecord,
)
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.event.critical_stage import CriticalStage
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.hollow_zero.hollow_battle import HollowBattle


class TestHollowBattle:

    def test_period_reward_complete(self, test_context: TestContext):
        screen = test_context.get_test_image('with_reward.webp')
        op = HollowBattle(test_context)
        result = op.round_by_find_area(screen, '零号空洞-战斗', '通关-丁尼奖励')
        assert result.is_success is True

    @pytest.mark.parametrize(('entry', 'battle_result', 'has_reward', 'weekly_count'), [
        (HollowBattle, '普通战斗-完成', True, 1),
        (HollowBattle, '普通战斗-完成', False, 1),
        (CriticalStage, '普通战斗-完成', True, 1),
        (HollowBattle, '普通战斗-撤退', False, 0),
        (CriticalStage, '零号空洞-挑战结果', False, 0),
    ])
    def test_weekly_count(self, test_context, monkeypatch, entry, battle_result, has_reward, weekly_count):
        """两种战斗入口都只在最终通关时计一次，撤退和中间楼层不计。"""
        record = Mock()
        monkeypatch.setattr(test_context.run_context, 'get_run_record', Mock(return_value=record))
        monkeypatch.setattr(test_context, 'withered_domain', Mock())
        battle = Mock(with_distance_times=0, without_distance_times=10, last_check_end_result=battle_result)
        battle.check_battle_distance.return_value = None
        monkeypatch.setattr(test_context, 'auto_battle_context', battle)

        controller = FixtureController(test_context)
        screen = test_context.get_test_image('with_reward.webp')
        monkeypatch.setattr(controller, 'screenshot', lambda: (0, screen))
        monkeypatch.setattr(test_context, 'controller', controller)
        event = HollowZeroSpecialEvent.CRITICAL_STAGE_ENTRY.value.event_name
        monkeypatch.setattr(hollow_event_utils, 'check_event_text_and_run', lambda op, *_: op.round_success(event))

        def find_area(op, screen, name, area, **kwargs):
            if area in ('按键-普通攻击', '战斗结果-撤退') or (area == '通关-丁尼奖励' and has_reward):
                return op.round_success(area)
            return op.round_retry(area)

        monkeypatch.setattr(HollowBattle, 'round_by_find_area', find_area)
        monkeypatch.setattr(HollowBattle, 'round_by_find_and_click_area', find_area)
        monkeypatch.setattr(HollowBattle, 'round_by_ocr_and_click', lambda op, *a, **kw: op.round_success())
        monkeypatch.setattr(HollowBattle, 'save_screenshot', Mock())

        op = entry(test_context)
        enter_running_state(test_context)
        try:
            with fast_sleep(op):
                result = op.execute()
        finally:
            reset_running_state(test_context, op)

        assert result.success
        assert record.add_times.call_count == weekly_count
        record.add_daily_times.assert_not_called()
        if weekly_count:
            assert record.period_reward_complete is (not has_reward)

    def test_retry_weekly_count_after_save_error(self, tmp_path, monkeypatch):
        """保存失败后节点会重试，同一次通关只能增加一次周次数。"""
        path = str(tmp_path / 'record.yml')
        monkeypatch.setattr(WitheredDomainRunRecord, '_get_yaml_file_paths', lambda self: (path, path, None))
        record = WitheredDomainRunRecord(Mock())
        record.weekly_run_times = 3

        with monkeypatch.context() as patch:
            patch.setattr(record, 'save', Mock(side_effect=OSError('写入失败')))
            for _ in range(2):
                with pytest.raises(OSError):
                    record.add_times()
        record.add_times()

        assert record.weekly_run_times == 4
        assert WitheredDomainRunRecord(Mock()).weekly_run_times == 4
