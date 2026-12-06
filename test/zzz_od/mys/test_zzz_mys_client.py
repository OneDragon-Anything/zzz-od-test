"""ZzzMysClient 单测（ZzzMysClient 设计契约判据；正本 =
docs/develop/zzz/backend/mys.md「zzz_od/mys（绝区零特有封装）」节）。

全部走 mock 管线（剧本式假 http_send），零真实网络；落盘走 pytest tmp_path。
锁的判据：

- 过期短路：``store.is_expired()`` 直接 ``MysSessionExpired``，不发任何请求
  （轻口径与明细同管线同判据）；
- 角色自动发现：绝对 URL 形态（binding 域 ROLE_LIST_URL + game_biz=nap_cn）、
  is_chosen 优先否则首个、role_id 字符串化（实测响应 game_uid 为字符串，此处
  fixture 故意用 int 以锁死 ``str()`` 强制转换）、role.json 缓存写入；
- role.json 缓存命中：不发角色发现请求，server 取缓存值；
- 名册轻口径映射：avatar/basic 快照 fixture（test/fixtures/mys/，实测结构
  固化）映射 ``ZzzCharacter`` 冻结字段集——字段集增删即本文件失败，icon 等
  URL 大字段不透传，特化属性空串形态透传；
- 明细管线（get_characters_detail）：剧本按 URL 分流（avatar/basic → id 序；
  avatar/info → 逐 id 剧本）；**单 id 硬约束**（每个 avatar/info 请求恰一个
  id_list[] 值——多 id 实测 -400005，2026-11-26 变体矩阵实证）；
  need_wiki=true 存在性锁；``ZzzCharacterDetail`` 及九个子结构冻结字段集逐字
  对账；音擎 null → None（加工形态，实测快照无此形态）；潜能/影画双轨字段
  形态（老卡影画 6 分层文案在列、新角双层全 0）；套装效果分档（4 件套双档、
  2 件套单档、散件 own=1 不产出、空 equip 空列表）；
- 单角色失败整体上抛：任一 avatar/info 失败即 ``MysApiError``，不静默缺角。
"""

import json
import threading
from dataclasses import fields
from pathlib import Path

import pytest

from one_dragon.mys.mys_client import MysClient
from one_dragon.mys.mys_const import ROLE_LIST_URL
from one_dragon.mys.mys_device import DeviceIdentity
from one_dragon.mys.mys_http import HttpSendResult
from one_dragon.mys.mys_session import (
    ROLE_FILE_NAME,
    SESSION_FILE_NAME,
    MysApiError,
    MysSessionExpired,
    SessionStore,
)
from zzz_od.mys.zzz_mys_client import (
    GAME_RECORD_ZZZ_BASE_URL,
    NAP_GAME_BIZ,
    ZzzCharacter,
    ZzzCharacterDetail,
    ZzzDisc,
    ZzzDiscSubProperty,
    ZzzMysClient,
    ZzzPanelProperty,
    ZzzPotential,
    ZzzPropertyEntry,
    ZzzSetEffect,
    ZzzSetEffectEntry,
    ZzzSkill,
    ZzzWeapon,
    character_to_dict,
)

#: avatar/basic 实测结构快照（fixture 固化进测试仓，抽 5 形态代表）
BASIC_SNAPSHOT_PATH: Path = (
    Path(__file__).resolve().parents[2] / 'fixtures' / 'mys' / 'nap_avatar_basic_snapshot.json'
)

#: avatar/info 实测样本（2026-11-26 实测响应加工：抽 3 形态代表 + 词典示意，
#: 见 fixture _source 注记）
DETAIL_SAMPLE_PATH: Path = (
    Path(__file__).resolve().parents[2] / 'fixtures' / 'mys' / 'nap_avatar_info_sample.json'
)

_BASIC_DATA: dict = json.loads(BASIC_SNAPSHOT_PATH.read_bytes().decode('utf-8'))
_DETAIL_DATA: dict = json.loads(DETAIL_SAMPLE_PATH.read_bytes().decode('utf-8'))


class ScriptedHttpSend:
    """剧本式假发送（零网络）：按「URL 前缀 → 响应」注册表首匹配分流，
    未命中即断言失败；记录全部调用供断言。"""

    def __init__(self, *routes: tuple[str, HttpSendResult]) -> None:
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self._routes: dict[str, HttpSendResult] = dict(routes)

    def add_route(self, *routes: tuple[str, HttpSendResult]) -> None:
        for route_prefix, result in routes:
            self._routes[route_prefix] = result

    def __call__(
        self, url: str, method: str, headers: dict[str, str], body: bytes | None
    ) -> HttpSendResult:
        self.calls.append((url, method, dict(headers), body))
        for route_prefix, result in self._routes.items():
            if url.startswith(route_prefix):
                return result
        raise AssertionError(f'剧本外请求（测试剧本缺路由）: {method} {url}')

    def calls_for(self, prefix: str) -> list[tuple[str, str, dict[str, str], bytes | None]]:
        return [call for call in self.calls if call[0].startswith(prefix)]


def _json_result(payload: dict, set_cookie_lines: list[str] | None = None) -> HttpSendResult:
    headers: list[tuple[str, str]] = [('Content-Type', 'application/json')]
    headers.extend(('Set-Cookie', line) for line in (set_cookie_lines or []))
    return HttpSendResult(status=200, headers=headers, body=json.dumps(payload).encode('utf-8'))


def _ok(data: dict) -> HttpSendResult:
    return _json_result({'retcode': 0, 'message': 'OK', 'data': data})


def _code_result(code: int) -> HttpSendResult:
    return _json_result({'retcode': code, 'message': 'fixture business failure'})


@pytest.fixture
def send() -> ScriptedHttpSend:
    """预载 getFp 成功剧本（DeviceIdentity 首次取设备头会打 getFp）。"""
    fp_body = json.dumps({'retcode': 0, 'message': 'OK', 'data': {'code': 200, 'device_fp': 'fp-fixture'}})
    from one_dragon.mys.mys_const import GET_FP_URL
    return ScriptedHttpSend((GET_FP_URL, HttpSendResult(200, [], fp_body.encode('utf-8'))))


@pytest.fixture
def session_dir(tmp_path: Path) -> Path:
    """实例 mys 会话目录形态（config/<实例>/mys 的 tmp 等价物）。"""
    return tmp_path / 'mys'


def _make_client(session_dir: Path, send: ScriptedHttpSend) -> ZzzMysClient:
    store = SessionStore(session_dir, threading.Lock())
    inner = MysClient(store, DeviceIdentity(store, send), send)
    return ZzzMysClient(inner, store)


@pytest.fixture
def client(session_dir: Path, send: ScriptedHttpSend) -> ZzzMysClient:
    """预置 role.json 缓存的客户端（跳过角色发现；发现行为由专属测试覆盖）。"""
    store = SessionStore(session_dir, threading.Lock())
    store.save_role({'role_id': '14979742', 'server': 'prod_gf_cn'})
    inner = MysClient(store, DeviceIdentity(store, send), send)
    return ZzzMysClient(inner, store)


def _basic_route() -> tuple[str, HttpSendResult]:
    """轻口径剧本：全量 5 形态。"""
    return (
        GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic',
        _ok(_BASIC_DATA),
    )


def _basic_route_for_detail() -> tuple[str, HttpSendResult]:
    """明细管线剧本：basic 裁到 detail 剧本覆盖的 3 个 id（fixture 加工）。"""
    trimmed = dict(_BASIC_DATA)
    detail_ids = {avatar['id'] for avatar in _DETAIL_DATA['avatar_list']}
    trimmed['avatar_list'] = [
        avatar for avatar in _BASIC_DATA['avatar_list'] if avatar['id'] in detail_ids
    ]
    return (
        GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic',
        _ok(trimmed),
    )


def _detail_routes() -> list[tuple[str, HttpSendResult]]:
    """avatar/info 剧本：按 URL 含的 avatar_id 逐条注册（单 id 硬约束形态）。"""
    routes: list[tuple[str, HttpSendResult]] = []
    for avatar in _DETAIL_DATA['avatar_list']:
        prefix = f"{GAME_RECORD_ZZZ_BASE_URL}avatar/info?id_list%5B%5D={avatar['id']}"
        routes.append((prefix, _ok(_detail_data_with_id(avatar['id']))))
    return routes


def _detail_data_with_id(avatar_id: int) -> dict:
    """单 id 响应形态：avatar_list 恰一条该 id 明细 + 词典（词典原样透传）。"""
    data = dict(_DETAIL_DATA)
    data['avatar_list'] = [
        avatar for avatar in _DETAIL_DATA['avatar_list'] if avatar['id'] == avatar_id
    ]
    return data


# ---- 冻结字段集 ----

_CHARACTER_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzCharacter))
_CHARACTER_DETAIL_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzCharacterDetail))
_WEAPON_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzWeapon))
_PROPERTY_ENTRY_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzPropertyEntry))
_DISC_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzDisc))
_DISC_SUB_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzDiscSubProperty))
_SET_EFFECT_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzSetEffect))
_SET_EFFECT_ENTRY_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzSetEffectEntry))
_POTENTIAL_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzPotential))
_SKILL_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzSkill))
_PANEL_PROPERTY_FIELDS: frozenset[str] = frozenset(f.name for f in fields(ZzzPanelProperty))


# ---- 过期短路 ----


def test_expired_short_circuit_light(client: ZzzMysClient, session_dir: Path, send: ScriptedHttpSend) -> None:
    """轻口径：本地过期标记命中直接 MysSessionExpired，不发任何请求。"""
    store = SessionStore(session_dir, threading.Lock())
    store.save_cookies({'k': 'v'})  # 先落会话（mark_expired 对空文件是幂等无操作）
    store.mark_expired()
    with pytest.raises(MysSessionExpired):
        client.get_characters()
    assert send.calls == []


def test_expired_short_circuit_detail(client: ZzzMysClient, session_dir: Path, send: ScriptedHttpSend) -> None:
    """明细：同管线同判据。"""
    store = SessionStore(session_dir, threading.Lock())
    store.save_cookies({'k': 'v'})  # 先落会话（mark_expired 对空文件是幂等无操作）
    store.mark_expired()
    with pytest.raises(MysSessionExpired):
        client.get_characters_detail()
    assert send.calls == []


# ---- 角色自动发现 ----


def test_role_discovery_and_cache(
    session_dir: Path, send: ScriptedHttpSend
) -> None:
    """无缓存：binding 域发现（nap_cn、is_chosen 优先、role_id 字符串化）
    + role.json 落盘；再次调用走缓存不重发现。"""
    roles = [
        # game_uid 故意用 int——锁死 str() 强制转换（实测响应为字符串）
        {'game_biz': NAP_GAME_BIZ, 'game_uid': 14979742, 'region': 'prod_gf_cn',
         'nickname': 'fixture', 'level': 60, 'is_chosen': False},
        {'game_biz': NAP_GAME_BIZ, 'game_uid': 100000002, 'region': 'prod_gf_cn',
         'nickname': 'fixture2', 'level': 10, 'is_chosen': True},
        {'game_biz': 'hkrpg_cn', 'game_uid': 99999, 'region': 'prod_gf_cn',
         'nickname': 'sr-role', 'level': 70, 'is_chosen': True},
    ]
    send.add_route(
        (ROLE_LIST_URL, _ok({'list': roles})),
        _basic_route(),
    )
    characters = _make_client(session_dir, send).get_characters()

    role_calls = send.calls_for(ROLE_LIST_URL)
    assert len(role_calls) == 1
    assert f'game_biz={NAP_GAME_BIZ}' in role_calls[0][0]
    assert [c.name for c in characters] == [
        '蕾米埃尔', '雅', '仪玄', '叶瞬光', '苍角', '零号·安比',
    ]
    saved_role = json.loads((session_dir / ROLE_FILE_NAME).read_bytes().decode('utf-8'))
    assert saved_role == {'role_id': '100000002', 'server': 'prod_gf_cn'}  # is_chosen 优先

    # 缓存命中：清调用记录后不再发角色发现
    send.calls.clear()
    _make_client(session_dir, send).get_characters()
    assert send.calls_for(ROLE_LIST_URL) == []


# ---- 名册轻口径映射 ----


def test_light_mapping_frozen_fields(client: ZzzMysClient, send: ScriptedHttpSend) -> None:
    """ZzzCharacter 冻结字段集（增删即失败）+ 实测快照逐条映射。"""
    send.add_route(_basic_route())
    characters = client.get_characters()

    assert len(characters) == 6
    first = characters[0]  # 蕾米埃尔：流明/异常/新角
    assert set(character_to_dict(first).keys()) == set(_CHARACTER_FIELDS)
    assert first.id == 1581
    assert first.name == '蕾米埃尔'
    assert first.level == 60
    assert first.rarity == 'S'
    assert first.rank == 0
    assert first.element_type == 300
    assert first.element_cn == '流明'
    assert first.sub_element_type == 0
    assert first.sub_element_cn == ''
    assert first.profession_cn == '异常'
    assert first.camp_cn == '达识结社'

    by_name = {c.name: c for c in characters}
    assert by_name['雅'].element_cn == '冰'
    assert by_name['雅'].sub_element_cn == '烈霜'
    assert by_name['仪玄'].sub_element_cn == '玄墨'
    assert by_name['叶瞬光'].sub_element_cn == '凛刃'
    assert by_name['苍角'].rarity == 'A'
    assert by_name['苍角'].rank == 6
    assert by_name['苍角'].profession_cn == '支援'

    # icon/role_square_url 等 URL 大字段不透传
    dumped = json.dumps(character_to_dict(first))
    assert 'icon' not in dumped
    assert 'http' not in dumped


# ---- 明细管线 ----


def test_detail_pipeline_single_id_and_frozen_fields(
    client: ZzzMysClient, send: ScriptedHttpSend
) -> None:
    """明细管线：basic 取 id 序 → 逐 id 单请求（恰一个 id_list[] 值、
    need_wiki=true）→ 冻结字段集映射。"""
    send.add_route(_basic_route_for_detail(), *_detail_routes())
    details = client.get_characters_detail()

    assert len(details) == 3
    info_calls = send.calls_for(GAME_RECORD_ZZZ_BASE_URL + 'avatar/info')
    assert len(info_calls) == 3
    for call in info_calls:
        assert 'need_wiki=true' in call[0]
        # 单 id 硬约束：id_list[] 恰一个值（多 id 实测 -400005）
        assert call[0].count('id_list%5B%5D=') == 1
    # id 序随 basic（fixture 顺序：蕾米埃尔 → 苍角 → 零号·安比）
    assert [d.id for d in details] == [1581, 1131, 1381]

    first = details[0]  # 蕾米埃尔：新角形态
    assert set(character_to_dict(first).keys()) == set(_CHARACTER_DETAIL_FIELDS)
    assert first.mindscape_level == 0
    assert first.mindscape_titles == []
    assert first.discs == []
    assert first.set_effects == []
    assert first.weapon is not None
    assert first.weapon.name == '空羽复归之诗'
    assert first.weapon.talent_title == '失乐园'
    assert len(first.potentials) == 6
    assert all(p.is_unlocked is False for p in first.potentials)
    assert len(first.skills) == 6
    assert len(first.properties) == 11
    # 明细载荷不带任何凭据字段
    assert 'cookie' not in json.dumps(character_to_dict(first)).lower()


def test_detail_substructures_frozen_fields(
    client: ZzzMysClient, send: ScriptedHttpSend
) -> None:
    """明细子结构冻结字段集逐字对账（苍角：满潜能 + 双套装驱动盘 + 音擎）。"""
    send.add_route(_basic_route_for_detail(), *_detail_routes())
    details = client.get_characters_detail()
    by_id = {d.id: d for d in details}

    tsukoshi = by_id[1131]  # 苍角
    assert tsukoshi.rank == 6
    assert tsukoshi.mindscape_level == 0  # A 级满潜能、影画 0（潜能/影画双轨实证形态）
    assert sum(1 for p in tsukoshi.potentials if p.is_unlocked) == 6
    for potential in tsukoshi.potentials:
        assert set(character_to_dict(potential).keys()) == set(_POTENTIAL_FIELDS)
        assert potential.pos in (1, 2, 3, 4, 5, 6)

    assert set(character_to_dict(tsukoshi.weapon).keys()) == set(_WEAPON_FIELDS)
    assert set(character_to_dict(tsukoshi.weapon.main).keys()) == set(_PROPERTY_ENTRY_FIELDS)
    assert tsukoshi.weapon.main.name_cn == '基础攻击力'
    assert tsukoshi.weapon.sub is not None
    assert tsukoshi.weapon.sub.name_cn == '能量自动回复'

    assert len(tsukoshi.discs) == 6
    for disc in tsukoshi.discs:
        assert set(character_to_dict(disc).keys()) == set(_DISC_FIELDS)
        assert set(character_to_dict(disc.main).keys()) == set(_PROPERTY_ENTRY_FIELDS)
        assert 1 <= disc.pos <= 6
        assert disc.set_name
        assert disc.suit_own in (1, 2, 4)
        assert len(disc.subs) <= 4
        for sub in disc.subs:
            assert set(character_to_dict(sub).keys()) == set(_DISC_SUB_FIELDS)
            assert sub.times >= 0

    # 套装效果：法厄同之歌 2 件单档 + 自由蓝调 4 件双档
    effects = {effect.set_name: effect for effect in tsukoshi.set_effects}
    assert set(effects.keys()) == {'法厄同之歌', '自由蓝调'}
    assert effects['法厄同之歌'].piece_count == 2
    assert [act.count for act in effects['法厄同之歌'].activated] == [2]
    assert effects['自由蓝调'].piece_count == 4
    assert [act.count for act in effects['自由蓝调'].activated] == [2, 4]
    for effect in effects.values():
        assert set(character_to_dict(effect).keys()) == set(_SET_EFFECT_FIELDS)
        for act in effect.activated:
            assert set(character_to_dict(act).keys()) == set(_SET_EFFECT_ENTRY_FIELDS)

    # 技能与面板
    for skill in tsukoshi.skills:
        assert set(character_to_dict(skill).keys()) == set(_SKILL_FIELDS)
        assert skill.type_cn
        assert skill.titles
    for prop in tsukoshi.properties:
        assert set(character_to_dict(prop).keys()) == set(_PANEL_PROPERTY_FIELDS)
    panel = {prop.name_cn: prop for prop in tsukoshi.properties}
    assert panel['生命值'].final  # 面板最终值非空


def test_detail_mindscape_legacy_card(client: ZzzMysClient, send: ScriptedHttpSend) -> None:
    """老卡形态：零号·安比潜能 0 + 影画 6（分层文案在列）。"""
    send.add_route(_basic_route_for_detail(), *_detail_routes())
    details = client.get_characters_detail()
    anbi = next(d for d in details if d.id == 1381)
    assert anbi.rank == 0
    assert anbi.mindscape_level == 6
    assert len(anbi.mindscape_titles) == 6
    assert all(not potential.is_unlocked for potential in anbi.potentials)


def test_detail_weapon_none_shape(
    client: ZzzMysClient, session_dir: Path, send: ScriptedHttpSend
) -> None:
    """音擎 null → None（加工形态：实测快照无此形态，按协议 null 语义锁定）。"""
    modified = json.loads(json.dumps(_BASIC_DATA))
    modified['avatar_list'] = [modified['avatar_list'][0]]  # 仅蕾米埃尔
    detail_modified = {
        'avatar_list': [dict(_DETAIL_DATA['avatar_list'][0], weapon=None)],
    }
    send.add_route(
        (GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic', _ok(modified)),
        (f"{GAME_RECORD_ZZZ_BASE_URL}avatar/info?id_list%5B%5D=1581", _ok(detail_modified)),
    )
    details = client.get_characters_detail()
    assert len(details) == 1
    assert details[0].weapon is None
    assert details[0].set_effects == []


def test_detail_single_failure_raises_whole(
    client: ZzzMysClient, send: ScriptedHttpSend
) -> None:
    """任一角色明细失败 → 整体 MysApiError（不静默缺角）。"""
    send.add_route(_basic_route_for_detail())
    # 蕾米埃尔成功、苍角业务失败
    send.add_route(
        (f"{GAME_RECORD_ZZZ_BASE_URL}avatar/info?id_list%5B%5D=1581",
         _ok(_detail_data_with_id(1581))),
        (f"{GAME_RECORD_ZZZ_BASE_URL}avatar/info?id_list%5B%5D=1131", _code_result(-1)),
    )
    with pytest.raises(MysApiError):
        client.get_characters_detail()


def test_no_roles_bound_raises(session_dir: Path, send: ScriptedHttpSend) -> None:
    """无绝区零国服绑定角色 → MysApiError（定位参数无从取得）。"""
    send.add_route((ROLE_LIST_URL, _ok({'list': [
        {'game_biz': 'hkrpg_cn', 'game_uid': 99999, 'region': 'prod_gf_cn',
         'is_chosen': True},
    ]})))
    with pytest.raises(MysApiError, match='绝区零'):
        _make_client(session_dir, send).get_characters()


def test_session_expired_from_server_marks_and_raises(
    session_dir: Path, send: ScriptedHttpSend
) -> None:
    """服务端会话失效码透传 MysSessionExpired；过期只打标记不清文件。"""
    send.add_route(
        (ROLE_LIST_URL, _ok({'list': [
            {'game_biz': NAP_GAME_BIZ, 'game_uid': 14979742, 'region': 'prod_gf_cn',
             'is_chosen': True},
        ]})),
        (GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic', _code_result(10001)),
    )
    # 过期只上抛，不打标记（打标记是控制器层职责，见 controller 测试）
    with pytest.raises(MysSessionExpired):
        _make_client(session_dir, send).get_characters()
    assert not (session_dir / SESSION_FILE_NAME).exists()
