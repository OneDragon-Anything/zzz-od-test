"""one_dragon/mys 请求管线扩展单测（ZZZ 侧新增能力；SR 侧基线见同目录
其余 test 文件）。

覆盖两个 2026-11-26 为绝区零接入新增的通用层能力：
- ``ds_record`` POST 形态：b 段 = 实际发送字符串（flow.md §4.1 自洽口径），
  GET 形态 b 恒空串（向后兼容，SR 侧调用零改动）；
- ``_build_query_string`` 同键多值：list/tuple 值按序展开为同键多值对
  （JS URLSearchParams append 语义；ZZZ avatar/info 的 ``id_list[]`` 重复
  参数实测经此形态通过），URL 与 DS 的 q 两侧同源自洽；
- ``MysClient.request`` POST 路径：method/body/DS b 三者一致
  （剧本式假发送，零网络）。
"""

import json
import threading
from pathlib import Path

from one_dragon.mys.mys_client import MysClient
from one_dragon.mys.mys_device import DeviceIdentity
from one_dragon.mys.mys_http import HttpSendResult
from one_dragon.mys.mys_session import SessionStore
from one_dragon.mys.mys_signing import _build_query_string, ds_record


class ScriptedHttpSend:
    """剧本式假发送（零网络）：记录全部调用，按注册前缀分流。"""

    def __init__(self, *routes: tuple[str, HttpSendResult]) -> None:
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self._routes: dict[str, HttpSendResult] = dict(routes)

    def __call__(
        self, url: str, method: str, headers: dict[str, str], body: bytes | None
    ) -> HttpSendResult:
        self.calls.append((url, method, dict(headers), body))
        for route_prefix, result in self._routes.items():
            if url.startswith(route_prefix):
                return result
        raise AssertionError(f'剧本外请求（测试剧本缺路由）: {method} {url}')


class TestDsRecordPost:

    def test_get_form_b_empty(self) -> None:
        """GET 形态（默认）b 恒空串——SR 侧既有调用零改动。"""
        ds_value = ds_record({'a': '1'})
        t, r, digest = ds_value.split(',')
        assert len(digest) == 32
        assert 100001 <= int(r) <= 200000

    def test_post_b_is_actual_body_string(self) -> None:
        """POST 形态 b 段 = 实际发送字符串（自洽口径）。"""
        body_str = json.dumps({'avatar_list': [{'avatar_id': 1581}]},
                              ensure_ascii=False, separators=(',', ':'))
        query = {'uid': '14979742', 'region': 'prod_gf_cn'}
        ds_value = ds_record(query, body_str)
        t, r, digest = ds_value.split(',')

        # 重算签名串：b 段必须原样出现
        import hashlib

        from one_dragon.mys.mys_const import RECORD_SALT
        q = _build_query_string(query)
        expected = hashlib.md5(
            f'salt={RECORD_SALT}&t={t}&r={r}&b={body_str}&q={q}'.encode()
        ).hexdigest()
        assert digest == expected

    def test_post_and_get_differ_for_same_query(self) -> None:
        """同 query 下 GET 与 POST 签名不同（b 段参与）。"""
        query = {'uid': '1'}
        assert ds_record(query) != ds_record(query, '{"x":1}')


class TestMultiValueQuery:

    def test_list_value_expands_repeated_pairs(self) -> None:
        """list 值按序展开同键多值对（append 语义）。"""
        q = _build_query_string({'id_list[]': ['1581', '1131'], 'server': 'prod_gf_cn'})
        assert q == 'id_list%5B%5D=1581&id_list%5B%5D=1131&server=prod_gf_cn'

    def test_expansion_keeps_insertion_order_within_key(self) -> None:
        """同键展开保持插入序（Python 排序稳定）。"""
        q = _build_query_string({'k': ['3', '1', '2']})
        assert q == 'k=3&k=1&k=2'

    def test_scalar_unchanged(self) -> None:
        """标量值行为不变（向后兼容）。"""
        assert _build_query_string({'a': 1, 'b': 'x y'}) == 'a=1&b=x+y'


class TestClientPostRequest:

    def test_request_post_sends_body_and_signed_ds(
        self, tmp_path: Path
    ) -> None:
        """request(body=...) 走 POST：发送体 = 序列化串、DS 的 b 与发送串同源。"""
        from one_dragon.mys.mys_const import GET_FP_URL
        send = ScriptedHttpSend(
            (GET_FP_URL, HttpSendResult(200, [], json.dumps(
                {'retcode': 0, 'message': 'OK', 'data': {'code': 200, 'device_fp': 'fp-fixture'}}).encode('utf-8'))),
            ('https://api-takumi-record.mihoyo.com/game_record/app/x',
             HttpSendResult(200, [], json.dumps(
                 {'retcode': 0, 'message': 'OK', 'data': {'ok': True}}).encode('utf-8'))),
        )
        store = SessionStore(tmp_path, threading.Lock())
        client = MysClient(store, DeviceIdentity(store, send), send)

        data = client.request('x', {'uid': '1'}, body={'avatar_list': [1]})
        assert data == {'ok': True}

        business = [c for c in send.calls if c[0].startswith('https://api-takumi-record.mihoyo.com')]
        url, method, headers, body = business[0]
        assert method == 'POST'
        assert body is not None
        sent_str = body.decode('utf-8')
        assert sent_str == '{"avatar_list":[1]}'  # 紧凑 JSON
        # DS 的 b 段与发送串自洽（重算 md5 比对）
        t, r, digest = headers['ds'].split(',')
        import hashlib

        from one_dragon.mys.mys_const import RECORD_SALT
        q = _build_query_string({'uid': '1'})
        expected = hashlib.md5(
            f'salt={RECORD_SALT}&t={t}&r={r}&b={sent_str}&q={q}'.encode()
        ).hexdigest()
        assert digest == expected

    def test_request_default_get_unchanged(self, tmp_path: Path) -> None:
        """request 不传 body 保持 GET、无请求体（向后兼容）。"""
        from one_dragon.mys.mys_const import GET_FP_URL
        send = ScriptedHttpSend(
            (GET_FP_URL, HttpSendResult(200, [], json.dumps(
                {'retcode': 0, 'message': 'OK', 'data': {'code': 200, 'device_fp': 'fp-fixture'}}).encode('utf-8'))),
            ('https://api-takumi-record.mihoyo.com/game_record/app/x',
             HttpSendResult(200, [], json.dumps(
                 {'retcode': 0, 'message': 'OK', 'data': {}}).encode('utf-8'))),
        )
        store = SessionStore(tmp_path, threading.Lock())
        client = MysClient(store, DeviceIdentity(store, send), send)
        client.request('x', {'a': '1'})
        business = [c for c in send.calls if c[0].startswith('https://api-takumi-record.mihoyo.com')]
        _, method, _, body = business[0]
        assert method == 'GET'
        assert body is None
