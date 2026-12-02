"""make_list_operations 工厂的单元测试：扫描透传、异常通道与 query 过滤。

搭景与 mock 面见 mcp_scene.py。
"""

from unittest.mock import MagicMock

import pytest
from mcp_scene import _OPEN_AND_ENTER


def test_list_operations_contains_open_and_enter_game() -> None:
    """list_operations 扫描结果应含 OpenAndEnterGame(operation 承载包)。"""
    from zzz_od.backend.mcp.service_app import make_list_operations

    backend = MagicMock()
    result = make_list_operations(backend)()
    op_ids = [o.op_id for o in result.operations]
    assert _OPEN_AND_ENTER in op_ids


def test_list_operations_error_passes_through(monkeypatch) -> None:
    """scan_operations 抛异常时 list_operations 原样透传(不转 {error} dict)。"""
    from zzz_od.backend import operation_registry
    from zzz_od.backend.mcp.service_app import make_list_operations

    def _boom(_ctx, refresh: bool = False):  # noqa: ANN202
        raise RuntimeError('扫描失败')

    monkeypatch.setattr(operation_registry, 'scan_operations', _boom)
    with pytest.raises(RuntimeError, match='扫描失败'):
        make_list_operations(MagicMock())()


def test_list_operations_query_filters_and_reports_total() -> None:
    """list_operations 带 query:只返回 op_id 命中子串的条目,total 是过滤前的全量数;不传 query 返回全量。"""
    from zzz_od.backend.mcp.service_app import make_list_operations

    backend = MagicMock()
    hit = make_list_operations(backend)(query='transport')
    assert hit.total > len(hit.operations) > 0
    # 大小写不敏感:小写关键字能命中靠类名后缀才匹配的条目(如 TransportByCompendium)
    assert all('transport' in o.op_id.lower() for o in hit.operations)
    # 不传 query = 全量:total 等于条数,且与带 query 时的 total(全量数)一致
    all_ops = make_list_operations(backend)()
    assert all_ops.total == len(all_ops.operations) == hit.total
