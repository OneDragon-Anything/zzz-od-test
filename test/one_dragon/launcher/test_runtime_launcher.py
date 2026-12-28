from unittest.mock import MagicMock

import pytest

from one_dragon.launcher.runtime_launcher import RuntimeLauncher


def test_run_onedragon_mode_propagates_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = RuntimeLauncher('测试启动器', '0.0.0')
    monkeypatch.setattr(launcher, '_sync_code', MagicMock())
    run_onedragon = MagicMock(side_effect=SystemExit(1))
    monkeypatch.setattr(launcher, '_do_run_onedragon', run_onedragon)
    args = ['--result', '运行 报告/结果.json']

    with pytest.raises(SystemExit) as exc:
        launcher.run_onedragon_mode(args)

    assert exc.value.code == 1
    run_onedragon.assert_called_once_with(args)
