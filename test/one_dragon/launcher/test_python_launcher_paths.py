"""原始启动器的工作目录检查和启动参数。"""
import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from one_dragon.devtools import python_launcher as launcher


@pytest.mark.parametrize('frozen', [True, False])
@pytest.mark.parametrize('folder', ['zzz', 'zzz od', '一条龙', '绝区零 测试'])
def test_launch_from_original_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, frozen: bool, folder: str,
) -> None:
    root = tmp_path / folder
    entry = root / 'src' / 'app' / 'main.py'
    entry.parent.mkdir(parents=True)
    entry.touch()
    uv = root / 'uv.exe'
    uv.touch()
    config = root / 'config' / 'env.yml'
    config.parent.mkdir()
    config.write_text('keep: true', encoding='utf-8')
    monkeypatch.chdir(tmp_path if frozen else root)
    monkeypatch.setattr(sys, 'frozen', frozen, raising=False)
    monkeypatch.setattr(sys, 'executable', str(root / 'Launcher.exe'))
    for key in ('PYTHONPATH', 'UV_DEFAULT_INDEX', 'VGAMEPAD_SKIP_VIGEMBUS_INSTALL'):
        monkeypatch.setenv(key, '')
    start = Mock()
    monkeypatch.setattr(launcher.subprocess, 'Popen', start)
    monkeypatch.setattr(launcher, 'wait_for_pyside_window', Mock(return_value=True))
    ctx = SimpleNamespace(env_config=SimpleNamespace(uv_path=str(uv), pip_source='https://example.invalid/simple'))

    cwd = launcher.verify_working_directory()
    assert Path(cwd) == root.resolve() == Path.cwd()
    launcher.configure_environment(ctx, cwd)
    launcher.execute_python_script(ctx, ['app', 'main.py'], True, ['计划 A'])

    start.assert_called_once()
    assert start.call_args.args[0] == [str(uv), 'run', '--frozen', '-m', 'app.main', '计划 A']
    assert Path(os.environ['PYTHONPATH']) == root.resolve() / 'src'
    assert config.read_text(encoding='utf-8') == 'keep: true'


def test_invalid_executable_directory_is_not_silently_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(tmp_path / '缺失' / 'Launcher.exe'))
    with pytest.raises(FileNotFoundError):
        launcher.verify_working_directory()
    assert Path.cwd() == tmp_path.resolve()


@pytest.mark.parametrize('encoding', ['utf-8', 'cp1252'])
@pytest.mark.parametrize('refresh', [True, False])
def test_print_path_to_redirected_stdout(encoding: str, refresh: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding=encoding, newline='')
    with monkeypatch.context() as scoped:
        scoped.setattr(sys, 'stdout', stream)
        launcher.print_message('D:/一条龙 Test', flush=refresh)
        stream.flush()
    line = buffer.getvalue().decode(encoding)
    assert 'D:/' in line
    assert line.endswith(' Test' + ('\r' if refresh else '\n'))
    assert stream.encoding == encoding
    if encoding == 'utf-8':
        assert '一条龙' in line
