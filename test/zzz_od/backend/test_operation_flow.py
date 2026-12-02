"""operation_flow 静态提取、解析层与 MCP 适配层的单元测试。

锁的设计约定(镜像 ``Operation._analyse_node_annotations`` / ``_init_network`` /
``_get_next_node`` 的运行时语义):
- ``ignore_status`` 静态归一:status 边不被标兜底(裸赋值归一在
  ``OperationEdge.__init__``);
- 断名边(``from_node`` 为 None)不计入度 / 不参与 BFS / 不进 ``←入:`` 计数,
  ``edges`` 垫底、挂去向节点侧 ``←✗`` 呈现;
- 兜底边生效是双模语义:无 status 返回时首条生效、带 status 返回且无
  匹配时末条生效(``_get_next_node`` 的 break 与 final 覆盖两分支);
- 同名双显式起点归 ``duplicate_node_name`` 不报 ``multiple_start``
  (运行时判定条件 ``start_node.cn != node.cn`` 放过同名)。

解析层:完整 op_id 实时解析;类名短名只匹配扫描缓存(未找到附相似类名,多命中只列候选 op_id)。
全量回归:扫描根下全部 Operation 子类零 error 级诊断(warn 级可有意为之,不锁)。
MCP 适配层:只读标注、不碰 backend、失败走异常通道。

fake op 类全部定义在本文件内(真装饰器),零实例化、零副作用。
"""
import importlib
import inspect
import re
import sys
import types
from unittest.mock import MagicMock

import pytest

from one_dragon.base.operation.application_base import Application
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from zzz_od.backend import operation_flow, operation_registry
from zzz_od.backend.mcp.app import create_mcp_server
from zzz_od.backend.operation_flow import (
    describe_operation_flow,
    extract_operation_flow,
)
from zzz_od.backend.schemas import (
    FlowAmbiguousResult,
    FlowNode,
    FlowOut,
    FlowResult,
    OperationInfo,
    OperationListResult,
)


class _FakeNormalFlow(Operation):
    """正常提取样本:多分支 / status 边 / 兜底边 / 汇聚点 / 环。

    方法名字母序(battle < choose_team < choose_times < settle < transport)
    即注解扫描序,边构建序 = 方法字母序 × 方法内装饰器自下而上。
    """

    @node_from(from_name='选择配队', success=False)
    @node_from(from_name='选择配队')
    @operation_node(name='战斗', node_max_retry_times=2)
    def battle(self) -> OperationRoundResult:
        return None

    @node_from(from_name='传送', status='跳过传送')
    @node_from(from_name='选择次数')
    @operation_node(name='选择配队')
    def choose_team(self) -> OperationRoundResult:
        return None

    @node_from(from_name='传送')
    @operation_node(name='选择次数', timeout_seconds=30.0)
    def choose_times(self) -> OperationRoundResult:
        return None

    @node_from(from_name='战斗')
    @operation_node(name='结算')
    def settle(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeDanglingEdges(Operation):
    """断名边样本:from 悬空挂 to 侧,不计入度 / 不进 ``←入:`` 计数 / 垫底。"""

    @node_from(from_name='幽灵来源', status='坏状态')
    @node_from(from_name='传送')
    @operation_node(name='选择配队')
    def choose_team(self) -> OperationRoundResult:
        return None

    @node_from(from_name='幽灵来源2')
    @node_from(from_name='传送', status='直达')
    @operation_node(name='结束')
    def finish(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeDanglingAutoStart(Operation):
    """断名边不计入度:唯一节点仍自动判定为起点,不误报 no_start。"""

    @node_from(from_name='幽灵')
    @operation_node(name='唯一')
    def only(self) -> OperationRoundResult:
        return None


class _FakeDuplicateName(Operation):
    """重复节点名 + 同名双显式起点:归 duplicate_node_name,不报 multiple_start。"""

    @operation_node(name='处理', is_start_node=True)
    def handle_a(self) -> OperationRoundResult:
        return None

    @node_from(from_name='处理')
    @operation_node(name='处理', is_start_node=True)
    def handle_b(self) -> OperationRoundResult:
        return None


class _FakeMultipleStart(Operation):
    """不同名显式双起点。"""

    @operation_node(name='甲', is_start_node=True)
    def a(self) -> OperationRoundResult:
        return None

    @operation_node(name='乙', is_start_node=True)
    def b(self) -> OperationRoundResult:
        return None


class _FakeNoStart(Operation):
    """环图零起点:报 no_start 且不逐节点报 unreachable。"""

    @node_from(from_name='乙')
    @operation_node(name='甲')
    def a(self) -> OperationRoundResult:
        return None

    @node_from(from_name='甲')
    @operation_node(name='乙')
    def b(self) -> OperationRoundResult:
        return None


class _FakeUnreachable(Operation):
    """孤岛节点:显式起点存在时不进自动起点判定,报 unreachable。"""

    @operation_node(name='孤岛')
    def island(self) -> OperationRoundResult:
        return None

    @node_from(from_name='起点')
    @operation_node(name='中转')
    def mid(self) -> OperationRoundResult:
        return None

    @operation_node(name='起点', is_start_node=True)
    def start(self) -> OperationRoundResult:
        return None


class _FakeDupFallbackMixed(Operation):
    """同方向多条兜底边(末条异目标):双模生效 message 按构建序指认首末。"""

    @node_from(from_name='传送')
    @node_from(from_name='传送')
    @operation_node(name='甲')
    def go_a(self) -> OperationRoundResult:
        return None

    @node_from(from_name='传送')
    @operation_node(name='乙')
    def go_b(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeDupFallbackSameTarget(Operation):
    """同方向同目标冗余兜底边:目标相同无路径丢失。"""

    @node_from(from_name='传送')
    @node_from(from_name='传送')
    @operation_node(name='甲')
    def go_a(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeFallbackByDirection(Operation):
    """成功/失败各一条兜底边:按方向分组不冲突,零诊断。"""

    @node_from(from_name='传送', success=False)
    @node_from(from_name='传送')
    @operation_node(name='甲')
    def go_a(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeEdgeOnNonNode(Operation):
    """边挂在未装饰方法上:边被丢弃(镜像运行时 continue 分支)+ warn。"""

    @node_from(from_name='传送')
    def not_a_node(self) -> OperationRoundResult:
        return None

    @node_from(from_name='传送')
    @operation_node(name='下一步')
    def next_step(self) -> OperationRoundResult:
        return None

    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        return None


class _FakeQuoteEscape(Operation):
    """mermaid 转义样本:label / 边标注内的英文双引号替换全角。"""

    @node_from(from_name='幽灵"源"', status='带"引号"状态')
    @operation_node(name='落点"引号"')
    def target(self) -> OperationRoundResult:
        return None


class _FakeAppFlow(Application):
    """Application 子类样本:类级提取对 app 同样成立(app 是编排重灾区)。"""

    @node_from(from_name='准备')
    @operation_node(name='收尾')
    def finish(self) -> OperationRoundResult:
        return None

    @operation_node(name='准备', is_start_node=True)
    def prepare(self) -> OperationRoundResult:
        return None


def _codes(result: FlowResult) -> list[str]:
    return [d.code for d in result.diagnostics]


# ===== 正常图提取(结构 / 文本图 / mermaid)=====

def test_extract_normal_flow_structure() -> None:
    """BFS 执行序、字段透传、ignore_status 归一(status 边不误标兜底)。"""
    flow = extract_operation_flow(_FakeNormalFlow)
    assert flow.start_node == '传送'
    assert flow.node_count == 5
    assert flow.edge_count == 6
    assert flow.mermaid is None
    # BFS 序:从起点按出边构建序首次发现,不按字母序
    assert [(n.cn, n.method) for n in flow.nodes] == [
        ('传送', 'transport'), ('选择配队', 'choose_team'),
        ('选择次数', 'choose_times'), ('战斗', 'battle'), ('结算', 'settle')]
    assert all(n.reachable for n in flow.nodes)
    assert flow.nodes[0].is_start_node is True
    assert flow.nodes[3].node_max_retry_times == 2
    assert flow.nodes[2].timeout_seconds == 30.0
    # edges 序:from 节点 BFS 序 × 组内构建序
    assert [(e.from_node, e.to_node) for e in flow.edges] == [
        ('传送', '选择配队'), ('传送', '选择次数'),
        ('选择配队', '战斗'), ('选择配队', '战斗'),
        ('选择次数', '选择配队'), ('战斗', '结算')]
    status_edge = flow.edges[0]
    assert status_edge.status == '跳过传送'
    # 归一锚点:desc.ignore_status 裸值 True,归一后 status 边必为 False
    assert status_edge.ignore_status is False
    assert all(e.ignore_status is True for e in flow.edges[1:])
    assert flow.diagnostics == []


def test_extract_normal_flow_text() -> None:
    """flow 文本图:头部摘要 + 图例、边标注记号、←入: 仅入边>=2 标注。"""
    flow = extract_operation_flow(_FakeNormalFlow)
    lines = flow.flow.splitlines()
    assert '_FakeNormalFlow' in lines[0]
    assert '5节点 6边 · 起点=传送' in lines[0]
    assert lines[1].startswith('# 图例:')
    assert '[起点] 传送 (method=transport)' in lines
    assert '  ├─(成功·status=跳过传送)→ 选择配队' in lines
    assert '  └─(兜底·成功)→ 选择次数' in lines
    assert '  └─(兜底·失败)→ 战斗' in lines
    # 汇聚点列来源(按来源节点 BFS 序);单入边节点不标
    assert '选择配队 (method=choose_team) ←入: 传送, 选择次数' in lines
    assert '选择次数 (method=choose_times)' in lines
    # 入边 >=2 触发标注(两条入边同来源也计),来源去重
    assert '战斗 (method=battle) ←入: 选择配队' in lines
    assert '结算 (method=settle) [终点]' in lines


def test_extract_normal_flow_mermaid() -> None:
    """mermaid 渲染:引号 label / 引号边标注 / classDef / BFS 序编号。"""
    flow = extract_operation_flow(_FakeNormalFlow, mermaid=True)
    lines = flow.mermaid.splitlines()
    assert lines[0] == 'flowchart TD'
    assert '  n1["传送"]:::start' in lines
    assert '  n1 -->|"成功·status=跳过传送"| n2' in lines
    assert '  n1 -->|"兜底·成功"| n3' in lines
    assert '  classDef start fill:#c8e6c9' in lines
    assert '  classDef unreachable stroke:#e53935,stroke-dasharray:5 5' in lines
    assert '  classDef missing fill:#ffcdd2' in lines


# ===== 诊断各 code =====

def test_diag_missing_node() -> None:
    """missing_node:error 级,message 带悬空来源名与指向节点。"""
    result = extract_operation_flow(_FakeDanglingEdges)
    assert _codes(result) == ['missing_node', 'missing_node']
    first = result.diagnostics[0]
    assert first.level == 'error'
    assert '幽灵来源' in first.message
    assert '选择配队' in first.message


def test_diag_duplicate_node_name_absorbs_same_name_starts() -> None:
    """同名双显式起点归 duplicate_node_name,不报 multiple_start。"""
    result = extract_operation_flow(_FakeDuplicateName)
    assert _codes(result) == ['duplicate_node_name']
    assert result.diagnostics[0].level == 'error'
    message = result.diagnostics[0].message
    assert '处理' in message and 'handle_a' in message and 'handle_b' in message
    # 起点仍可判定(同名覆盖语义),nodes 靠 method 区分全保留
    assert result.start_node == '处理'
    assert [n.method for n in result.nodes] == ['handle_a', 'handle_b']


def test_diag_multiple_start() -> None:
    """不同名显式多起点:multiple_start 且 start_node=None。"""
    result = extract_operation_flow(_FakeMultipleStart)
    assert _codes(result) == ['multiple_start']
    assert result.diagnostics[0].level == 'error'
    message = result.diagnostics[0].message
    assert '甲' in message and '乙' in message
    assert result.start_node is None


def test_diag_no_start_without_unreachable_spam() -> None:
    """环图零起点:no_start 时不逐节点报 unreachable,由 reachable 表达。"""
    result = extract_operation_flow(_FakeNoStart)
    assert _codes(result) == ['no_start']
    assert result.diagnostics[0].level == 'error'
    assert result.start_node is None
    assert all(n.reachable is False for n in result.nodes)
    # 起点缺失退化为 cn 字母序全列(乙 < 甲)
    assert [n.cn for n in result.nodes] == ['乙', '甲']
    assert '起点=无' in result.flow.splitlines()[0]


def test_diag_unreachable_node() -> None:
    """孤岛节点:不可达 warn;显式起点存在时不进自动起点判定。"""
    result = extract_operation_flow(_FakeUnreachable)
    assert _codes(result) == ['unreachable_node']
    assert result.diagnostics[0].level == 'warn'
    assert '孤岛' in result.diagnostics[0].message
    assert result.start_node == '起点'
    # 不可达垫底
    assert result.nodes[-1].cn == '孤岛'
    assert result.nodes[-1].reachable is False
    assert '[不可达]' in result.flow


def test_diag_duplicate_fallback_edge_dual_mode() -> None:
    """兜底边冗余:双模 message(首条/末条按构建序),同目标注明无路径丢失。"""
    mixed = extract_operation_flow(_FakeDupFallbackMixed)
    mixed_diags = [d for d in mixed.diagnostics if d.code == 'duplicate_fallback_edge']
    assert len(mixed_diags) == 1
    assert mixed_diags[0].level == 'warn'
    assert '3 条兜底边' in mixed_diags[0].message
    assert '第 1 条生效（→甲）' in mixed_diags[0].message
    assert '最后 1 条生效（→乙）' in mixed_diags[0].message
    assert '目标相同无路径丢失' not in mixed_diags[0].message

    same = extract_operation_flow(_FakeDupFallbackSameTarget)
    same_diags = [d for d in same.diagnostics if d.code == 'duplicate_fallback_edge']
    assert len(same_diags) == 1
    assert same_diags[0].level == 'warn'
    assert '目标相同无路径丢失' in same_diags[0].message

    # 不同方向的兜底边运行时先被 success 过滤,不构成冲突
    assert 'duplicate_fallback_edge' not in _codes(
        extract_operation_flow(_FakeFallbackByDirection))


def test_diag_edge_on_non_node() -> None:
    """边挂非节点方法:warn 且边不进图(镜像运行时静默丢弃)。"""
    result = extract_operation_flow(_FakeEdgeOnNonNode)
    assert _codes(result) == ['edge_on_non_node']
    assert result.diagnostics[0].level == 'warn'
    assert 'not_a_node' in result.diagnostics[0].message
    assert len(result.edges) == 1


# ===== 断名边图论口径 =====

def test_dangling_edge_graph_semantics() -> None:
    """断名边:不计入度 / 不进 ←入: 计数 / edges[] 垫底 / 挂 to 侧呈现。"""
    result = extract_operation_flow(_FakeDanglingEdges, mermaid=True)
    # 断名边不进 ←入: 计数(选择配队业务入边 1 条 + 断名 1 条,仍不标注)
    assert '选择配队 (method=choose_team) [终点] ←✗不存在的来源「幽灵来源」(成功·status=坏状态)' \
        in result.flow.splitlines()
    assert '←入:' not in result.flow
    # edges[] 断名垫底且 from_node=None
    assert [e.from_node for e in result.edges] == ['传送', '传送', None, None]
    # mermaid 幽灵来源虚拟节点标红,断名边垫底输出
    m_lines = result.mermaid.splitlines()
    assert '  n4["✗「幽灵来源」"]:::missing' in m_lines
    assert '  n5["✗「幽灵来源2」"]:::missing' in m_lines
    assert '  n4 -->|"成功·status=坏状态"| n2' in m_lines


def test_dangling_edge_not_counted_for_start() -> None:
    """断名边不计入度:唯一节点不被断名入边指成非起点,no_start 零误报。"""
    result = extract_operation_flow(_FakeDanglingAutoStart)
    assert result.start_node == '唯一'
    assert 'no_start' not in _codes(result)


def test_mermaid_quote_escape() -> None:
    """mermaid 转义:label / 幽灵名 / 边标注内英文双引号替换全角;flow 不转义。"""
    result = extract_operation_flow(_FakeQuoteEscape, mermaid=True)
    m_lines = result.mermaid.splitlines()
    assert '  n1["落点＂引号＂"]:::start' in m_lines
    assert '  n2["✗「幽灵＂源＂」"]:::missing' in m_lines
    assert '  n2 -->|"成功·status=带＂引号＂状态"| n1' in m_lines
    assert '←✗不存在的来源「幽灵"源"」(成功·status=带"引号"状态)' in result.flow


def test_empty_base_class_no_diagnostics() -> None:
    """零节点基类:不做起点判定,零诊断(节点由子类提供,从不单独运行)。"""

    class _EmptyBase(Operation):
        def handle(self) -> OperationRoundResult:
            return None

    result = extract_operation_flow(_EmptyBase)
    assert result.diagnostics == []
    assert result.start_node is None
    assert result.nodes == []


# ===== 解析层(完整 op_id / 短名 / 多命中候选)=====

_REAL_FULL = 'zzz_od.operation.map_transport.MapTransport'
_REAL_SHORT = 'MapTransport'
# 同名假类的两个承载模块(动态注册进 sys.modules,收尾必须移除——进程级全局)
_FAKE_MODS = ('zzz_flow_test_fake_pkg.a', 'zzz_flow_test_fake_pkg.b')
_AMBIGUOUS_NAME = 'FakeAmbiguousFlowOp'


def _install_ambiguous_scan(monkeypatch) -> list[str]:
    """注册同名假类到两个假模块并 patch 扫描结果,返回两个假 op_id。"""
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
        operation_registry, 'scan_operations',
        lambda _ctx, refresh=False: fake)
    return [o.op_id for o in operations]


def test_resolve_full_op_id_real_class() -> None:
    """完整 op_id 解析真实类:回填的定位信息指向该类,返回完整结构(不锁真实节点/边内容)。"""
    flow = describe_operation_flow(_REAL_FULL)
    assert isinstance(flow, FlowResult)
    assert flow.op_id == _REAL_FULL
    assert flow.class_name == _REAL_SHORT
    assert flow.module == 'zzz_od.operation.map_transport'
    assert flow.mermaid is None
    assert isinstance(flow.flow, str)


def test_resolve_invalid_op_id_raises() -> None:
    """非法 op_id:核心层 raise(ValueError),MCP/HTTP 适配层再转 tool error / {error}。"""
    with pytest.raises(ValueError):
        describe_operation_flow('no.such.module.NoSuchOp')


def test_resolve_short_name_unique() -> None:
    """短名唯一命中:op_id 回填完整形态。"""
    flow = describe_operation_flow(_REAL_SHORT)
    assert isinstance(flow, FlowResult)
    assert flow.op_id == _REAL_FULL


def test_resolve_ambiguous_returns_candidates(monkeypatch) -> None:
    """短名多命中:轻量候选形态(只列候选 op_id,不带参数 schema 与提示语)。"""
    fake_ids = _install_ambiguous_scan(monkeypatch)
    try:
        result = describe_operation_flow(_AMBIGUOUS_NAME)
    finally:
        for mod_name in _FAKE_MODS:
            sys.modules.pop(mod_name, None)
    assert isinstance(result, FlowAmbiguousResult)
    assert result.ambiguous is True
    assert result.count == 2
    assert sorted(result.candidates) == sorted(fake_ids)
    # 提示语住在输出模型 ambiguous 字段的描述里,返回体不带 hint
    assert not hasattr(result, 'hint')


def test_resolve_short_name_not_found_suggests_similar() -> None:
    """短名未找到:ValueError 文案带原短名、相似类名建议与下一步指引;没有相似名时不带建议段。"""
    with pytest.raises(ValueError, match=r'未找到类名 MapTransportt') as exc_info:
        describe_operation_flow('MapTransportt')
    message = str(exc_info.value)
    # 建议段里要有正确拼写(整词匹配,不被原短名 MapTransportt 自己凑数)
    assert re.search(r'最接近的类名: .*\bMapTransport\b', message)
    assert 'list_operations' in message

    with pytest.raises(ValueError, match='未找到类名 NoSuchOpXyz') as exc_info:
        describe_operation_flow('NoSuchOpXyz')
    assert '最接近的类名' not in str(exc_info.value)


# ===== 全量回归(扫描根下全部 Operation 子类零 error 诊断)=====

def _collect_scan_root_operation_classes() -> list[type[Operation]]:
    """枚举扫描根下定义的全部 Operation 子类(不做可运行过滤)。

    用注册表的扫描根与模块遍历:换扫描根时回归范围自动跟着变。可运行 op、Application
    子类与中间基类一并收——基类的节点图会被每个子类继承,基类里的编排错误在全部子类上复现。
    """
    classes: list[type[Operation]] = []
    for pkg in operation_registry._SCAN_ROOTS:
        for module_name in operation_registry._iter_py_modules(pkg):
            mod = importlib.import_module(module_name)
            for attr in vars(mod).values():
                if (inspect.isclass(attr) and issubclass(attr, Operation)
                        and attr.__module__ == module_name):
                    classes.append(attr)
    return classes


def test_full_regression_zero_error() -> None:
    """全量回归:扫描根下全部 Operation 子类静态提取零 error 级诊断。

    编排错误(断名边/重复名/多起点/零起点)从「运行期才炸」变成
    「改完跑测试即炸」——error 级与运行时 raise 一一对应;warn 级
    (不可达/兜底冗余)存量允许,不在断言内。
    """
    classes = _collect_scan_root_operation_classes()
    # 范围非空且同时含应用类与可运行 op(防枚举被改窄后静默变成空转;不锁条数)
    assert any(issubclass(cls, Application) for cls in classes)
    assert any(operation_registry._is_runnable_op(cls.__module__, cls) for cls in classes)

    offenders: list[str] = []
    for cls in classes:
        op_id = f'{cls.__module__}.{cls.__name__}'
        result = describe_operation_flow(op_id)
        errors = [d.code for d in result.diagnostics if d.level == 'error']
        if errors:
            offenders.append(f'{op_id}: {", ".join(errors)}')
    assert not offenders, '存在编排错误(运行时必炸):\n' + '\n'.join(offenders)


# ===== Application 子类可达(类直入,不走解析层)=====

def test_application_class_extractable() -> None:
    """Application 子类经类直入提取:与裸 op 同结构(app 是编排重灾区)。"""
    result = extract_operation_flow(_FakeAppFlow)
    assert result.start_node == '准备'
    assert result.node_count == 2
    assert result.edge_count == 1
    assert result.diagnostics == []


# ===== MCP 适配层(只读 / 不碰 backend / 异常透传)=====

def _small_flow() -> FlowResult:
    """适配层用例的小结果:只看转换与透传,内容不锁。"""
    return FlowResult(
        op_id=_REAL_FULL, class_name=_REAL_SHORT, module='zzz_od.operation.map_transport',
        start_node='选择区域', node_count=1, edge_count=0, flow='# MapTransport', mermaid=None,
        nodes=[FlowNode(cn='选择区域', method='choose_area', is_start_node=True,
                        timeout_seconds=None, node_max_retry_times=3, reachable=True)],
        edges=[], diagnostics=[], notes=[],
    )


def test_tool_read_only_and_does_not_touch_backend(monkeypatch) -> None:
    """工具标只读、返回 FlowOut,且全程不碰 backend。

    核心函数纯反射:一句「运行中可调、上下文未就绪也可调」的前提;工具工厂保留 backend
    形参只为与既有工厂对齐签名。backend 用全新 mock——工具偷偷调了 backend 会落进 mock_calls。
    """
    monkeypatch.setattr(operation_flow, 'describe_operation_flow',
                        lambda _op_id, mermaid=False: _small_flow())
    backend = MagicMock()
    tools = create_mcp_server(backend)._tool_manager._tools
    assert tools['describe_operation_flow'].annotations.read_only_hint is True
    out = tools['describe_operation_flow'].fn(op_id='MapTransport')
    assert isinstance(out, FlowOut)
    assert backend.mock_calls == []


def test_tool_error_passes_through() -> None:
    """解析失败:ValueError 原样透传(由 MCP 框架转 tool error),不兜成带 error 键的字典。"""
    tools = create_mcp_server(MagicMock())._tool_manager._tools
    with pytest.raises(ValueError, match='无法导入模块 no.such.module'):
        tools['describe_operation_flow'].fn(op_id='no.such.module.NoSuchOp')
