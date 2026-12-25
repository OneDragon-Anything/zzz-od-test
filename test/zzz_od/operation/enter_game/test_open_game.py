"""OpenGame 启动游戏进程时的环境变量与创建标志单元测试。"""

from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from one_dragon.base.operation import operation as operation_module
from zzz_od.operation.enter_game import open_game as open_game_module
from zzz_od.operation.enter_game.open_game import OpenGame


class _DummyDisableAutoHDR:
    """屏蔽测试期间对 Windows 注册表的真实写入。"""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def execute(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _isolate_open_game_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    """屏蔽注册表写入与 round_success(wait=5) 实机等待，保证单测零副作用。"""
    monkeypatch.setattr(open_game_module, 'DisableAutoHDR', _DummyDisableAutoHDR)
    monkeypatch.setattr(operation_module.time, 'sleep', lambda _: None)


@pytest.fixture()
def captured_popen(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    """截获 OpenGame 对 subprocess.Popen 的调用参数。"""
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def fake_popen(*args: Any, **kwargs: Any) -> SimpleNamespace:
        calls.append((args, kwargs))
        return SimpleNamespace()

    monkeypatch.setattr(open_game_module.subprocess, 'Popen', fake_popen)
    return calls


def _make_ctx(game_path: str = r'D:\Games\ZenlessZoneZero\ZenlessZoneZero.exe') -> Any:
    """构造 OpenGame.open_game 所需的最小上下文桩对象。"""
    return SimpleNamespace(
        game_account_config=SimpleNamespace(game_path=game_path),
        game_config=SimpleNamespace(launch_argument=False),
    )


@pytest.mark.parametrize(
    ('frozen', 'expect_breakaway'),
    [
        (False, True),
        (True, False),
    ],
    ids=['source_mode', 'frozen_mode'],
)
def test_open_game_strips_compat_layer_and_preserves_flags(
    monkeypatch: pytest.MonkeyPatch,
    captured_popen: list[tuple[tuple[Any, ...], dict[str, Any]]],
    frozen: bool,
    expect_breakaway: bool,
) -> None:
    """源码与打包模式下均应剥离 __COMPAT_LAYER，并保持既有的 creationflags 策略。"""
    monkeypatch.setattr(open_game_module.sys, 'frozen', frozen, raising=False)
    monkeypatch.setenv('__COMPAT_LAYER', 'GDIDPISCALING DPIUNAWARE')
    monkeypatch.setenv('ZZZ_OD_TEST_KEEP', 'keep_value')

    op = OpenGame(_make_ctx())
    result = op.open_game()

    assert result.is_success
    assert len(captured_popen) == 1
    args, kwargs = captured_popen[0]

    child_env = kwargs['env']
    assert isinstance(child_env, dict)
    assert all(k.upper() != '__COMPAT_LAYER' for k in child_env)
    assert child_env['ZZZ_OD_TEST_KEEP'] == 'keep_value'
    # 仅清理子进程 env，不修改父进程自身环境
    assert os.environ.get('__COMPAT_LAYER') == 'GDIDPISCALING DPIUNAWARE'

    if expect_breakaway:
        assert args == (
            r'cmd /c "start "" /d "D:\Games\ZenlessZoneZero" "ZenlessZoneZero.exe" & exit"',
        )
        assert kwargs.get('creationflags') == subprocess.CREATE_BREAKAWAY_FROM_JOB
    else:
        assert 'creationflags' not in kwargs


def test_open_game_without_compat_layer_preserves_env(
    monkeypatch: pytest.MonkeyPatch,
    captured_popen: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    """父进程未设置 __COMPAT_LAYER 时正常启动并保留其他环境变量。"""
    monkeypatch.setattr(open_game_module.sys, 'frozen', False, raising=False)
    monkeypatch.delenv('__COMPAT_LAYER', raising=False)
    monkeypatch.setenv('ZZZ_OD_TEST_KEEP', 'still_here')

    op = OpenGame(_make_ctx())
    result = op.open_game()

    assert result.is_success
    assert len(captured_popen) == 1
    _, kwargs = captured_popen[0]
    assert kwargs['env']['ZZZ_OD_TEST_KEEP'] == 'still_here'
    assert kwargs['creationflags'] == subprocess.CREATE_BREAKAWAY_FROM_JOB


def test_open_game_empty_game_path_fails_without_popen(
    captured_popen: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    """未配置游戏路径时应直接失败且不拉起子进程。"""
    op = OpenGame(_make_ctx(game_path=''))
    result = op.open_game()

    assert result.is_fail
    assert captured_popen == []
