"""zzz_codes 单测（码表契约判据；正本 = docs/develop/zzz/backend/mys.md
「码表与语义」节）。全部纯函数断言，零 IO 零网络。

锁的判据：
- 实测码域全命中：element 200-205/300、sub 1/2/4、profession 1-6、
  skill_type 0/1/2/3/5/6 逐码对表；
- sub 0/None/非 int → 空串（无特化主路径，不告警不落「未知」）；
- miss 兜底文案形态（未知元素(el=N) 等）+ warning 不抛异常；
- bool 是 int 子类的误判拒绝（el=True 不落 1 的真值）。
"""


from zzz_od.mys import zzz_codes
from zzz_od.mys.zzz_codes import (
    ELEMENT_TYPE_CN,
    PROFESSION_CN,
    SKILL_TYPE_CN,
    SUB_ELEMENT_TYPE_CN,
    resolve_element_cn,
    resolve_profession_cn,
    resolve_skill_type_cn,
    resolve_sub_element_cn,
)


class TestElementCn:

    def test_all_snapshot_codes_hit(self) -> None:
        """2026-11-26 实测取值域逐码命中。"""
        assert resolve_element_cn(200) == '物理'
        assert resolve_element_cn(201) == '火'
        assert resolve_element_cn(202) == '冰'
        assert resolve_element_cn(203) == '电'
        assert resolve_element_cn(204) == '风'
        assert resolve_element_cn(205) == '以太'
        assert resolve_element_cn(300) == '流明'

    def test_miss_falls_back(self) -> None:
        """新码走兜底文案，不抛异常（官方预占码位习惯）。"""
        assert resolve_element_cn(999) == '未知元素(el=999)'

    def test_non_int_falls_back(self) -> None:
        """非 int（含 bool 误判）不查表直接兜底。"""
        assert resolve_element_cn(None).startswith('未知元素')
        assert resolve_element_cn('205').startswith('未知元素')
        assert resolve_element_cn(True).startswith('未知元素')

    def test_table_covers_all_declared(self) -> None:
        """快照表无意外键（声明即全集）。"""
        assert set(ELEMENT_TYPE_CN.keys()) == {200, 201, 202, 203, 204, 205, 300}


class TestSubElementCn:

    def test_zero_and_none_mean_no_variant(self) -> None:
        """0/None = 无特化，空串主路径。"""
        assert resolve_sub_element_cn(0) == ''
        assert resolve_sub_element_cn(None) == ''

    def test_observed_variant_codes_hit(self) -> None:
        """2026-11-26 实测非零取值域 {1,2,4} 命中（雅烈霜/仪玄玄墨/叶瞬光凛刃）。"""
        assert resolve_sub_element_cn(1) == '烈霜'
        assert resolve_sub_element_cn(2) == '玄墨'
        assert resolve_sub_element_cn(4) == '凛刃'

    def test_miss_falls_back(self) -> None:
        assert resolve_sub_element_cn(3) == '未知变体(sub=3)'

    def test_table_covers_all_declared(self) -> None:
        assert set(SUB_ELEMENT_TYPE_CN.keys()) == {1, 2, 4}


class TestProfessionCn:

    def test_all_snapshot_codes_hit(self) -> None:
        """2026-11-26 实测取值域 1-6 逐码命中（角色归属实证）。"""
        assert resolve_profession_cn(1) == '强攻'
        assert resolve_profession_cn(2) == '击破'
        assert resolve_profession_cn(3) == '异常'
        assert resolve_profession_cn(4) == '支援'
        assert resolve_profession_cn(5) == '防护'
        assert resolve_profession_cn(6) == '命破'

    def test_miss_falls_back(self) -> None:
        """锋御等未实测新码走兜底，不猜码。"""
        assert resolve_profession_cn(7) == '未知特性(prof=7)'

    def test_table_covers_all_declared(self) -> None:
        assert set(PROFESSION_CN.keys()) == {1, 2, 3, 4, 5, 6}


class TestSkillTypeCn:

    def test_all_snapshot_codes_hit(self) -> None:
        """2026-11-26 实测取值域 {0,1,2,3,5,6} 逐码命中（title 首词实证）。"""
        assert resolve_skill_type_cn(0) == '普通攻击'
        assert resolve_skill_type_cn(1) == '特殊技'
        assert resolve_skill_type_cn(2) == '闪避'
        assert resolve_skill_type_cn(3) == '连携技'
        assert resolve_skill_type_cn(5) == '核心被动'
        assert resolve_skill_type_cn(6) == '快速支援'

    def test_unobserved_code_four_falls_back(self) -> None:
        """4 未观测（语义未知）——走兜底勿猜码。"""
        assert resolve_skill_type_cn(4) == '未知技能(type=4)'

    def test_table_covers_all_declared(self) -> None:
        assert set(SKILL_TYPE_CN.keys()) == {0, 1, 2, 3, 5, 6}


def test_module_is_pure_constants_and_functions() -> None:
    """模块纪律：除查表函数外不暴露可变状态（纯常量 + 纯函数）。"""
    callables = {
        name for name in dir(zzz_codes)
        if not name.startswith('_') and callable(getattr(zzz_codes, name))
    }
    assert callables <= {'resolve_element_cn', 'resolve_sub_element_cn',
                         'resolve_profession_cn', 'resolve_skill_type_cn'}
