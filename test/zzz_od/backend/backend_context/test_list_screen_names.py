"""list_screen_names 的单元测试（ZzzBackendContext 直调）。

搭景与 mock 面见 screen_scene.py。ctx 未就绪时本方法与 create_screen 一起 raise 的用例在
test_create_screen.py（同一个 ctx 搭景，两条断言并一条用例）。
"""

from unittest.mock import MagicMock

from screen_scene import make_screen

from zzz_od.backend.backend_context import ZzzBackendContext


def test_list_screen_names_sorted() -> None:
    """返回全部画面名，按字符排序。"""
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    names = ['邮件', '主界面', '菜单', '战斗画面']
    ctx.screen_loader.screen_info_list = [make_screen(f's{i}', name) for i, name in enumerate(names)]

    assert ZzzBackendContext(ctx).list_screen_names() == sorted(names)
