"""make_get_run_status 工厂的单元测试：委托 backend.query_status 并转 RunStatusOut。

搭景与 mock 面见 mcp_scene.py。
"""

from mcp_scene import _mock_backend

from zzz_od.backend.mcp import app as app_mod
from zzz_od.backend.schemas import RunStatusOut


def test_get_run_status_delegates() -> None:
    backend = _mock_backend()
    res = app_mod.make_get_run_status(backend)()
    assert isinstance(res, RunStatusOut)
    backend.query_status.assert_called_once()
