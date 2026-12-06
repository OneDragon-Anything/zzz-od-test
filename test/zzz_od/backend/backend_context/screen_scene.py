"""backend_context/ 目录内各测试文件（ZzzBackendContext 直调 backend 方法）共用的搭景。

本模块文件名不匹配 ``test_*.py``，pytest 不收集；目录内的测试文件按裸模块名导入——pytest 默认的
prepend 导入模式会把测试文件所在目录加进模块搜索路径。

mock 面（不连游戏、不落盘、不出网）：ctx 用 MagicMock——screen_loader 是 MagicMock（save_screen
不写盘；create_screen 的画面目录 yml_file_dir 桩到 pytest 的 tmp_path，空加载器防线要读目录）、
controller 的截图返回预置 ndarray；time.sleep 与 screen_utils.get_match_screen_name 按模块命名空间
打桩（monkeypatch，用例结束自动还原）。画面 / area 用真实 ScreenInfo / ScreenArea，不用 MagicMock
冒充：pc_alt 这类布尔字段取到 MagicMock 恒为真值，断言 click 的 pc_alt 入参就不可靠。

返回口径（od-dev-write-backend skill §2.5）：前置校验失败 raise BackendNotReadyError，目标画面 /
入参校验失败 raise ScreenInfoError，成功返回 dataclass；导航中断（arrived=False）是带现场的业务
多态，不抛异常。
"""

from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo


def make_screen(screen_id: str, screen_name: str, *, pc_alt: bool = False, app_id: str = '',
                areas: list[ScreenArea] | None = None) -> ScreenInfo:
    """构造一个真实画面档；areas 直接挂上去，不经 ScreenInfo 加载时的 pc_alt 抄送。"""
    info = ScreenInfo({'screen_id': screen_id, 'screen_name': screen_name, 'pc_alt': pc_alt,
                       'app_id': app_id})
    info.area_list.extend(areas or [])
    return info
