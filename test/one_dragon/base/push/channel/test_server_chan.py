from __future__ import annotations

import os
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from test_push_channel_utils import create_test_image

from one_dragon.base.push.channel import server_chan
from one_dragon.base.push.channel.server_chan import ServerChan

if TYPE_CHECKING:
    from test.conftest import TestContext

_MAX_KEY = 'scx-12345-AbCdEfGhIjKlMnOpQrStUvWx'


def _mock_response(payload: dict) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    return response


class TestServerChan:

    @pytest.mark.requires_secrets('PUSH_SERVER_CHAN_PUSH_KEY')
    def test_push(self, test_context: TestContext):
        channel_id = 'SERVERCHAN'

        push_config = test_context.push_service.push_config
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='PUSH_KEY',
            new_value=os.getenv('PUSH_SERVER_CHAN_PUSH_KEY')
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

    def test_push_routes_max_key_to_v1_send(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[str, dict]] = []

        def fake_post(url: str, **kwargs) -> MagicMock:
            calls.append((url, kwargs))
            return _mock_response({'pushid': '1', 'message_id': '1'})

        monkeypatch.setattr(server_chan.requests, 'post', fake_post)

        ok, message = ServerChan().push(
            {'PUSH_KEY': f' {_MAX_KEY} '},
            '标题',
            '内容',
            proxy_url='http://127.0.0.1:7890',
        )

        assert ok, message
        url, kwargs = calls[0]
        assert url == 'https://12345.max.ft07.com/v1/send'
        assert kwargs['headers'] == {
            'Authorization': f'Bearer {_MAX_KEY}',
            'Content-Type': 'application/json',
        }
        assert kwargs['json'] == {'title': '标题', 'desp': '内容'}
        assert kwargs['proxies'] == {
            'http': 'http://127.0.0.1:7890',
            'https': 'http://127.0.0.1:7890',
        }

    def test_push_keeps_sctp_and_turbo_routes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        urls: list[str] = []

        def fake_post(url: str, **kwargs) -> MagicMock:
            urls.append(url)
            return _mock_response({'code': 0})

        monkeypatch.setattr(server_chan.requests, 'post', fake_post)

        channel = ServerChan()
        ok, message = channel.push({'PUSH_KEY': 'sctp12345tAbCdEf'}, '标题', '内容')
        assert ok, message

        ok, message = channel.push({'PUSH_KEY': 'SCT12345TAbCdEf'}, '标题', '内容')
        assert ok, message

        assert urls == [
            'https://12345.push.ft07.com/send/sctp12345tAbCdEf.send',
            'https://sctapi.ftqq.com/SCT12345TAbCdEf.send',
        ]

    @pytest.mark.parametrize('sendkey', [
        'scx-12345-short',
        'scx-12345-AbCd\rEfGhIjKlMnOpQrStUvWx',
    ])
    def test_invalid_max_key_does_not_fall_back(
        self,
        monkeypatch: pytest.MonkeyPatch,
        sendkey: str,
    ) -> None:
        calls: list[tuple] = []
        monkeypatch.setattr(
            server_chan.requests,
            'post',
            lambda *args, **kwargs: calls.append((args, kwargs)),
        )

        ok, message = ServerChan().push({'PUSH_KEY': sendkey}, '标题', '内容')

        assert not ok
        assert 'PUSH_KEY 格式无效' in message
        assert sendkey.strip() not in message
        assert calls == []
