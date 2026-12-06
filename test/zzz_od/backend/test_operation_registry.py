"""operation 扫描 / op_id 解析 / 短名解析 / args 校验 / 清单过滤的单元测试。

测试使用 MagicMock 伪造 ZContext(扫描纯反射,不依赖真实游戏/模型)。
扫描会真实 import 主仓 operation/hollow_zero/application 承载包下的模块,以验证三重过滤与容错。
"""

import importlib
import re
import sys
import types
from unittest.mock import MagicMock

import pytest

from one_dragon.base.operation.operation import Operation
from zzz_od.backend.operation_registry import (
    coerce_dataclass_params,
    describe_operation,
    filter_operation_list,
    match_short_name,
    resolve_op_class,
    resolve_unique_op,
    scan_operations,
    validate_args,
)
from zzz_od.backend.schemas import OperationInfo, OperationListResult


@pytest.fixture
def mock_ctx() -> MagicMock:
    """mock ZContext:扫描纯反射,ctx 仅作 API 占位。"""
    return MagicMock(name='ZContext')


# ---------- scan_operations ----------

def test_scan_includes_known_ops(mock_ctx: MagicMock) -> None:
    """扫描应包含 OpenAndEnterGame(operation 包)、HollowRunner(hollow_zero 承载包)与 LostVoidBangbooStore(application 承载包)。"""
    result = scan_operations(mock_ctx, refresh=True)
    op_ids = [o.op_id for o in result.operations]
    # operation 承载包下的裸 Operation 子类
    assert 'zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame' in op_ids
    # hollow_zero 承载包下的 ZOperation 子类(跨承载包)
    assert any(i.endswith('.HollowRunner') for i in op_ids)
    # application 承载包下的裸 op(不是 Application 子类,不被过滤)
    assert any(i.endswith('.LostVoidBangbooStore') for i in op_ids)


def test_scan_includes_concrete_hollow_event_ops(mock_ctx: MagicMock) -> None:
    """DropResonium/DropResonium2 是具体可运行 op(继承 DropResoniumBase 但非 Application),应出现。"""
    result = scan_operations(mock_ctx, refresh=True)
    class_names = {o.class_name for o in result.operations}
    assert 'DropResonium' in class_names
    assert 'DropResonium2' in class_names


def test_scan_excludes_application_subclasses_and_bases(mock_ctx: MagicMock) -> None:
    """排除:Application 子类(RedemptionCodeApp 等)+ 显式抽象基类 + *Base 后缀。"""
    result = scan_operations(mock_ctx, refresh=True)
    class_names = {o.class_name for o in result.operations}

    # 显式抽象/中间基类不出现
    for base in ('Operation', 'Application', 'ZOperation', 'ZApplication',
                 'OneDragonApp', 'GroupApplication'):
        assert base not in class_names, f'基类 {base} 不应出现'
    # *Base 后缀启发式兜底(DropResoniumBase 在 hollow_zero/event/drop_resonium.py)
    assert 'DropResoniumBase' not in class_names
    # Application 子类不出现(RedemptionCodeApp 在 application/,该包已纳入扫描,靠 Application 子类过滤排除)
    assert 'RedemptionCodeApp' not in class_names


def test_scan_import_failure_tolerant(mock_ctx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """单模块 import 失败不中断扫描,记入 failures,已知 op 仍出现。"""
    real_import = importlib.import_module

    def flaky_import(name: str):  # noqa: ANN202
        if name == 'zzz_od.operation.map_transport':
            raise RuntimeError('模拟 import 失败')
        return real_import(name)

    monkeypatch.setattr(
        'zzz_od.backend.operation_registry.importlib.import_module', flaky_import
    )
    result = scan_operations(mock_ctx, refresh=True)
    # 失败被记录
    assert any('map_transport' in f for f in result.failures)
    # 扫描未中断,其它 op 仍出现
    op_ids = [o.op_id for o in result.operations]
    assert 'zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame' in op_ids


def test_scan_caches_and_refresh(mock_ctx: MagicMock) -> None:
    """无 refresh 时复用缓存(同一对象);refresh=True 重扫。"""
    r1 = scan_operations(mock_ctx, refresh=True)
    r2 = scan_operations(mock_ctx)  # 命中缓存
    assert r1 is r2
    r3 = scan_operations(mock_ctx, refresh=True)  # 强制重扫
    # 内容一致(op_id 集合相同),对象可不同
    assert {o.op_id for o in r1.operations} == {o.op_id for o in r3.operations}


def test_scan_op_info_fields(mock_ctx: MagicMock) -> None:
    """OperationInfo 含 op_id/class_name/module/params 字段。"""
    result = scan_operations(mock_ctx, refresh=True)
    transport = next(
        (o for o in result.operations
         if o.class_name == 'MapTransport'), None,
    )
    assert transport is not None
    assert transport.op_id == 'zzz_od.operation.map_transport.MapTransport'
    assert transport.module == 'zzz_od.operation.map_transport'
    # 参数反射(self/ctx 剔除):area_name / tp_name
    param_names = [p.name for p in transport.params]
    assert param_names == ['area_name', 'tp_name']
    assert all(p.required for p in transport.params)
    assert all(p.json_serializable for p in transport.params)


# ---------- resolve_op_class ----------

def test_resolve_known_op() -> None:
    """解析已知 operation 类。"""
    cls = resolve_op_class('zzz_od.operation.enter_game.open_and_enter_game.OpenAndEnterGame')
    assert cls.__name__ == 'OpenAndEnterGame'


def test_resolve_rejects_non_operation() -> None:
    """解析非 Operation 类(如 dataclass ChargePlanItem)应 raise。"""
    with pytest.raises(ValueError):
        resolve_op_class('zzz_od.application.charge_plan.charge_plan_config.ChargePlanItem')


def test_resolve_rejects_rexport() -> None:
    """__module__ 守卫:re-export 进来的类(op_id 不指向定义模块)应 raise。"""
    # OpenGame 被 open_and_enter_game 模块 import 进来,但定义在 open_game 模块
    with pytest.raises(ValueError):
        resolve_op_class('zzz_od.operation.enter_game.open_and_enter_game.OpenGame')


def test_resolve_rejects_bad_format() -> None:
    """op_id 不含 . 时 raise。"""
    with pytest.raises(ValueError):
        resolve_op_class('NotAClass')


# ---------- match_short_name ----------

def test_match_short_name_three_forms() -> None:
    """match_short_name 三形态:含点(完整 op_id)→ None;短名唯一命中 → 长度 1;短名无命中 → 空列表。

    None 与空列表语义不同(None = 调用方走完整 op_id 实时解析,空列表 = 短名未找到),必须分得开。
    三段共用一次真实全量扫描:注册表的扫描缓存是模块级全局,先强制重扫一次,不依赖前序用例留下的缓存。
    """
    real_full = 'zzz_od.operation.map_transport.MapTransport'
    scan_operations(None, refresh=True)

    assert match_short_name(real_full) is None

    hits = match_short_name('MapTransport')
    assert len(hits) == 1
    assert hits[0].op_id == real_full

    assert match_short_name('NoSuchOpXyz') == []


# ---------- resolve_unique_op(run 入口:完整 op_id / 类名短名)----------

_REAL_SHORT = 'MapTransport'
_REAL_FULL = 'zzz_od.operation.map_transport.MapTransport'
# 同名假类的两个承载模块(动态注册进 sys.modules,收尾必须移除——进程级全局)
_FAKE_MODS = ('zzz_registry_test_fake_pkg.a', 'zzz_registry_test_fake_pkg.b')
_AMBIGUOUS_NAME = 'FakeAmbiguousRegistryOp'


def _install_ambiguous_scan(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """注册同名假类到两个假模块并 patch 扫描结果,返回两个假 op_id。

    resolve_op_class 经 importlib 解析,假模块须注册进 sys.modules;
    调用方必须在 finally 里移除(进程级全局,泄漏会污染其他测试)。
    """
    operations = []
    for mod_name in _FAKE_MODS:
        mod = types.ModuleType(mod_name)
        cls = type(_AMBIGUOUS_NAME, (Operation,), {'__module__': mod_name})
        setattr(mod, _AMBIGUOUS_NAME, cls)
        sys.modules[mod_name] = mod
        operations.append(OperationInfo(
            op_id=f'{mod_name}.{_AMBIGUOUS_NAME}',
            class_name=_AMBIGUOUS_NAME,
            module=mod_name,
        ))
    fake = OperationListResult(operations=operations, failures=[])
    monkeypatch.setattr(
        'zzz_od.backend.operation_registry.scan_operations',
        lambda _ctx, refresh=False: fake)
    return [o.op_id for o in operations]


def test_resolve_unique_op_full_op_id_bypasses_scan_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """完整 op_id 直通实时解析,不读扫描缓存:缓存不可用也照常解析(新写的 op 用完整 op_id 随时可跑)。"""
    monkeypatch.setattr(
        'zzz_od.backend.operation_registry.scan_operations',
        MagicMock(side_effect=AssertionError('完整 op_id 不应读扫描缓存')),
    )
    from zzz_od.operation.map_transport import MapTransport
    assert resolve_unique_op(_REAL_FULL) is MapTransport
    # 短名只覆盖扫描缓存里的可运行 op;应用类不在缓存里,但完整 op_id 照样解析
    app_cls = resolve_unique_op('zzz_od.application.redemption_code.redemption_code_app.RedemptionCodeApp')
    assert app_cls.__name__ == 'RedemptionCodeApp'


def test_resolve_unique_op_short_name_unique() -> None:
    """短名唯一命中 → 解析出真类。"""
    from zzz_od.operation.map_transport import MapTransport

    assert resolve_unique_op(_REAL_SHORT) is MapTransport


def test_resolve_unique_op_rejects_ambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    """短名多命中 → ValueError 列出全部候选 op_id(防误运行,调用方换完整 op_id 重试)。"""
    fake_ids = _install_ambiguous_scan(monkeypatch)
    try:
        with pytest.raises(ValueError, match=f'类名 {_AMBIGUOUS_NAME} 命中 2 个 operation') as exc_info:
            resolve_unique_op(_AMBIGUOUS_NAME)
        for fake_id in fake_ids:
            assert fake_id in str(exc_info.value)
    finally:
        for mod_name in _FAKE_MODS:
            sys.modules.pop(mod_name, None)


def test_resolve_unique_op_not_found_suggests_similar() -> None:
    """短名未找到 → ValueError 文案带原短名、相似类名建议与下一步指引。"""
    with pytest.raises(ValueError, match='未找到类名 MapTransportt') as exc_info:
        resolve_unique_op('MapTransportt')
    message = str(exc_info.value)
    # 建议段里要有正确拼写(整词匹配,不被原短名 MapTransportt 自己凑数)
    assert re.search(r'最接近的类名: .*\bMapTransport\b', message)
    assert 'list_operations' in message


def test_resolve_unique_op_rejects_application_class_short_name() -> None:
    """应用类只收完整 op_id:类名不在扫描缓存里,短名按「未找到」拒绝(应用走 run_standalone_app)。"""
    with pytest.raises(ValueError, match='未找到类名 RedemptionCodeApp'):
        resolve_unique_op('RedemptionCodeApp')


# ---------- filter_operation_list(list_operations / GET /game/operations 的清单过滤)----------

def _fake_scan_result() -> OperationListResult:
    """三条假条目的扫描结果:两条类名含 transport(分属两个模块),一条在另一个承载包。"""
    return OperationListResult(operations=[
        OperationInfo(op_id='zzz_od.operation.map_transport.MapTransport',
                      class_name='MapTransport', module='zzz_od.operation.map_transport'),
        OperationInfo(op_id='zzz_od.operation.transport.Transport',
                      class_name='Transport', module='zzz_od.operation.transport'),
        OperationInfo(op_id='zzz_od.hollow_zero.battle.auto_battle.AutoBattle',
                      class_name='AutoBattle', module='zzz_od.hollow_zero.battle.auto_battle'),
    ], failures=['zzz_od.operation.demo: 导入失败示例'])


def test_filter_operation_list_query() -> None:
    """query 按完整 op_id 子串过滤(大小写不敏感、首尾空白忽略);空 = 全量,无命中返回空列表。

    ``total`` 恒为过滤前的全量数——带 query 时调用方据此分得清「清单本来就空」和
    「关键字没命中任何一条」。
    """
    result = _fake_scan_result()
    # 不传 / 纯空白 = 全量:原序保留,failures 不过滤原样带出
    full = filter_operation_list(result)
    assert [o.op_id for o in full.operations] == [o.op_id for o in result.operations]
    assert full.total == 3
    assert full.failures == result.failures
    assert filter_operation_list(result, '   ') == full

    # 类名词(大小写不敏感 + 首尾空白)命中两条;模块路径里的词命中一条
    assert [o.class_name for o in filter_operation_list(result, '  TRANSPORT ').operations] == [
        'MapTransport', 'Transport']
    assert [o.class_name for o in filter_operation_list(result, 'hollow_zero').operations] == ['AutoBattle']

    # 无命中:operations 为空,total 仍是全量数
    miss = filter_operation_list(result, '不存在的关键字xyz')
    assert miss.operations == []
    assert miss.total == 3
    assert miss.failures == result.failures


# ---------- validate_args ----------

def test_validate_args_accepts_simple(mock_ctx: MagicMock) -> None:
    """MapTransport 提齐全的标量参数 → None(通过)。"""
    from zzz_od.operation.map_transport import MapTransport
    assert validate_args(MapTransport, {'area_name': '六分街', 'tp_name': '黑糖工作室'}) is None


def test_validate_args_rejects_missing_required(mock_ctx: MagicMock) -> None:
    """必填参数缺失 → 返错误描述。"""
    from zzz_od.operation.map_transport import MapTransport
    err = validate_args(MapTransport, {'area_name': '六分街'})
    assert err is not None
    assert 'tp_name' in err


def test_validate_args_coercible_dataclass(mock_ctx: MagicMock) -> None:
    """NotoriousHunt 必填 plan: ChargePlanItem(@dataclass+from_dict)→ 缺参拒;传 dict 接受(可反序列化)。"""
    from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
    # 缺必填 → 拒
    err_missing = validate_args(NotoriousHunt, {})
    assert err_missing is not None
    assert 'plan' in err_missing
    # 传 dict → 接受(coercible:实例化前用 from_dict 反序列化)
    assert validate_args(NotoriousHunt, {'plan': {'mission_type_name': 'x'}}) is None


def test_validate_args_coercible_requires_dict(mock_ctx: MagicMock) -> None:
    """coercible 参数(ChargePlanItem)值必须是 dict;标量/列表/None 拒绝(否则绕过 coerce,错误类型进 op 构造)。"""
    from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
    for bad in ([], '字符串', None, 42):
        err = validate_args(NotoriousHunt, {'plan': bad})
        assert err is not None, f'{bad!r} 应被拒'
        assert 'plan' in err
        assert 'dict' in err


def test_validate_args_accepts_no_extra_params(mock_ctx: MagicMock) -> None:
    """只有 ctx 参数的 op(如 OpenAndEnterGame),空 args → None。"""
    from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame
    assert validate_args(OpenAndEnterGame, {}) is None


# ---------- coerce_dataclass_params ----------

def test_coerce_dataclass_params_converts_dict() -> None:
    """@dataclass+from_dict 参数的 dict 值 → 反序列化为实例。"""
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
    from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
    coerced = coerce_dataclass_params(
        NotoriousHunt, {'plan': {'category_name': '恶名狩猎', 'plan_times': 2}},
    )
    assert isinstance(coerced['plan'], ChargePlanItem)
    assert coerced['plan'].category_name == '恶名狩猎'
    assert coerced['plan'].plan_times == 2


def test_coerce_dataclass_params_passthrough_non_dict() -> None:
    """非 coercible 参数原样保留;返回新 dict(不就地改入参)。"""
    from zzz_od.operation.map_transport import MapTransport
    args = {'area_name': '六分街', 'tp_name': '黑糖工作室'}
    coerced = coerce_dataclass_params(MapTransport, args)
    # 标量参数原样
    assert coerced == args
    # 不就地改入参(返回新 dict)
    assert coerced is not args


# ---------- describe_operation ----------

def test_describe_operation_reflects_params(mock_ctx: MagicMock) -> None:
    """describe_operation 纯反射参数 schema,标 json_serializable。"""
    info = describe_operation(mock_ctx, 'zzz_od.operation.map_transport.MapTransport')
    assert info['op_id'] == 'zzz_od.operation.map_transport.MapTransport'
    assert info['class_name'] == 'MapTransport'
    param_names = [p['name'] for p in info['params']]
    assert param_names == ['area_name', 'tp_name']
    # 标量参数 json_serializable=True
    assert all(p['json_serializable'] for p in info['params'])
    # 全必填且可序列化 → debuggable=True
    assert info['debuggable'] is True


def test_describe_operation_marks_coercible_param(mock_ctx: MagicMock) -> None:
    """@dataclass+from_dict 参数(ChargePlanItem)标 json_serializable=False、coercible=True、debuggable=True。"""
    info = describe_operation(
        mock_ctx, 'zzz_od.operation.compendium.notorious_hunt.NotoriousHunt',
    )
    plan = next(p for p in info['params'] if p['name'] == 'plan')
    assert plan['required'] is True
    assert plan['json_serializable'] is False
    assert plan['coercible'] is True
    # coercible 参数可从 dict 传 → debuggable=True
    assert info['debuggable'] is True


def test_describe_operation_short_name_backfills_full_op_id(mock_ctx: MagicMock) -> None:
    """短名唯一命中 → 单条 schema,op_id 回填完整形态(与多命中形态靠有无 ambiguous 键区分)。"""
    info = describe_operation(mock_ctx, _REAL_SHORT)
    assert 'ambiguous' not in info
    assert info['op_id'] == _REAL_FULL
    assert info['class_name'] == _REAL_SHORT


def test_describe_operation_ambiguous_returns_all_matches(mock_ctx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """短名多命中 → {ambiguous, count, matches[]} 全部候选:正常结果不是报错,每条候选都是完整描述。

    与 run 入口的「多命中拒绝」不同:describe 只读,把候选全摆出来让调用方挑;
    用法引导(换完整 op_id 重查)住在输出模型 ambiguous 字段的描述里,返回体不带 hint。
    """
    fake_ids = _install_ambiguous_scan(monkeypatch)
    try:
        info = describe_operation(mock_ctx, _AMBIGUOUS_NAME)
    finally:
        for mod_name in _FAKE_MODS:
            sys.modules.pop(mod_name, None)
    assert info['ambiguous'] is True
    assert info['count'] == 2
    assert sorted(m['op_id'] for m in info['matches']) == sorted(fake_ids)
    for match in info['matches']:
        assert {'class_name', 'module', 'description', 'params', 'debuggable'} <= set(match)
    assert 'hint' not in info
