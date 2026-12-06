"""make_run_operation 工厂的单元测试：run_slot 受理、参数校验异常通道、block 终态与 args bake。

搭景与 mock 面见 mcp_scene.py。
"""

import asyncio
from concurrent.futures import Future
from unittest.mock import MagicMock

import pytest
from mcp_scene import (
    _CHARGE_PLAN_ITEM,
    _MAP_TRANSPORT,
    _NOTORIOUS,
    _OPEN_AND_ENTER,
    _mock_backend,
)

from one_dragon.base.operation.operation_base import OperationResult
from zzz_od.backend.backend_context import RunStartRefusedError
from zzz_od.backend.schemas import RunFinishOut, RunStartOut


def test_run_operation_runs_via_slot() -> None:
    """合法 op_id + 空 args → run_slot._start 被调(op_factory 路径),返回受理结果 RunStartOut。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, args={}, block=False))
    assert isinstance(res, RunStartOut)
    backend.run_slot._start.assert_called_once()
    call = backend.run_slot._start.call_args
    assert call.args[0] == 'mcp'                                   # source
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    assert callable(op_factory)
    assert call.kwargs.get('display_name') == _OPEN_AND_ENTER      # op_id 作定位标识


def test_run_operation_accepts_short_name() -> None:
    """run_operation 支持类名短名(唯一命中)→ 正常受理,display_name 回填完整 op_id(运行状态里定位得到具体 op)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(op_id='OpenAndEnterGame', args={}, block=False))
    assert isinstance(res, RunStartOut)
    assert backend.run_slot._start.call_args.kwargs.get('display_name') == _OPEN_AND_ENTER


def test_run_operation_rejects_non_operation() -> None:
    """op_id 解析出非 Operation(resolve_op_class raise ValueError)→ 透传,不调 _start。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='不是 Operation 子类'):
        asyncio.run(make_run_operation(backend)(op_id=_CHARGE_PLAN_ITEM, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_rejects_missing_required() -> None:
    """缺必填参数(validate_args 返错)→ ValueError(文案含缺的参数名),不调 _start。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='tp_name'):
        asyncio.run(make_run_operation(backend)(
            op_id=_MAP_TRANSPORT, args={'area_name': '六分街'}, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_rejects_complex_dataclass() -> None:
    """复杂数据类参数(NotoriousHunt.plan)→ ValueError(文案含参数名)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    with pytest.raises(ValueError, match='plan'):
        asyncio.run(make_run_operation(backend)(op_id=_NOTORIOUS, args={}, block=False))
    backend.run_slot._start.assert_not_called()


def test_run_operation_concurrent_reject() -> None:
    """单跑道已有运行 → run_slot._start 返 (False, None) → raise RunStartRefusedError(文案带来源)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend(start_ok=False, source='http')
    with pytest.raises(RunStartRefusedError, match='已有运行在进行中.*来源: http;'):
        asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, block=False))


def test_run_operation_block_success() -> None:
    """block=True + 成功结果 → 返回运行终态 RunFinishOut(成功摘要;无数据时 data 为 None)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation

    backend = _mock_backend()
    fut: Future = Future()
    fut.set_result(OperationResult(success=True, status='ok'))
    backend.run_slot._start.return_value = (True, fut)
    res = asyncio.run(make_run_operation(backend)(op_id=_OPEN_AND_ENTER, args={}, block=True))
    assert res == RunFinishOut(success=True, status='operation 运行成功', data=None)


def test_run_operation_bakes_args_into_factory() -> None:
    """op_factory 闭包 bake 了 args:展开后等价 cls(ctx, area_name=..., tp_name=...)。"""
    from zzz_od.backend.mcp.service_app import make_run_operation
    from zzz_od.operation.map_transport import MapTransport

    backend = _mock_backend()
    asyncio.run(make_run_operation(backend)(
        op_id=_MAP_TRANSPORT, args={'area_name': '六分街', 'tp_name': '黑糖工作室'}, block=False))
    call = backend.run_slot._start.call_args
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, MapTransport)
    assert op.area_name == '六分街'
    assert op.tp_name == '黑糖工作室'


def test_run_operation_coerces_dataclass_param() -> None:
    """``@dataclass``+``from_dict`` 参数(plan)从 dict 反序列化:传 dict → 受理成功(RunStartOut),op_factory 构造后 plan 是实例。"""
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
    from zzz_od.backend.mcp.service_app import make_run_operation
    from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt

    backend = _mock_backend()
    res = asyncio.run(make_run_operation(backend)(
        op_id=_NOTORIOUS,
        args={'plan': {'category_name': '恶名狩猎', 'plan_times': 2}},
        block=False,
    ))
    # 传 dict → 不再被拒(coercible),受理成功
    assert isinstance(res, RunStartOut)
    # op_factory 构造出 NotoriousHunt,plan 被 coerce 成 ChargePlanItem 实例
    call = backend.run_slot._start.call_args
    op_factory = call.kwargs.get('op_factory') or call.args[1]
    op = op_factory(MagicMock(name='ZContext'))
    assert isinstance(op, NotoriousHunt)
    assert isinstance(op.plan, ChargePlanItem)
    assert op.plan.category_name == '恶名狩猎'
    assert op.plan.plan_times == 2
