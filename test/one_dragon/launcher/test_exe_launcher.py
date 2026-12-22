"""启动器版本输出的编码回归；仅在子进程中模拟各地区系统的本地编码。"""

import locale
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import pyuac

import one_dragon
from one_dragon.devtools import python_launcher
from one_dragon.utils import app_utils
from zzz_od.win_exe.launcher import ZLauncher

SRC_DIR = Path(one_dragon.__file__).resolve().parents[1]
DESCRIPTION = '绝区零 一条龙 启动器'
VERSION = 'v2.5.3'

# 子进程中运行真实的 show_version；pyuac 只在提权时使用，缺失时用空模块占位
SHOW_VERSION_SCRIPT = (
    'import sys, types\n'
    'try:\n'
    '    import pyuac\n'
    'except ImportError:\n'
    "    sys.modules['pyuac'] = types.ModuleType('pyuac')\n"
    'from one_dragon.launcher.exe_launcher import ExeLauncher\n'
    f'ExeLauncher({DESCRIPTION!r}, {VERSION!r}).show_version()\n'
)


def launcher_env(stdout_encoding: str) -> dict[str, str]:
    """模拟本地编码为 stdout_encoding 的系统：关闭 UTF-8 模式并指定管道编码。"""
    env = os.environ.copy()
    env.pop('PYTHONUTF8', None)
    env['PYTHONIOENCODING'] = stdout_encoding
    env['PYTHONPATH'] = str(SRC_DIR)
    return env


class TestShowVersionEncoding(unittest.TestCase):
    """启动器在任意本地编码下都能输出版本，且输出可被版本查询读取。"""

    ENCODINGS = ('cp936', 'cp1252', 'cp932', 'cp949')

    def run_show_version(self, stdout_encoding: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, '-X', 'utf8=0', '-B', '-c', SHOW_VERSION_SCRIPT],
            capture_output=True,
            env=launcher_env(stdout_encoding),
            timeout=60,
        )

    def test_output_is_utf8_under_any_locale(self) -> None:
        """本地编码无法表示中文描述时，也不能报错退出。"""
        for encoding in self.ENCODINGS:
            with self.subTest(encoding=encoding):
                result = self.run_show_version(encoding)
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
                self.assertEqual(
                    result.stdout.decode('utf-8').strip(),
                    f'{DESCRIPTION} {VERSION}',
                )

    @unittest.skipUnless(os.name == 'nt', '版本查询使用 Windows 启动标志')
    def test_version_query_reads_launcher_output(self) -> None:
        """版本查询在相同本地编码下读取真实的启动器输出。"""
        run = subprocess.run

        for encoding in self.ENCODINGS:
            thread_errors: list[threading.ExceptHookArgs] = []

            def run_launcher(
                command: list[str], *, stdout_encoding: str = encoding, **kwargs: Any,
            ) -> subprocess.CompletedProcess[bytes]:
                self.assertEqual(command, ['test-launcher.exe', '--version'])
                return run(
                    [sys.executable, '-X', 'utf8=0', '-B', '-c', SHOW_VERSION_SCRIPT],
                    **{**kwargs, 'env': launcher_env(stdout_encoding)},
                )

            with (
                self.subTest(encoding=encoding),
                patch.object(app_utils.subprocess, 'run', side_effect=run_launcher),
                patch.object(locale, 'getencoding', return_value=encoding),
                patch.object(threading, 'excepthook', side_effect=thread_errors.append),
            ):
                self.assertEqual(app_utils.get_exe_version('test-launcher.exe'), VERSION)
                self.assertEqual(thread_errors, [])


@pytest.mark.skipif(os.name != 'nt', reason='命令行启动使用 Windows 作业对象')
@pytest.mark.parametrize('launch_error', [False, True], ids=['子进程失败', '未能创建子进程'])
def test_onedragon_result_path_and_exit_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, launch_error: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', ['launcher.py', '--onedragon', '--result', '运行 报告/结果.json'])
    monkeypatch.setattr(pyuac, 'isUserAdmin', lambda: True)
    monkeypatch.setenv('PYTHONPATH', str(SRC_DIR))
    def change_working_directory() -> str:
        monkeypatch.chdir(SRC_DIR.parent)
        return str(SRC_DIR.parent)

    monkeypatch.setattr(python_launcher, 'verify_working_directory', change_working_directory)
    monkeypatch.setattr(python_launcher, 'configure_environment', MagicMock())
    monkeypatch.setattr(python_launcher, 'fetch_latest_code', MagicMock())
    monkeypatch.setattr(python_launcher, 'sync_dependencies', MagicMock())
    monkeypatch.setattr(python_launcher, 'time', MagicMock())
    context_type = 'one_dragon.base.operation.one_dragon_env_context.OneDragonEnvContext'
    process = MagicMock()
    process.wait.return_value = 1
    process_error = OSError('无法启动子进程') if launch_error else None
    with (
        patch(context_type, return_value=SimpleNamespace(env_config=SimpleNamespace(uv_path='uv.exe'))),
        patch.object(python_launcher.subprocess, 'Popen', return_value=process, side_effect=process_error) as popen,
        patch.object(python_launcher.ctypes.windll, 'kernel32', MagicMock()),
        patch.object(python_launcher.atexit, 'register'),
        patch.object(python_launcher.signal, 'signal'),
        pytest.raises(SystemExit) as exc,
    ):
        ZLauncher().run()

    assert exc.value.code == 1
    assert popen.call_args.args[0][-2:] == ['--result', str(tmp_path / '运行 报告' / '结果.json')]


def test_onedragon_result_path_survives_elevation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    arguments = ['--onedragon', '--result=运行 报告/结果.json']
    module_args = ['-m', 'zzz_od.win_exe.launcher']
    monkeypatch.setattr(sys, 'argv', ['launcher.py', *arguments])
    monkeypatch.setattr(sys, 'orig_argv', ['python', *module_args, *arguments])
    monkeypatch.setattr(pyuac, 'isUserAdmin', lambda: False)
    with patch.object(pyuac, 'runAsAdmin') as elevate, pytest.raises(SystemExit) as exc:
        ZLauncher().run()

    assert exc.value.code == 0
    elevate.assert_called_once_with([
        sys.executable, *module_args, '--onedragon', '--result', str(tmp_path / '运行 报告' / '结果.json'),
    ], wait=False)


def test_result_requires_onedragon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, 'argv', ['launcher.py', '--result', '结果.json'])
    with patch.object(pyuac, 'isUserAdmin') as is_admin, pytest.raises(SystemExit) as exc:
        ZLauncher().run()

    assert exc.value.code == 1
    is_admin.assert_not_called()


if __name__ == '__main__':
    unittest.main()
