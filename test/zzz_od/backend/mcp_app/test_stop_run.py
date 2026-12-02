"""make_stop_run 工厂的单元测试：委托 backend.stop 并转 RunStopOut。

搭景与 mock 面见 mcp_scene.py。
"""

from mcp_scene import _mock_backend

from zzz_od.backend.mcp import app as app_mod
from zzz_od.backend.schemas import RunStopOut


def test_stop_run_delegates() -> None:
    """stop_run 返回 RunStopOut;stopped=False 是「无运行」的幂等正常结果(无 error 字段)。"""
    backend = _mock_backend()
    res = app_mod.make_stop_run(backend)()
    assert res == RunStopOut(stopped=False, source=None)
    backend.stop.assert_called_once()
