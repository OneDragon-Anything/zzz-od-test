"""make_open_game 工厂（enter 选 op）的单元测试：委托、block/nonblock、受理拒绝与 op 选择。

搭景与 mock 面见 mcp_scene.py。
"""

import asyncio
from concurrent.futures import Future

import pytest
from mcp_scene import _mock_backend

from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.backend.backend_context import RunStartRefusedError
from zzz_od.backend.mcp import app as app_mod
from zzz_od.backend.schemas import RunFinishOut, RunStartOut


def test_open_game_nonblock_returns_started() -> None:
    """open_game(block=False) 返回受理结果 RunStartOut(union 的受理分支)。"""
    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    res = asyncio.run(tool(enter=True, block=False))
    assert isinstance(res, RunStartOut)
    assert res.app == 'OpenAndEnterGame'
    assert res.started_at == '2026-07-02T00:00:00'
    backend.start_run.assert_called_once()


def test_open_game_concurrent_reject() -> None:
    """单跑道已有运行(ok=False)→ raise RunStartRefusedError(文案带来源 + 下一步提示),不返回拒绝 dict。"""
    backend = _mock_backend(start_ok=False)
    tool = app_mod.make_open_game(backend)
    with pytest.raises(RunStartRefusedError, match='已有运行在进行中.*来源: mcp;先 get_run_status 查状态,或 stop_run 停止'):
        asyncio.run(tool(enter=True, block=False))


def test_open_game_block_success_enter_true() -> None:
    """open_game(block=True) 阻塞到结束,返回运行终态 RunFinishOut(union 的终态分支)。"""
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='成功'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=True, block=True)) == RunFinishOut(
        success=True, status='成功打开并进入绝区零游戏')


def test_open_game_block_success_enter_false() -> None:
    """enter=False 成功 → status 为「打开游戏(未登录)」文案。"""
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='成功'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=False, block=True)) == RunFinishOut(
        success=True, status='成功打开游戏(未登录)')


def test_open_game_block_failed() -> None:
    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=False, status='打开游戏失败'))
    backend.start_run.return_value = (True, fut)
    tool = app_mod.make_open_game(backend)
    assert asyncio.run(tool(enter=True, block=True)) == RunFinishOut(
        success=False, status='打开游戏失败: 打开游戏失败')


def test_open_game_enter_false_selects_open_game_op() -> None:
    """enter=False 时传给 start_run 的 op_factory 构造出的是 OpenGame(非 OpenAndEnterGame)。冒烟验证 Task 1 重构。"""
    from unittest.mock import MagicMock

    from zzz_od.operation.enter_game.open_game import OpenGame

    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    asyncio.run(tool(enter=False, block=False))
    op_factory = backend.start_run.call_args[0][1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, OpenGame)


def test_open_game_enter_true_selects_open_and_enter_game_op() -> None:
    """enter=True 时 op_factory 构造出的是 OpenAndEnterGame。"""
    from unittest.mock import MagicMock

    from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame

    backend = _mock_backend()
    tool = app_mod.make_open_game(backend)
    asyncio.run(tool(enter=True, block=False))
    op_factory = backend.start_run.call_args[0][1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, OpenAndEnterGame)
