"""make_describe_operation 工厂的单元测试：反射参数 schema、坏 op 异常通道与短名多命中分支。

搭景与 mock 面见 mcp_scene.py。
"""

from unittest.mock import MagicMock

import pytest
from mcp_scene import _CHARGE_PLAN_ITEM, _MAP_TRANSPORT


def test_describe_operation_delegates() -> None:
    """describe_operation 纯反射参数 schema(op_id 走参数),返回 OperationDescOut。"""
    from zzz_od.backend.mcp.service_app import make_describe_operation
    from zzz_od.backend.schemas import OperationDescOut

    backend = MagicMock()
    info = make_describe_operation(backend)(_MAP_TRANSPORT)
    assert isinstance(info, OperationDescOut)
    assert info.op_id == _MAP_TRANSPORT
    assert info.class_name == 'MapTransport'
    assert [p.name for p in info.params] == ['area_name', 'tp_name']


def test_describe_operation_error_on_bad_op() -> None:
    """describe_operation 非 Operation → ValueError 原样透传(不转 {error} dict)。"""
    from zzz_od.backend.mcp.service_app import make_describe_operation

    backend = MagicMock()
    with pytest.raises(ValueError, match='不是 Operation 子类'):
        make_describe_operation(backend)(_CHARGE_PLAN_ITEM)


def test_describe_operation_ambiguous_returns_matches(monkeypatch) -> None:
    """describe_operation 短名多命中分支:转 AmbiguousMatchesOut(全部候选的完整描述),不当报错抛。"""
    from zzz_od.backend import operation_registry
    from zzz_od.backend.mcp.service_app import make_describe_operation
    from zzz_od.backend.schemas import AmbiguousMatchesOut, OperationDescOut

    single = {
        'op_id': 'pkg.a.FakeDupOp', 'class_name': 'FakeDupOp', 'module': 'pkg.a',
        'description': '同名假 op', 'debuggable': True, 'params': [],
    }
    monkeypatch.setattr(operation_registry, 'describe_operation', lambda _ctx, _op_id: {
        'ambiguous': True, 'count': 2,
        'matches': [single, {**single, 'op_id': 'pkg.b.FakeDupOp', 'module': 'pkg.b'}],
    })
    out = make_describe_operation(MagicMock())('FakeDupOp')
    assert isinstance(out, AmbiguousMatchesOut)
    assert out.ambiguous is True
    assert [m.op_id for m in out.matches] == ['pkg.a.FakeDupOp', 'pkg.b.FakeDupOp']
    assert all(isinstance(m, OperationDescOut) for m in out.matches)
