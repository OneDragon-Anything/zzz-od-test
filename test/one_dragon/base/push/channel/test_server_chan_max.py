from __future__ import annotations

import os
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
import requests
from test_push_channel_utils import create_test_image

from one_dragon.base.push.channel import server_chan_max
from one_dragon.base.push.channel.server_chan_max import ServerChanMax

if TYPE_CHECKING:
    from test.conftest import TestContext

_KEY = 'scx-12345-AbCdEfGhIjKlMnOpQrStUvWx'
_INVALID_KEY_MESSAGE = 'PUSH_KEY 格式无效，应为 scx-<uid>-24位base62'


def _mock_response(status_code: int = 200, payload: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    if payload is None:
        response.json.side_effect = ValueError('invalid json')
    else:
        response.json.return_value = payload
    return response


class TestServerChanMax:

    @pytest.mark.requires_secrets('PUSH_SERVER_CHAN_MAX_PUSH_KEY')
    def test_push(self, test_context: TestContext):
        channel_id = 'SERVERCHAN_MAX'

        push_config = test_context.push_service.push_config
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='PUSH_KEY',
            new_value=os.getenv('PUSH_SERVER_CHAN_MAX_PUSH_KEY')
        )

        # 创建测试图片
        test_image = create_test_image(channel_id)

        # 发送推送测试
        result, message = test_context.push_service.push(
            channel_id=channel_id,
            content='这是一条测试推送消息\n\n包含测试标题和内容，验证推送功能是否正常工作。',
            image=test_image,
            title='测试推送通知',
        )

        assert result, f"推送测试失败: {message}"

    @pytest.mark.parametrize(
        ('sendkey', 'expected_message'),
        [
            ('', 'PUSH_KEY 不能为空'),
            ('   ', 'PUSH_KEY 不能为空'),
            ('SCX-12345-AbCdEfGhIjKlMnOpQrStUvWx', _INVALID_KEY_MESSAGE),
            ('scx-0-AbCdEfGhIjKlMnOpQrStUvWx', _INVALID_KEY_MESSAGE),
            ('scx-01-AbCdEfGhIjKlMnOpQrStUvWx', _INVALID_KEY_MESSAGE),
            ('scx-12345-AbCdEf', _INVALID_KEY_MESSAGE),
            ('scx-12345-AbCdEfGhIjKlMnOpQrStUvWx!', _INVALID_KEY_MESSAGE),
            ('scx-12345-AbCd\rEfGhIjKlMnOpQrStUvWx', _INVALID_KEY_MESSAGE),
        ]
    )
    def test_validate_config_rejects_invalid_key(self, sendkey: str, expected_message: str) -> None:
        ok, message = ServerChanMax().validate_config({'PUSH_KEY': sendkey})
        assert not ok
        assert message == expected_message
        if sendkey.strip():
            assert sendkey.strip() not in message

    def test_validate_config_accepts_valid_key(self) -> None:
        assert ServerChanMax().validate_config({'PUSH_KEY': f' {_KEY} '}) == (True, '配置验证通过')

    def test_push_builds_v1_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[str, dict]] = []

        def fake_post(url: str, **kwargs) -> MagicMock:
            calls.append((url, kwargs))
            return _mock_response(200, {'pushid': '1', 'message_id': '1'})

        monkeypatch.setattr(server_chan_max.requests, 'post', fake_post)

        channel = ServerChanMax()
        ok, message = channel.push(
            {
                'PUSH_KEY': f' {_KEY} ',
                'SHORT': ' 共 31.6 GB ',
                'TAGS': ' 生产|备份 ',
                'NOIP': 'true',
            },
            '标题',
            '内容',
            proxy_url='http://127.0.0.1:7890',
        )
        assert ok, message

        url, kwargs = calls[0]
        assert url == 'https://12345.max.ft07.com/v1/send'
        assert kwargs['json'] == {
            'title': '标题',
            'desp': '内容',
            'short': '共 31.6 GB',
            'tags': '生产|备份',
            'noip': True,
        }
        assert kwargs['headers'] == {
            'Authorization': f'Bearer {_KEY}',
            'Content-Type': 'application/json',
        }
        assert kwargs['proxies'] == {
            'http': 'http://127.0.0.1:7890',
            'https': 'http://127.0.0.1:7890',
        }
        assert kwargs['timeout'] == 15

        # 未填写可选字段时不发送对应字段，保留不读取环境代理的默认代理配置
        ok, message = channel.push({'PUSH_KEY': _KEY, 'NOIP': 'false'}, '标题', '内容')
        assert ok, message
        _, kwargs = calls[1]
        assert kwargs['json'] == {'title': '标题', 'desp': '内容'}
        assert kwargs['proxies'] == {'http': None, 'https': None, 'all': None}

    def test_push_requires_message_id_in_success_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            server_chan_max.requests,
            'post',
            lambda *args, **kwargs: _mock_response(200, {'unexpected': True}),
        )

        ok, message = ServerChanMax().push({'PUSH_KEY': _KEY}, '标题', '内容')

        assert not ok
        assert '未返回消息 ID' in message

    @pytest.mark.parametrize(
        ('status_code', 'payload', 'expected_substring'),
        [
            (401, {'code': 'invalid_key'}, 'SendKey 无效'),
            (403, {'error': 'host_mismatch'}, '不匹配'),
            (429, {'code': 'rate_limited'}, '发送过于频繁'),
            (429, None, '请求次数超过限制'),
        ]
    )
    def test_push_maps_api_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status_code: int,
        payload: dict | None,
        expected_substring: str,
    ) -> None:
        monkeypatch.setattr(
            server_chan_max.requests,
            'post',
            lambda *args, **kwargs: _mock_response(status_code, payload),
        )

        ok, message = ServerChanMax().push({'PUSH_KEY': _KEY}, '标题', '内容')

        assert not ok
        assert expected_substring in message
        assert _KEY not in message

    def test_push_request_exception_does_not_leak_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        log_calls: list[tuple] = []

        def fake_post(*args, **kwargs):
            raise requests.ConnectionError(f'Authorization: Bearer {_KEY}')

        def fake_log(*args, **kwargs) -> None:
            log_calls.append((args, kwargs))

        monkeypatch.setattr(server_chan_max.requests, 'post', fake_post)
        monkeypatch.setattr(server_chan_max.log, 'error', fake_log)

        ok, message = ServerChanMax().push({'PUSH_KEY': _KEY}, '标题', '内容')

        assert not ok
        assert '无法连接推送服务' in message
        assert _KEY not in message
        assert _KEY not in str(log_calls)
