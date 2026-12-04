"""CityFundRunRecord 丽都城募运行记录测试。

覆盖:
- ``record_period_end``:按剩余时间记录本期结束时间。
- ``is_in_period_gap``:两期之间空档期的判断(没有记录 / 离结束还早 / 容差内 / 空档中 / 超过最长空档)。
"""
import pytest

from zzz_od.application.city_fund.city_fund_run_record import (
    MAX_PERIOD_GAP_SECONDS,
    PERIOD_END_TOLERANCE_SECONDS,
    CityFundRunRecord,
)

_DAY = 24 * 3600
_NOW = 1_800_000_000.0  # 固定的当前时间 不依赖运行时刻


@pytest.fixture
def record() -> CityFundRunRecord:
    """实例 99 的运行记录 每个用例开始前清空结束时间"""
    r = CityFundRunRecord(instance_idx=99)
    r.period_end_time = 0
    return r


class TestCityFundRunRecord:
    """丽都城募运行记录测试。"""

    def test_record_period_end(self, record: CityFundRunRecord) -> None:
        """结束时间 = 当前时间 + 剩余秒数。"""
        record.record_period_end(15 * _DAY, _NOW)
        assert record.period_end_time == _NOW + 15 * _DAY

    def test_no_record_is_not_gap(self, record: CityFundRunRecord) -> None:
        """没有记录过结束时间 → 不算空档期(保持原来的报错)。"""
        assert not record.is_in_period_gap(_NOW)

    @pytest.mark.parametrize(
        ('end_offset', 'expected'),
        [
            (3 * _DAY, False),
            (PERIOD_END_TOLERANCE_SECONDS + 1, False),
            (PERIOD_END_TOLERANCE_SECONDS, True),
            (12 * 3600, True),
            (0, True),
            (-2 * _DAY, True),
            (-MAX_PERIOD_GAP_SECONDS + 1, True),
            (-MAX_PERIOD_GAP_SECONDS, False),
            (-8 * _DAY, False),
        ],
        ids=[
            '离结束还有3天',
            '刚超出容差',
            '刚进入容差',
            '离结束还有半天',
            '刚好结束',
            '结束2天',
            '快到最长空档',
            '刚好到最长空档',
            '结束8天',
        ],
    )
    def test_is_in_period_gap(self, record: CityFundRunRecord, end_offset: int, expected: bool) -> None:
        """结束时间 = 当前时间 + end_offset 时 是否算空档期。"""
        record.period_end_time = _NOW + end_offset
        assert record.is_in_period_gap(_NOW) == expected
