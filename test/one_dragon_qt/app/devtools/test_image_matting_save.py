"""只调用保存逻辑，不弹窗或操作桌面。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from one_dragon.utils import cv2_utils
from one_dragon_qt.app.devtools import image_matting_interface as matting


@pytest.mark.parametrize('mask', [True, False])
@pytest.mark.parametrize('existing_directory', [True, False])
def test_save_matting_to_non_ascii_path(
    tmp_path: Path, mask: bool, existing_directory: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = tmp_path / '中文 路径'
    if existing_directory:
        parent.mkdir()
    path = parent / '输出.png'
    dialog, messages = Mock(), Mock()
    dialog.getSaveFileName.return_value = (str(path), '')
    monkeypatch.setattr(matting, 'QFileDialog', dialog)
    monkeypatch.setattr(matting, 'QMessageBox', messages)
    monkeypatch.setattr(matting.ImageMattingInterface, 'last_save_directory', '')
    monkeypatch.setattr(cv2, 'imwrite', lambda *_args, **_kwargs: False)
    view = SimpleNamespace(
        result_image=np.full((7, 9, 3), [11, 77, 233], dtype=np.uint8),
        mask_image=np.arange(63, dtype=np.uint8).reshape((7, 9)),
    )

    if mask:
        matting.ImageMattingInterface._save_mask(view)
    else:
        matting.ImageMattingInterface._save_result(view)

    if existing_directory:
        messages.information.assert_called_once()
        messages.critical.assert_not_called()
        np.testing.assert_array_equal(cv2_utils.read_image(str(path)), view.mask_image if mask else view.result_image)
    else:
        messages.information.assert_not_called()
        messages.critical.assert_called_once()
        assert not path.exists()
