import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

import one_dragon

UNSUPPORTED_LOCALE = 77


@pytest.mark.skipif(sys.platform != 'win32', reason='依赖 Windows 的系统数字格式')
@pytest.mark.parametrize(
    ('lang', 'expected'),
    [('zh-Hans-HK', '0.04'), ('de-DE', '0,04')],
)
def test_screenshot_interval_digits(lang: str, expected: str, tmp_path: Path) -> None:
    """截图间隔不显示苏州码子，其他区域仍保留本地小数分隔符。"""
    # Qt 首次读取系统区域时会缓存数字格式，用独立进程避免测试顺序影响。
    env = {
        **os.environ,
        'LANG': lang,
        'QT_QPA_PLATFORM': 'offscreen',
        'PYTHONPATH': str(Path(one_dragon.__file__).resolve().parents[1]),
    }
    result = subprocess.run(
        [sys.executable, '-X', 'utf8', str(Path(__file__).resolve()), expected],
        cwd=tmp_path,
        env=env,
        timeout=30,
    )
    if result.returncode == UNSUPPORTED_LOCALE:
        pytest.skip('当前 Windows/Qt 未提供以「〇」为零的系统数字格式')
    result.check_returncode()


if __name__ == '__main__':
    from one_dragon.utils import os_utils

    os_utils.set_work_dir(Path.cwd())

    from PySide6.QtCore import QLocale
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    locale = QLocale.system()
    if os.environ['LANG'] == 'zh-Hans-HK' and locale.zeroDigit() != '〇':
        sys.exit(UNSUPPORTED_LOCALE)

    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.view.battle_assistant.battle_assistant_interface import (
        BattleAssistantInterface,
    )

    view = BattleAssistantInterface(ctx=Mock(spec=ZContext))
    top = view.get_widget_at_top()
    view.screenshot_opt.setValue(0.04)
    spin = view.screenshot_opt.spin_box
    assert spin.text() == sys.argv[1], spin.text()
    assert spin.value() == 0.04
    assert QLocale() == locale and top.locale() == locale
