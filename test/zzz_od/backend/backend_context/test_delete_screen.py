"""delete_screen 的单元测试（ZzzBackendContext 直调）；另含 get_screen_detail / delete_screen 两个工具在
create_mcp_server 里的标注断言。

ctx 未就绪时 delete_screen 与 get_screen_detail 一并 raise 的用例在 test_get_screen_detail.py
（同一个 ctx 搭景，两条断言并一条用例）。

两副加载器现场：
- MagicMock 加载器（screen_scene.py 的 mock 面）：锁回执、传给加载器的是画面 ID、拒绝时不调加载器。
  get_screen 按画面名返回真实画面档。
- 真加载器：delete_screen 是破坏性工具，到底删了哪些文件、重写了什么、删完之后画面识别还正不正常，
  MagicMock 锁不住——用 ``_TmpScreenContext`` 把画面目录指到 pytest 的 tmp_path，读写全部落在 tmp_path。
  这两条同时是 backend 工具与公共包加载器之间的契约测试。
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import yaml
from screen_scene import make_screen

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext
from zzz_od.backend.backend_context import (
    ScreenInfoError,
    ZzzBackendContext,
)
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import ScreenDeleteResult


class _TmpScreenContext(ScreenContext):
    """画面目录指到临时目录的真实 ScreenContext（合并缓存路径与分档路径都由 yml_file_dir 派生）。"""

    def __init__(self, yml_file_dir: Path) -> None:
        super().__init__()
        self._yml_file_dir = yml_file_dir

    @property
    def yml_file_dir(self) -> Path:
        return self._yml_file_dir


def _area(area_name: str, goto_list: list[str] | None = None) -> ScreenArea:
    """纯定位区域（无识别特征），可带跳转边。"""
    return ScreenArea(area_name=area_name, pc_rect=Rect(100, 200, 300, 400), goto_list=goto_list)


def _mock_backend(*screens: ScreenInfo) -> ZzzBackendContext:
    """MagicMock 加载器的 backend：画面表按 screens 给，get_screen 按画面名返回画面档。"""
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    ctx.screen_loader.screen_info_list = list(screens)
    ctx.screen_loader.get_screen.side_effect = {s.screen_name: s for s in screens}.__getitem__
    ctx.screen_loader.current_screen_name = None
    ctx.screen_loader.last_screen_name = None
    return ZzzBackendContext(ctx)


def _real_loader_ctx(tmp_path: Path, *screens: ScreenInfo) -> MagicMock:
    """真加载器的 ctx：画面目录 = tmp_path 下的独立子目录，screens 经 save_screen 落盘（分档 yml + 合并缓存）。

    画面目录用独立子目录：pytest 的 tmp_path 根下还有调试截图隔离夹具建的 debug_images，
    用例要断言画面目录的文件清单。识别服务全部返回「没命中」：画面识别抛不抛异常只取决于
    加载器的记录与画面表，不取决于识别结果。
    """
    yml_file_dir = tmp_path / 'screen_info'
    yml_file_dir.mkdir()
    loader = _TmpScreenContext(yml_file_dir)
    assert loader.reload(from_separated_files=True)
    for screen in screens:
        assert loader.save_screen(screen)
    ctx = MagicMock(name='ZContext')
    ctx.ready_for_application = True
    ctx.screen_loader = loader
    ctx.ocr_service.get_ocr_result_list.return_value = []
    ctx.tm.crop_and_match_template.return_value = SimpleNamespace(max=None)
    return ctx


def _merged_screen_names(yml_file_dir: Path) -> list[str]:
    """合并缓存里的画面名列表（加载器 save 用内存里的画面表全量重写它）。"""
    with (yml_file_dir / '_od_merged.yml').open(encoding='utf-8') as file:
        return [data['screen_name'] for data in yaml.safe_load(file)]


def _loader_screen_names(ctx: MagicMock) -> list[str]:
    """加载器内存画面表里的画面名列表。"""
    return [s.screen_name for s in ctx.screen_loader.screen_info_list]


# ===== 成功回执 =====


def test_delete_screen_returns_receipt_and_passes_screen_id() -> None:
    """成功回执：返回被删画面的 ID / 画面名 / area 数；传给加载器的是画面 ID（加载器按 ID 删），不是画面名。"""
    backend = _mock_backend(
        make_screen('mail', '邮件', areas=[_area('标题'), _area('按钮-返回'), _area('图标')]),
        make_screen('menu', '菜单', areas=[_area('标题')]),
    )

    result = backend.delete_screen('邮件')

    assert result == ScreenDeleteResult(screen_id='mail', screen_name='邮件', removed_area_count=3)
    backend.ctx.screen_loader.delete_screen.assert_called_once_with('mail')


# ===== 异常通道 =====


def test_delete_screen_rejected_while_referenced() -> None:
    """引用方拒绝：别的画面的 goto_list 还指向它时 raise，列出排序后的「画面名.区域名」与处置步骤，不调加载器。"""
    backend = _mock_backend(  # 画面表顺序（菜单在子画面前）与排序结果相反：锁结果是真的排过序，不是沿用画面表顺序
        make_screen('mail', '邮件', areas=[_area('标题')]),
        make_screen('menu', '菜单', areas=[_area('标题'), _area('按钮-邮件', goto_list=['邮件'])]),
        make_screen('sub', '子画面', areas=[_area('按钮-返回', goto_list=['菜单', '邮件'])]),
    )

    with pytest.raises(ScreenInfoError) as exc_info:
        backend.delete_screen('邮件')

    msg = str(exc_info.value)
    assert '画面仍被跳转边引用,未删除' in msg
    assert "['子画面.按钮-返回', '菜单.按钮-邮件']" in msg  # 「画面名.区域名」、排序；不引用的区域不进列表
    assert '先用 get_screen_detail 读回这些画面' in msg  # 处置句两处承重：先读回、整体覆盖的警示
    assert '整体覆盖' in msg
    backend.ctx.screen_loader.delete_screen.assert_not_called()


def test_delete_screen_ignores_self_reference() -> None:
    """自引用不算引用方：目标画面自己的区域 goto_list 指向自己、没有别的引用方——正常删除（这些边随画面消失）。"""
    backend = _mock_backend(
        make_screen('manual', '快捷手册', areas=[_area('按钮-切换', goto_list=['快捷手册'])]))

    result = backend.delete_screen('快捷手册')

    assert result == ScreenDeleteResult(screen_id='manual', screen_name='快捷手册', removed_area_count=1)
    backend.ctx.screen_loader.delete_screen.assert_called_once_with('manual')


def test_delete_screen_unknown_name_raises() -> None:
    """画面名未找到：加载器的裸 Exception 包装成 ScreenInfoError，不调加载器。"""
    backend = _mock_backend(make_screen('menu', '菜单'))
    backend.ctx.screen_loader.get_screen.side_effect = Exception('未找到画面: 不存在的画面')  # 真实加载器未找到抛的裸异常

    with pytest.raises(ScreenInfoError, match='画面名未找到'):
        backend.delete_screen('不存在的画面')

    backend.ctx.screen_loader.delete_screen.assert_not_called()


# ===== 真加载器：文件效果与加载器状态 =====


def test_delete_screen_file_effects(tmp_path: Path) -> None:
    """真加载器：被引用时拒绝，磁盘与内存都不动；删孤立画面时删分档、重写合并缓存，别的分档逐字不变。"""
    ctx = _real_loader_ctx(
        tmp_path,
        make_screen('referenced', '被引用画面', areas=[_area('标题'), _area('按钮-返回')]),
        make_screen('referrer', '引用方画面', areas=[_area('按钮-前往', goto_list=['被引用画面'])]),
        make_screen('orphan', '孤立画面', areas=[_area('标题')]),
    )
    backend = ZzzBackendContext(ctx)
    screen_dir = ctx.screen_loader.yml_file_dir
    names_before = _merged_screen_names(screen_dir)
    loader_names_before = _loader_screen_names(ctx)
    referrer_yml_before = (screen_dir / 'referrer.yml').read_bytes()

    # 段一：「引用方画面」的跳转边还指着它，拒绝（文案里的「画面名.区域名」连分隔符一起锁）
    with pytest.raises(ScreenInfoError, match=r'引用方画面\.按钮-前往'):
        backend.delete_screen('被引用画面')

    assert sorted(p.name for p in screen_dir.iterdir()) == [
        '_od_merged.yml', 'orphan.yml', 'referenced.yml', 'referrer.yml']
    assert _merged_screen_names(screen_dir) == names_before
    assert _loader_screen_names(ctx) == loader_names_before

    # 段二：「孤立画面」没有入边，删除成功
    result = backend.delete_screen('孤立画面')

    assert result == ScreenDeleteResult(screen_id='orphan', screen_name='孤立画面', removed_area_count=1)
    assert not (screen_dir / 'orphan.yml').exists()
    assert _merged_screen_names(screen_dir) == [n for n in names_before if n != '孤立画面']
    assert _loader_screen_names(ctx) == [n for n in loader_names_before if n != '孤立画面']
    assert (screen_dir / 'referrer.yml').read_bytes() == referrer_yml_before


def test_delete_screen_clears_loader_screen_records(tmp_path: Path) -> None:
    """真加载器：删的是加载器记着的当前 / 上一个画面时，只清指向它的那条记录；删完之后画面识别不出错。"""
    # 第三个画面不删且带一条 id_mark 文本区域：删完后加载器非空，末尾那次识别的全量扫描才会真的遍历剩下的
    # 画面并做一次匹配；加载器为空时全量扫描空转，识别不抛说明不了什么
    ctx = _real_loader_ctx(
        tmp_path,
        make_screen('a', 'A'),
        make_screen('b', 'B'),
        make_screen('c', 'C', areas=[
            ScreenArea(area_name='标题', text='标题', id_mark=True, pc_rect=Rect(100, 200, 300, 400))]),
    )
    backend = ZzzBackendContext(ctx)
    loader = ctx.screen_loader
    loader.update_current_screen_name('A')
    loader.update_current_screen_name('B')  # 当前 B、上一个 A

    backend.delete_screen('B')

    assert loader.current_screen_name is None
    assert loader.last_screen_name == 'A'  # 只清指向被删画面的那一条

    backend.delete_screen('A')

    assert loader.current_screen_name is None
    assert loader.last_screen_name is None
    # 记录还指向已删画面时，识别在第一个节点就取不到画面档、抛裸异常；清空后退回全量扫描，不抛
    screen_utils.get_match_screen_name(ctx, np.zeros((4, 4, 3), dtype=np.uint8))


# ===== MCP 工具标注 =====


def test_tool_annotations() -> None:
    """get_screen_detail 是观察类工具，标 read_only；delete_screen 不可逆，标 destructive 且不标 read_only。"""
    tools = create_mcp_server(MagicMock(name='ZzzBackendContext'))._tool_manager._tools

    assert tools['get_screen_detail'].annotations.read_only_hint is True
    assert tools['delete_screen'].annotations.destructive_hint is True
    assert tools['delete_screen'].annotations.read_only_hint is not True


def test_failed_area_changes_do_not_leak_into_next_save(tmp_path: Path) -> None:
    """不可写的分档不能让区域增删污染查询或下次保存。"""
    ctx = _real_loader_ctx(tmp_path, make_screen('home', '首页', areas=[_area('保留')]))
    backend = ZzzBackendContext(ctx)
    path = ctx.screen_loader.get_yml_file_path('home')
    path.rename(path.with_suffix('.bak'))
    path.mkdir()
    with pytest.raises(ScreenInfoError):
        backend.upsert_screen_area('首页', '失败', [1, 2, 3, 4])
    with pytest.raises(ScreenInfoError):
        backend.delete_screen_area('首页', '保留')
    assert [a.area_name for a in ctx.screen_loader.get_screen('首页').area_list] == ['保留']

    path.rmdir()
    path.with_suffix('.bak').rename(path)
    backend.upsert_screen_area('首页', '成功', [1, 2, 3, 4])
    assert [a['area_name'] for a in yaml.safe_load(path.read_bytes())['area_list']] == ['保留', '成功']
