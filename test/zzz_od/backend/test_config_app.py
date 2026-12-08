"""MCP config 工具族(add/delete/update/get/set)最小闭环单测:验校验前置(拒非法)+ 合法调领域方法。

mock backend/ctx/compendium_service/config,不触真实游戏/配置。

返回口径(od-dev-write-backend skill §2.5):成功返回确认文案(str)或 ``ConfigReadOut``,
不带 ``ok`` 信封与入参回显;校验拒绝 raise ``ConfigError``(文案沿用原拒绝分支)。
describe / list 两件的 schema 组装见 test_config_describe.py。
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from one_dragon.base.config.config_item import ConfigItem
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
from zzz_od.backend.mcp.config_app import (
    ConfigError,
    make_add_config_item,
    make_delete_config_item,
    make_get_config,
    make_set_config,
    make_update_config_item,
)
from zzz_od.backend.schemas import ConfigReadOut


def _plan(plan_id: str, **kwargs) -> ChargePlanItem:
    """造一条合法的体力计划项(基础材料),``plan_id`` 由用例指定。"""
    return ChargePlanItem(
        category_name='实战模拟室', mission_type_name='基础材料',
        mission_name='调查专项', plan_id=plan_id, **kwargs,
    )


def _make_backend(
    legal_category: str = '实战模拟室',
    legal_mission_type: str = '基础材料',
    legal_mission: str = '调查专项',
):
    """mock backend + ctx + compendium_service + config(ChargePlanConfig-like)。"""
    compendium = MagicMock()
    compendium.get_charge_plan_category_list = lambda: [ConfigItem('x', legal_category)]
    compendium.get_charge_plan_mission_type_list = lambda c: [ConfigItem('x', legal_mission_type)]
    compendium.get_charge_plan_mission_list = lambda c, m: [ConfigItem('x', legal_mission)]

    config = MagicMock()
    config.plan_list = []
    config.add_plan = MagicMock()

    run_context = MagicMock()
    run_context.get_config = MagicMock(return_value=config)

    ctx = MagicMock()
    ctx.compendium_service = compendium
    ctx.run_context = run_context
    ctx.current_instance_idx = 2

    backend = MagicMock()
    backend.ctx = ctx
    return backend, config


def test_add_config_item_legal_calls_add_plan():
    """合法 plan → 确认文案带新增项 id + add_plan 被调(写穿领域方法)。"""
    backend, config = _make_backend()
    # 对齐真实 add_plan(追加进 plan_list):确认文案的 id 取自追加后的尾项
    config.add_plan.side_effect = config.plan_list.append
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('charge_plan', 'plan_list', {
        'category_name': '实战模拟室',
        'mission_type_name': '基础材料',
        'mission_name': '调查专项',
        'plan_times': 1,
    }))
    assert config.add_plan.called
    item = config.add_plan.call_args[0][0]
    assert item.category_name == '实战模拟室'
    assert result == f'已新增 charge_plan/plan_list 项,标识 id={item.plan_id}(delete_config_item 用该 id 定位)'


def test_add_config_item_illegal_mission_type_rejected():
    """非法 mission_type → raise ConfigError(文案含字段名)+ add_plan 不调(校验前置拦)。"""
    backend, config = _make_backend()
    tool = make_add_config_item(backend)
    with pytest.raises(ConfigError, match='mission_type'):
        asyncio.run(tool('charge_plan', 'plan_list', {
            'category_name': '实战模拟室',
            'mission_type_name': '不存在的类型',
            'mission_name': '调查专项',
        }))
    assert not config.add_plan.called


def test_add_config_item_unsupported_app_rejected():
    """不支持的 app_id → raise ConfigError(路由表无)。"""
    backend, _ = _make_backend()
    tool = make_add_config_item(backend)
    with pytest.raises(ConfigError, match='不支持'):
        asyncio.run(tool('unknown_app', 'plan_list', {}))


# === notorious_hunt ===

def _make_notorious_hunt_backend(legal_mission_type: str = '猎血清道夫'):
    """mock backend for notorious_hunt(恶名狩猎域 mission_type 校验)。"""
    compendium = MagicMock()
    compendium.get_notorious_hunt_plan_mission_type_list = lambda c: [ConfigItem('x', legal_mission_type)]
    config = MagicMock()
    config.plan_list = []
    config.add_plan = MagicMock()
    config.delete_plan = MagicMock()
    run_context = MagicMock()
    run_context.get_config = MagicMock(return_value=config)
    ctx = MagicMock()
    ctx.compendium_service = compendium
    ctx.run_context = run_context
    ctx.current_instance_idx = 1
    backend = MagicMock()
    backend.ctx = ctx
    return backend, config


def test_add_notorious_hunt_legal():
    """合法恶名狩猎 mission_type → 确认文案 + add_plan 被调。"""
    backend, config = _make_notorious_hunt_backend()
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('notorious_hunt', 'plan_list', {
        'category_name': '恶名狩猎', 'mission_type_name': '猎血清道夫',
    }))
    assert result.startswith('已新增 notorious_hunt/plan_list 项,标识 id=')
    assert config.add_plan.called


def test_add_notorious_hunt_illegal():
    """非法 mission_type → raise ConfigError(恶名狩猎域校验)。"""
    backend, config = _make_notorious_hunt_backend()
    tool = make_add_config_item(backend)
    with pytest.raises(ConfigError, match='mission_type'):
        asyncio.run(tool('notorious_hunt', 'plan_list', {
            'category_name': '恶名狩猎', 'mission_type_name': '不存在',
        }))
    assert not config.add_plan.called


def test_delete_notorious_hunt():
    """delete by plan_id → 确认文案带 id + delete_plan 被调。"""
    from zzz_od.application.charge_plan.charge_plan_config import ChargePlanItem
    backend, config = _make_notorious_hunt_backend()
    plan = ChargePlanItem(category_name='恶名狩猎', mission_type_name='猎血清道夫', plan_id='nh-test-id')
    config.plan_list = [plan]
    tool = make_delete_config_item(backend)
    result = asyncio.run(tool('notorious_hunt', 'plan_list', 'nh-test-id'))
    assert result == '已删除 notorious_hunt/plan_list 项 id=nh-test-id'
    assert config.delete_plan.called


# === standalone_app ===

def _make_standalone_app_backend(
    registered_apps: set[str] | None = None,
    internal_apps: set[str] | None = None,
) -> tuple[MagicMock, SimpleNamespace]:
    """mock backend for standalone_app 的注册与固定入口校验。"""
    if registered_apps is None:
        registered_apps = {'coffee', 'charge_plan'}
    if internal_apps is None:
        internal_apps = set()
    # 用 SimpleNamespace 而非 MagicMock:MagicMock 的任意属性访问都 truthy,会让
    # add_config_item 里「有 plan_list 则取尾项 id」的判定走错分支(真实配置无 plan_list)
    config = SimpleNamespace(app_list=['coffee'])
    run_context = MagicMock()
    run_context.is_app_registered = lambda app_id: app_id in registered_apps
    run_context.is_app_standalone_available = (
        lambda app_id: app_id in registered_apps and app_id not in internal_apps
    )
    ctx = MagicMock()
    ctx.standalone_app_config = config
    ctx.run_context = run_context
    ctx.current_instance_idx = 1
    backend = MagicMock()
    backend.ctx = ctx
    return backend, config


def test_add_standalone_app_legal():
    """合法 app_id → 确认文案带新增项 id(app_list 追加)。"""
    backend, config = _make_standalone_app_backend()
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('standalone_app', 'app_list', {'app_id': 'charge_plan'}))
    assert result == '已新增 standalone_app/app_list 项,标识 id=charge_plan(delete_config_item 用该 id 定位)'
    assert 'charge_plan' in config.app_list


def test_add_standalone_app_unregistered():
    """未注册 app_id → raise ConfigError(is_app_registered 校验)。"""
    backend, config = _make_standalone_app_backend()
    tool = make_add_config_item(backend)
    with pytest.raises(ConfigError, match='未注册'):
        asyncio.run(tool('standalone_app', 'app_list', {'app_id': 'nonexistent'}))


def test_add_standalone_app_rejects_internal_app() -> None:
    """internal 应用不能写入 standalone app_list。"""
    backend, config = _make_standalone_app_backend(
        registered_apps={'coffee', 'internal_app'},
        internal_apps={'internal_app'},
    )
    tool = make_add_config_item(backend)

    # 终态错误通道:校验失败抛 ConfigError,不再返回 {'ok': False} 字典
    with pytest.raises(ConfigError, match='只能通过固定入口运行'):
        asyncio.run(tool(
            'standalone_app',
            'app_list',
            {'app_id': 'internal_app'},
        ))

    assert config.app_list == ['coffee']


def test_delete_standalone_app():
    """delete app_id → 确认文案带 id + app_list 移除。"""
    backend, config = _make_standalone_app_backend()
    tool = make_delete_config_item(backend)
    result = asyncio.run(tool('standalone_app', 'app_list', 'coffee'))
    assert result == '已删除 standalone_app/app_list 项 id=coffee'
    assert 'coffee' not in config.app_list


# === _group(一条龙) ===

def _make_group_backend(registered_apps: set[str] | None = None):
    """mock backend for _group(ApplicationGroupConfig 经 manager)。"""
    if registered_apps is None:
        registered_apps = {'coffee', 'charge_plan'}
    item = MagicMock()
    item.app_id = 'coffee'
    config = MagicMock()
    config._all_apps = [item]
    config.remove_app = MagicMock()
    group_manager = MagicMock()
    group_manager.get_one_dragon_group_config = MagicMock(return_value=config)
    run_context = MagicMock()
    run_context.is_app_registered = lambda app_id: app_id in registered_apps
    ctx = MagicMock()
    ctx.app_group_manager = group_manager
    ctx.run_context = run_context
    ctx.current_instance_idx = 1
    backend = MagicMock()
    backend.ctx = ctx
    return backend, config


def test_add_group_rejected():
    """_group add → 拒绝(app 由注册注入,不支持手动加)。

    拒绝来自领域方法 ``_group_add`` 抛的 ValueError,工具层不兜底、原样透传。
    """
    backend, config = _make_group_backend()
    tool = make_add_config_item(backend)
    with pytest.raises(ValueError, match='_group 不支持 add'):
        asyncio.run(tool('_group', 'app_list', {'app_id': 'coffee'}))


def test_delete_group():
    """delete app_id → 确认文案带 id + remove_app 被调。"""
    backend, config = _make_group_backend()
    tool = make_delete_config_item(backend)
    result = asyncio.run(tool('_group', 'app_list', 'coffee'))
    assert result == '已删除 _group/app_list 项 id=coffee'
    assert config.remove_app.called


# === update(按 plan_id 原位替换;体力计划 / 恶名狩猎两条路由共用同一个路由回调) ===

_CHARGE_PLAN_ITEM_DICT = {
    'category_name': '实战模拟室', 'mission_type_name': '基础材料',
    'mission_name': '调查专项', 'plan_times': 3,
}


@pytest.mark.parametrize(
    ('app_id', 'make_backend', 'item_dict'), [
        ('charge_plan', _make_backend, _CHARGE_PLAN_ITEM_DICT),
        ('notorious_hunt', _make_notorious_hunt_backend,
         {'category_name': '恶名狩猎', 'mission_type_name': '猎血清道夫', 'plan_times': 3}),
    ],
    ids=['charge_plan', 'notorious_hunt'],
)
def test_update_config_item_replaces_in_place(app_id, make_backend, item_dict):
    """按 plan_id 原位替换:列表顺序不变(不追加队尾)、plan_id 沿用原值、确认文案带 id。"""
    backend, config = make_backend()
    config.plan_list = [_plan('plan-a', plan_times=1), _plan('plan-b')]
    config.update_plan.side_effect = lambda idx, plan: config.plan_list.__setitem__(idx, plan)

    tool = make_update_config_item(backend)
    result = asyncio.run(tool(app_id, 'plan_list', 'plan-a', item_dict))

    assert result == f'已更新 {app_id}/plan_list 项 id=plan-a'
    # 首位还是 plan-a 且已换成新内容:原位替换,没有被挪到队尾,也没有换身份
    assert [p.plan_id for p in config.plan_list] == ['plan-a', 'plan-b']
    assert config.plan_list[0].plan_times == 3
    config.add_plan.assert_not_called()


@pytest.mark.parametrize(
    ('item_id', 'item_dict', 'match'), [
        # 项不存在:路由回调返回 False,工具层报未找到
        ('no-such-plan', _CHARGE_PLAN_ITEM_DICT, '未找到 id=no-such-plan'),
        # 副本不合法:写入前校验拦下
        ('plan-a', {**_CHARGE_PLAN_ITEM_DICT, 'mission_type_name': '不存在的类型'}, 'mission_type'),
        # item_dict 带了另一项的 plan_id:手里的条目内容不是要改的那条,拒绝
        ('plan-a', {**_CHARGE_PLAN_ITEM_DICT, 'plan_id': 'plan-b'}, '不一致'),
    ],
    ids=['not_found', 'illegal_mission_type', 'plan_id_mismatch'],
)
def test_update_config_item_rejects_before_write(item_id, item_dict, match):
    """找不到项 / 条目不合法 / 标识不一致 → raise ConfigError,拒绝即不写。"""
    backend, config = _make_backend()
    config.plan_list = [_plan('plan-a'), _plan('plan-b')]
    tool = make_update_config_item(backend)

    with pytest.raises(ConfigError, match=match):
        asyncio.run(tool('charge_plan', 'plan_list', item_id, item_dict))

    config.update_plan.assert_not_called()


def test_update_config_item_unsupported_route_rejected():
    """未开放 update 的路由(standalone_app 的 supported_ops 无 update)→ raise ConfigError。"""
    backend, _ = _make_standalone_app_backend()
    tool = make_update_config_item(backend)
    with pytest.raises(ConfigError, match='standalone_app 不支持 update'):
        asyncio.run(tool('standalone_app', 'app_list', 'coffee', {'app_id': 'coffee'}))


# === add 的 idx(插入位置;体力计划 / 恶名狩猎共用同一个路由回调,这里只走 charge_plan) ===

def test_add_config_item_idx_controls_insert_position():
    """idx 指定插入位置:新项落在该下标、原位项起整体后移;省略 idx(或 idx 等于当前列表长度)追加队尾;
    确认文案的 id 是新项自己的。"""
    backend, config = _make_backend()
    config.plan_list = [_plan('plan-a'), _plan('plan-b')]
    config.add_plan.side_effect = config.plan_list.append  # 对齐真实 add_plan(追加进 plan_list)
    tool = make_add_config_item(backend)

    head = asyncio.run(tool('charge_plan', 'plan_list', _CHARGE_PLAN_ITEM_DICT, idx=0))
    mid = asyncio.run(tool('charge_plan', 'plan_list', _CHARGE_PLAN_ITEM_DICT, idx=1))
    tail = asyncio.run(tool('charge_plan', 'plan_list', _CHARGE_PLAN_ITEM_DICT))
    # 前三步后列表长度 5:idx 等于长度是合法域的上边界,落在队尾
    tail_by_len = asyncio.run(tool('charge_plan', 'plan_list', _CHARGE_PLAN_ITEM_DICT, idx=5))

    def reported_id(result: str) -> str:
        return result.split('标识 id=')[1].split('(')[0]

    # 插头的在 0、插中间的在 1,既有两条保持先后、被整体顶到后面;省略 idx 的和 idx 等于长度的都在队尾
    assert [p.plan_id for p in config.plan_list] == [
        reported_id(head), reported_id(mid), 'plan-a', 'plan-b', reported_id(tail), reported_id(tail_by_len),
    ]
    assert len({p.plan_id for p in config.plan_list}) == 6  # 四条新项各自独立
    config.add_plan.assert_called_once()  # 只有省略 idx 的那次走追加队尾的领域方法
    assert config.save.call_count == 3  # 指定位置的插入直接改 plan_list,靠 save 落盘


@pytest.mark.parametrize(
    ('idx', 'exc_type', 'match'), [
        (-1, ConfigError, 'idx 应为非负下标'),  # 负数:工具层拒绝
        (3, ValueError, 'idx 越界:合法 0~2'),  # 超过列表长度:路由回调拒绝(长度 2,合法到 2)
    ],
    ids=['negative', 'beyond_length'],
)
def test_add_config_item_idx_out_of_range_rejected(idx, exc_type, match):
    """负数 / 超过列表长度 → 拒绝,列表不变、不落盘。

    上界越界来自路由回调抛的 ValueError,工具层不兜底、原样透传。
    """
    backend, config = _make_backend()
    config.plan_list = [_plan('plan-a'), _plan('plan-b')]
    tool = make_add_config_item(backend)

    with pytest.raises(exc_type, match=match):
        asyncio.run(tool('charge_plan', 'plan_list', _CHARGE_PLAN_ITEM_DICT, idx=idx))

    assert [p.plan_id for p in config.plan_list] == ['plan-a', 'plan-b']
    config.add_plan.assert_not_called()
    config.save.assert_not_called()


def test_add_standalone_app_idx():
    """standalone_app 的 idx:指定位置插入;超出列表长度不报错、落到尾部(与计划列表的越界报错不同)。"""
    backend, config = _make_standalone_app_backend()  # app_list = ['coffee']
    tool = make_add_config_item(backend)

    asyncio.run(tool('standalone_app', 'app_list', {'app_id': 'charge_plan'}, idx=0))
    assert config.app_list == ['charge_plan', 'coffee']

    asyncio.run(tool('standalone_app', 'app_list', {'app_id': 'coffee'}, idx=99))
    assert config.app_list == ['charge_plan', 'coffee', 'coffee']


# === 次数范围校验(写入前;add / update 共用同一条 validate) ===

@pytest.mark.parametrize(
    ('app_id', 'make_backend', 'item_dict'), [
        ('charge_plan', _make_backend, _CHARGE_PLAN_ITEM_DICT),
        ('notorious_hunt', _make_notorious_hunt_backend,
         {'category_name': '恶名狩猎', 'mission_type_name': '猎血清道夫'}),
    ],
    ids=['charge_plan', 'notorious_hunt'],
)
def test_add_config_item_rejects_out_of_range_times(app_id, make_backend, item_dict):
    """计划次数为负 / 已完成次数为负或超过计划次数 / 次数不是整数 → raise ConfigError(文案点名出错字段),拒绝即不写;
    边界值放行:计划 0 次(= 该项不排产)、已完成次数等于计划次数。"""
    backend, config = make_backend()
    config.add_plan.side_effect = config.plan_list.append
    tool = make_add_config_item(backend)

    for bad, match in (
        ({**item_dict, 'plan_times': -1}, 'plan_times 不能为负'),
        ({**item_dict, 'plan_times': 2, 'run_times': -1}, 'run_times 须在 0~plan_times 内'),
        ({**item_dict, 'plan_times': 2, 'run_times': 3}, 'run_times 须在 0~plan_times 内'),
        ({**item_dict, 'plan_times': '2'}, "plan_times 须为整数,实际 '2'"),
    ):
        with pytest.raises(ConfigError, match=match):
            asyncio.run(tool(app_id, 'plan_list', bad))
    assert not config.add_plan.called

    for legal in (
        {**item_dict, 'plan_times': 0, 'run_times': 0},
        {**item_dict, 'plan_times': 2, 'run_times': 2},
    ):
        asyncio.run(tool(app_id, 'plan_list', legal))
    assert [(p.plan_times, p.run_times) for p in config.plan_list] == [(0, 0), (2, 2)]


# === get/set 测试(per config) ===

def test_get_config_charge_plan():
    """get 读字段 → ConfigReadOut(value=该字段值,data=None)。"""
    backend, config = _make_backend()
    config.data = {'loop': True}
    tool = make_get_config(backend)
    result = asyncio.run(tool('charge_plan', 'loop'))
    assert result == ConfigReadOut(value=True, data=None)


def test_set_config_charge_plan():
    """set 写字段 → 确认文案 + update + save。"""
    backend, config = _make_backend()
    config.data = {}
    config._RO_FIELDS = {'run_times', 'plan_id'}
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)
    result = asyncio.run(tool('charge_plan', 'loop', False))
    assert result == '已设置 charge_plan.loop=False'
    config.update.assert_called_with('loop', False)
    config.save.assert_called_once()


def test_set_config_charge_plan_ro_rejected():
    """set 只读字段(run_times)→ raise ConfigError。"""
    backend, config = _make_backend()
    config._RO_FIELDS = {'run_times', 'plan_id'}
    config.update = MagicMock()
    tool = make_set_config(backend)
    with pytest.raises(ConfigError, match='只读'):
        asyncio.run(tool('charge_plan', 'run_times', 5))
    config.update.assert_not_called()  # 拒绝即不写


def test_get_config_notorious_hunt():
    """notorious_hunt get 读字段。"""
    backend, config = _make_notorious_hunt_backend()
    config.data = {'loop': True}
    tool = make_get_config(backend)
    result = asyncio.run(tool('notorious_hunt', 'loop'))
    assert result == ConfigReadOut(value=True)


def test_set_config_notorious_hunt():
    """notorious_hunt set 写字段。"""
    backend, config = _make_notorious_hunt_backend()
    config.data = {}
    config._RO_FIELDS = {'run_times', 'plan_id'}
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)
    result = asyncio.run(tool('notorious_hunt', 'loop', False))
    assert result == '已设置 notorious_hunt.loop=False'


def test_set_config_notorious_hunt_ro_rejected():
    """notorious_hunt set 只读字段(plan_id) → raise ConfigError。"""
    backend, config = _make_notorious_hunt_backend()
    config._RO_FIELDS = {'run_times', 'plan_id'}
    config.update = MagicMock()
    tool = make_set_config(backend)
    with pytest.raises(ConfigError, match='只读'):
        asyncio.run(tool('notorious_hunt', 'plan_id', 'xxx'))


def test_get_config_standalone_app():
    """standalone_app get 读字段。"""
    backend, config = _make_standalone_app_backend()
    config.data = {'active_app_id': 'coffee'}
    tool = make_get_config(backend)
    result = asyncio.run(tool('standalone_app', 'active_app_id'))
    assert result == ConfigReadOut(value='coffee')


def test_set_config_standalone_app() -> None:
    """standalone_app set active_app_id:值必须在 app_list 里才写入,不在则 ConfigError。"""
    backend, config = _make_standalone_app_backend()
    config.app_list = ['coffee', 'charge_plan']  # 被设置的 app 要在 app_list 里(校验:active_app_id 不在 app_list 中 → 拒)
    config.data = {}
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)
    result = asyncio.run(tool('standalone_app', 'active_app_id', 'charge_plan'))
    assert result == '已设置 standalone_app.active_app_id=charge_plan'
    config.update.assert_called_with('active_app_id', 'charge_plan')

    with pytest.raises(ConfigError, match='不在 app_list 中'):
        asyncio.run(tool('standalone_app', 'active_app_id', 'ghost_app'))
    config.update.assert_called_once()  # 拒绝即不写


def test_set_active_standalone_app_rejects_internal_app() -> None:
    """internal 应用即使残留在 YAML app_list 中也不能被激活。"""
    backend, config = _make_standalone_app_backend(
        registered_apps={'coffee', 'internal_app'},
        internal_apps={'internal_app'},
    )
    config.data = {}
    config.app_list = ['coffee', 'internal_app']
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)

    # 终态错误通道:校验失败抛 ConfigError,不再返回 {'ok': False} 字典
    with pytest.raises(ConfigError, match='只能通过固定入口运行'):
        asyncio.run(tool(
            'standalone_app',
            'active_app_id',
            'internal_app',
        ))

    config.update.assert_not_called()
    config.save.assert_not_called()


def test_set_config_bool_field_coerces_string():
    """bool 型字段传字符串 'true'/'false'(忽略大小写与首尾空白)→ 写入前矫正成真布尔,确认文案回的是矫正后的值;
    其余字符串报错不写。

    写入值的断言用 ``is``:``False == 0`` 成立,光比相等挡不住「矫正成了 0/1」这种假矫正。
    """
    backend, config = _make_backend()
    config.data = {}
    config._RO_FIELDS = {'run_times', 'plan_id'}
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)

    assert asyncio.run(tool('charge_plan', 'loop', 'false')) == '已设置 charge_plan.loop=False'
    assert asyncio.run(tool('charge_plan', 'double_reward', ' True ')) == '已设置 charge_plan.double_reward=True'

    written = [c.args for c in config.update.call_args_list]
    assert written[0][0] == 'loop' and written[0][1] is False
    assert written[1][0] == 'double_reward' and written[1][1] is True

    with pytest.raises(ConfigError, match="'yes' 不是合法布尔"):
        asyncio.run(tool('charge_plan', 'loop', 'yes'))
    assert config.update.call_count == 2  # 拒绝即不写


def test_set_config_non_bool_field_keeps_string():
    """非 bool 型字段不做布尔矫正:str 型的 active_app_id 传 'false',原样按字符串写入。"""
    # 'false' 要在 registered_apps 里:终态口径对 active_app_id 还有「只能通过固定入口运行」
    # 可用性校验,不在注册表会先被拒,轮不到非布尔矫正的行为断言
    backend, config = _make_standalone_app_backend(registered_apps={'coffee', 'false'})
    config.app_list = ['coffee', 'false']  # 被设置的 app 要在 app_list 里才写得进去
    config.data = {}
    config.update = MagicMock()
    config.save = MagicMock()
    tool = make_set_config(backend)

    result = asyncio.run(tool('standalone_app', 'active_app_id', 'false'))

    assert result == '已设置 standalone_app.active_app_id=false'
    key, written = config.update.call_args.args
    assert (key, written) == ('active_app_id', 'false')
    assert type(written) is str  # 没被矫正成 bool


def test_get_config_group():
    """_group get 读字段。"""
    backend, config = _make_group_backend()
    config.data = {'app_list': [{'app_id': 'coffee', 'enabled': True}]}
    tool = make_get_config(backend)
    result = asyncio.run(tool('_group', 'app_list'))
    assert result == ConfigReadOut(value=[{'app_id': 'coffee', 'enabled': True}])


def test_set_config_group_not_supported():
    """_group 不支持 set(supported_ops 无 set)→ raise ConfigError。"""
    backend, config = _make_group_backend()
    tool = make_set_config(backend)
    with pytest.raises(ConfigError, match='不支持 set'):
        asyncio.run(tool('_group', 'loop', True))


def _make_backend_empty_mission_type(category: str = '空mission_type类别'):
    """mock backend:某 category 的 mission_type_list 为空(对应未来合成电池等无 mission_type 的类别)。

    用于测 validate_item 对空 mission_type 类别的放宽校验(commit 3d240da2)。
    合成电池本身在 #2300,main 上还没有,这里用 mock 类别测同一段校验逻辑。
    """
    compendium = MagicMock()
    compendium.get_charge_plan_category_list = lambda: [ConfigItem('x', category)]
    compendium.get_charge_plan_mission_type_list = lambda c: []  # 空 mission_type
    compendium.get_charge_plan_mission_list = lambda c, m: []

    config = MagicMock()
    config.plan_list = []
    config.add_plan = MagicMock()

    run_context = MagicMock()
    run_context.get_config = MagicMock(return_value=config)

    ctx = MagicMock()
    ctx.compendium_service = compendium
    ctx.run_context = run_context
    ctx.current_instance_idx = 2

    backend = MagicMock()
    backend.ctx = ctx
    return backend, config


def test_add_config_item_empty_mission_type_category_ok():
    """空 mission_type 类别 + mission_type_name 为空 → 新增成功。

    覆盖 commit 3d240da2 的 validate_item 放宽:category 无 mission_type 时
    mission_type_name 必须为空(修复前 '' not in [] 直接拒)。
    """
    backend, config = _make_backend_empty_mission_type()
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('charge_plan', 'plan_list', {
        'category_name': '空mission_type类别',
        'mission_type_name': '',
        'mission_name': None,  # 无 mission_type 的类别无 mission,必须显式 None(默认值非 None)
        'plan_times': 1,
    }))
    assert result.startswith('已新增 charge_plan/plan_list 项,标识 id=')
    assert config.add_plan.called


def test_add_config_item_empty_mission_type_category_rejects_non_empty():
    """空 mission_type 类别 + mission_type_name 非空 → raise ConfigError(修复后新增的校验分支)。"""
    backend, config = _make_backend_empty_mission_type()
    tool = make_add_config_item(backend)
    with pytest.raises(ConfigError, match='mission_type'):
        asyncio.run(tool('charge_plan', 'plan_list', {
            'category_name': '空mission_type类别',
            'mission_type_name': '不该有',
            'mission_name': None,  # 显式 None 隔离条件(默认值非 None,见成功用例)
            'plan_times': 1,
        }))
    assert not config.add_plan.called


def test_add_config_item_rejects_non_bool_burnout_flag():
    """字符串 "false" 传进来时会被当成真值，必须在写配置前拒掉。"""
    backend, config = _make_backend_empty_mission_type()
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('charge_plan', 'plan_list', {
        'category_name': '空mission_type类别',
        'mission_type_name': '',
        'mission_name': None,
        'plan_times': 1,
        'expert_challenge_burnout_on': 'false',
    }))
    assert result['ok'] is False
    assert 'expert_challenge_burnout_on' in result['error']
    assert not config.add_plan.called


def test_add_config_item_accepts_bool_burnout_flag():
    backend, config = _make_backend_empty_mission_type()
    tool = make_add_config_item(backend)
    result = asyncio.run(tool('charge_plan', 'plan_list', {
        'category_name': '空mission_type类别',
        'mission_type_name': '',
        'mission_name': None,
        'plan_times': 1,
        'expert_challenge_burnout_on': True,
    }))
    assert result['ok'] is True


def test_delete_config_item_no_alias_on_item_id():
    """delete_config_item 的 item_id 参数不带 alias(commit 3d240da2)。

    修复前 alias='id'(FastMCP 不桥接 alias)→ delete 经 MCP 完全不可用。
    这是注册层的 bug(单测直接调函数碰不到),这里查参数注解的 Field.alias 兜底回归。
    """
    import inspect
    from typing import get_args

    backend, _ = _make_backend()
    tool = make_delete_config_item(backend)
    annotation = inspect.signature(tool).parameters['item_id'].annotation
    field_info = get_args(annotation)[1]  # Annotated[str, FieldInfo] 的 FieldInfo
    assert getattr(field_info, 'alias', None) is None, 'item_id 不应带 alias(会导致 MCP delete 不可用)'
