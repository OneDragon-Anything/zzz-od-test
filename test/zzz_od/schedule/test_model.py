from datetime import datetime

import pytest

from zzz_od.schedule.model import Plan, Schedule


def test_weekly_rollover_and_untimed_children() -> None:
    monday = datetime(2026, 5, 4, 8)
    assert Plan(weekdays=(0,)).next_run(monday) == datetime(2026, 5, 11, 8)
    assert Plan(weekdays=(6, 2)).next_run(monday) == datetime(2026, 5, 6, 8)
    assert Plan(enabled=False).next_run(monday) is None
    assert Plan(parent_id=Plan().id).next_run(monday) is None


@pytest.mark.parametrize('plan', [
    Plan(weekdays=()), Plan(weekdays=(-1,)), Plan(at='24:00'), Plan(timeout=-1),
    Plan(parent_id=Plan().id), Plan(terminate=('*.exe',)), Plan(program='relative.bat'),
    Plan(after='unknown'), Plan(name=' '),
])
def test_invalid_plan_is_rejected(plan: Plan) -> None:
    with pytest.raises(ValueError):
        Schedule((plan,)).validate()
