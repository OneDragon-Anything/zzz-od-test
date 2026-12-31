"""截图写入中文工作目录，不依赖 OpenCV 对系统代码页的支持。"""
from pathlib import Path

import cv2
import numpy as np
import pytest

from one_dragon.utils import cv2_utils, debug_utils, os_utils
from one_dragon.utils.debug_utils import save_debug_image
from zzz_od.backend.backend_context import _save_screenshot


@pytest.fixture
def image_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / '一条龙 测试'
    root.mkdir()
    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', lambda *args: str(root.joinpath(*args)))
    # conftest 默认替换整个保存函数。这里直接调用导入的原函数，只把目录指向 tmp_path。
    monkeypatch.setattr(debug_utils, 'get_debug_image_dir_path', lambda: str(root))
    # 跨平台复现 Windows 上 imwrite 拒绝非 ASCII 路径。
    monkeypatch.setattr(cv2, 'imwrite', lambda *_args, **_kwargs: False)
    return root


@pytest.mark.parametrize('backend', [True, False])
def test_screenshot_round_trip(image_dir: Path, backend: bool) -> None:
    rgb = np.full((16, 20, 3), [227, 23, 90], dtype=np.uint8)
    if backend:
        saved = Path(_save_screenshot(rgb))
    else:
        name = save_debug_image(rgb, file_name='现场截图')
        assert name == '现场截图'
        saved = Path(debug_utils.get_debug_image_path(name))
    assert saved.is_file() and saved.is_relative_to(image_dir)
    np.testing.assert_array_equal(cv2_utils.read_image(str(saved)), rgb)


def test_failed_write_does_not_return_a_partial_screenshot(
    image_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenBuffer:
        def tofile(self, filename: str) -> None:
            Path(filename).write_bytes(b'partial')
            raise OSError('disk full')

    monkeypatch.setattr(cv2, 'imencode', lambda *_args: (True, BrokenBuffer()))
    rgb = np.zeros((16, 20, 3), dtype=np.uint8)
    with pytest.raises(RuntimeError, match='截图写盘失败') as failure:
        _save_screenshot(rgb)
    assert isinstance(failure.value.__cause__, OSError)
    # 调试图仍按原来的尽力写入约定处理，不能掩盖原始故障。
    assert save_debug_image(rgb, file_name='调试图') == '调试图'


def test_failed_encode_surfaces_to_caller(image_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cv2, 'imencode', lambda *_args: (False, None))
    with pytest.raises(RuntimeError, match='截图写盘失败'):
        _save_screenshot(np.zeros((12, 12, 3), dtype=np.uint8))
    assert not list(image_dir.rglob('*.png'))


def test_screenshot_directory_error_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*_args):
        raise PermissionError('read only')

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', deny)
    with pytest.raises(RuntimeError, match='截图写盘失败') as failure:
        _save_screenshot(np.zeros((12, 12, 3), dtype=np.uint8))
    assert isinstance(failure.value.__cause__, PermissionError)
