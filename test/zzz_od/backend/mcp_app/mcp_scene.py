"""mcp_app/ 目录内各测试文件共用的 mock 搭景。

本模块文件名不匹配 ``test_*.py``，pytest 不收集；目录内的测试文件按裸模块名导入——pytest 默认的
prepend 导入模式会把测试文件所在目录加进模块搜索路径。

测试使用 MagicMock 伪造 backend，避免依赖真实游戏窗口与 ZContext。两类用例（互补）：
- ``_mcp_with_backend`` + 直接调用 ``Tool.fn``（``_tool_fn`` 取注册进 server 的函数本体）：
  覆盖 check/capture/analyze + close_game/click_game/input_text 等内联工具的注册与行为
  （来自 understand-game 主仓归一）。
- ``_mock_backend`` + ``app_mod.make_*`` 工厂：覆盖 open_game/get_run_status/stop_run
  与 run_operation 的委托、block/nonblock/受理拒绝分支（来自 backend/run-status-schema）。

返回体口径（od-dev-write-backend skill §2.5）：工具返回 ``*Out`` 模型 / ``str`` / ``bool``，
失败走异常通道——backend 抛出的异常经工具层原样透传（由 MCP 框架转 tool error），
工具层不做兜底（不转成 ``{'error': …}`` dict 或「错误： …」字符串）。
"""

from collections.abc import Callable
from concurrent.futures import Future
from unittest.mock import MagicMock

from zzz_od.backend.backend_context import ZzzBackendContext
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.schemas import RunStatusResult, RunStopResult


def _mcp_with_backend() -> tuple[object, MagicMock]:
    """构造一个 MCP 服务器与对应的伪造 backend。

    Returns:
        ``(mcp, backend)`` 元组：mcp 为注册了全部 game 工具的 MCPServer 实例
        （check/capture/analyze + close_game/click_game/input_text
        + open_game/get_run_status/stop_run），
        backend 为 MagicMock，可在测试中配置其方法返回值或副作用。
    """
    backend = MagicMock()
    mcp = create_mcp_server(backend)
    return mcp, backend


def _tool_fn(mcp: object, name: str) -> Callable:
    """取注册进 server 的工具函数本体（直接调用，绕开 MCP 协议层）。"""
    return mcp._tool_manager._tools[name].fn  # type: ignore[attr-defined]


def _mock_backend(start_ok: bool = True, source: str = 'mcp') -> MagicMock:
    """构造一个 mock ZzzBackendContext:run 家族入口返回 (start_ok, Future)。"""
    b = MagicMock(name='ZzzBackendContext')
    b.start_run.return_value = (start_ok, Future())
    b.run_slot._start.return_value = (start_ok, Future())
    b.query_status.return_value = RunStatusResult(
        state='running',
        source=source,
        app='OpenAndEnterGame',
        started_at='2026-07-02T00:00:00',
        duration_seconds=1.0,
    )
    b.stop.return_value = RunStopResult(stopped=False)
    # 受理拒绝的文案由 ZzzBackendContext 的 helper 装配（只读 query_status）：
    # 把真实现绑到 mock 上，拒绝分支才断言得到 RunStartRefusedError 与真实文案
    b.run_refusal_error = ZzzBackendContext.run_refusal_error.__get__(b)
    return b


_OPEN_AND_ENTER = 'zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame'
_MAP_TRANSPORT = 'zzz_od.operation.map_transport.MapTransport'
_NOTORIOUS = 'zzz_od.operation.compendium.notorious_hunt.NotoriousHunt'
_CHARGE_PLAN_ITEM = 'zzz_od.application.charge_plan.charge_plan_config.ChargePlanItem'
