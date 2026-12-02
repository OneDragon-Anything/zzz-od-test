"""screen_info 画面档测试。"""
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo


def test_upsert_area_inherits_screen_pc_alt() -> None:
    """upsert_area:外部构造的区域挂进画面时,pc_alt 取画面级(新增、同名替换两条路径都是)。

    pc_alt 是画面级标记,区域上的值只是运行时副本;外部构造的区域不带它,不抄的话锁光标画面上
    点击该区域不带 Alt 落空。普通画面上挂载后仍是 False——锁的是「抄画面级」,不是「置 True」。
    """
    locked = ScreenInfo({'screen_id': 'world', 'screen_name': '大世界', 'pc_alt': True})
    added = ScreenArea(area_name='地图', pc_rect=Rect(1, 1, 2, 2))
    assert locked.upsert_area(added) == 'inserted'
    assert added.pc_alt is True

    replaced = ScreenArea(area_name='地图', pc_rect=Rect(1, 1, 3, 3))
    assert locked.upsert_area(replaced) == 'updated'
    assert replaced.pc_alt is True

    normal = ScreenInfo({'screen_id': 'menu', 'screen_name': '菜单'})
    normal_added = ScreenArea(area_name='标题', pc_rect=Rect(1, 1, 2, 2))
    normal.upsert_area(normal_added)
    assert normal_added.pc_alt is False
