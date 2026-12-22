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
            ('SCX-12345-AbCdEf', 'PUSH_KEY 格式无效，应为 scx-<uid>-<token>'),
            ('scx-0-abc', 'PUSH_KEY 格式无效，应为 scx-<uid>-<token>'),
            ('scx-01-abc', 'PUSH_KEY 格式无效，应为 scx-<uid>-<token>'),
        ]
    )
    def test_validate_config_rejects_invalid_key(self, sendkey: str, expected_message: str) -> None:
        ok, message = ServerChanMax().validate_config({'PUSH_KEY': sendkey})
        assert not ok
        assert message == expected_message
        if sendkey.strip():
            assert sendkey.strip() not in message

    def test_push_builds_v1_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[str, dict]] = []

        def fake_post(url: str, **kwargs) -> MagicMock:
            calls.append((url, kwargs))
            return MagicMock()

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

    def test_push_http_error_does_not_leak_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = requests.Response()
        response.status_code = 401
        response.reason = 'Unauthorized'
        response.url = 'https://12345.max.ft07.com/v1/send'
        monkeypatch.setattr(server_chan_max.requests, 'post', lambda *args, **kwargs: response)
        monkeypatch.setattr(server_chan_max.log, 'error', lambda *args, **kwargs: None)

        ok, message = ServerChanMax().push({'PUSH_KEY': _KEY}, '标题', '内容')

        assert not ok
        assert '401' in message
        assert _KEY not in message
