"""使用独立命名的系统剪贴板验证调试截图的像素格式。"""

import io
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from one_dragon.utils.debug_utils import copy_image_to_clipboard


@pytest.mark.skipif(sys.platform != 'darwin', reason='使用 AppKit 独立剪贴板')
def test_copy_image_to_native_pasteboard(monkeypatch):
    import AppKit

    pasteboard = AppKit.NSPasteboard.pasteboardWithUniqueName()
    try:
        isolated = SimpleNamespace(generalPasteboard=lambda: pasteboard)
        monkeypatch.setattr(AppKit, 'NSPasteboard', isolated)
        pixels = np.array([[[255, 0, 0], [17, 63, 241]]], dtype=np.uint8)

        assert copy_image_to_clipboard(pixels)
        png = pasteboard.dataForType_(AppKit.NSPasteboardTypePNG)
        assert png is not None
        with Image.open(io.BytesIO(bytes(png))) as saved:
            assert saved.format == 'PNG'
            np.testing.assert_array_equal(np.asarray(saved), pixels)
    finally:
        pasteboard.releaseGlobally()
