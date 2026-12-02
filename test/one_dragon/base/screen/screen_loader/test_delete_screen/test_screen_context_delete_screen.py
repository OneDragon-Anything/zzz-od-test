"""ScreenContext.delete_screen 的单元测试：锁「磁盘文件删除失败后重试仍能删掉」。

delete_screen 先删分档文件、成功后才动内存记录。顺序反过来时，文件被占用导致 unlink 抛异常后
内存里已没有这条记录，重试会跳过 unlink 直接重写合并缓存——画面从缓存消失、分档文件却留在
磁盘上，以后从分档重建时画面又回来。
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from one_dragon.base.screen.screen_loader import ScreenContext


def _loader_with_screen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, screen_id: str = 'demo') -> ScreenContext:
    """搭一个画面目录在 tmp_path 的加载器，里面有一个画面和它的分档文件。

    Returns:
        加载器；分档文件在 tmp_path / <screen_id>.yml。
    """
    loader = ScreenContext()
    monkeypatch.setattr(type(loader), 'yml_file_dir', property(lambda _self: tmp_path))
    monkeypatch.setattr(type(loader), 'merge_yml_file_path', property(lambda _self: tmp_path / '_od_merged.yml'))
    loader._id_2_screen[screen_id] = MagicMock(screen_id=screen_id)
    (tmp_path / f'{screen_id}.yml').write_text('screen_id: demo\n', encoding='utf-8')
    return loader


def test_delete_screen_removes_file_and_record(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """正常删除：分档文件与内存记录都没了，合并缓存随之重写。"""
    loader = _loader_with_screen(monkeypatch, tmp_path)

    loader.delete_screen('demo')

    assert not (tmp_path / 'demo.yml').exists()
    assert 'demo' not in loader._id_2_screen
    assert (tmp_path / '_od_merged.yml').exists()


def test_delete_screen_retry_after_unlink_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """分档文件被占用导致第一次 unlink 抛异常：内存记录保持原样，占用解除后重试能真正删掉文件。

    不保持的话，重试时内存里已无此画面，unlink 被跳过、直接重写合并缓存——返回成功但
    分档文件留在磁盘上。
    """
    loader = _loader_with_screen(monkeypatch, tmp_path)
    real_unlink = Path.unlink
    busy = True

    def unlink_or_busy(self: Path, *args, **kwargs) -> None:
        if busy:
            raise PermissionError(13, '文件被占用（模拟编辑器锁住分档）')
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', unlink_or_busy)

    with pytest.raises(PermissionError):
        loader.delete_screen('demo')
    assert 'demo' in loader._id_2_screen  # 失败后内存记录原样保留,重试才会再走到 unlink
    assert (tmp_path / 'demo.yml').exists()

    busy = False  # 占用解除
    loader.delete_screen('demo')
    assert not (tmp_path / 'demo.yml').exists()
    assert 'demo' not in loader._id_2_screen
