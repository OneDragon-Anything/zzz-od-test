from __future__ import annotations

import os
from typing import TYPE_CHECKING

import numpy as np
import pytest
import requests

from one_dragon.base.push.channel import telegram
from one_dragon.base.push.channel.telegram import Telegram

if TYPE_CHECKING:
    from test.conftest import TestContext

_DUMMY_BOT_TOKEN = '123456:ABC-DEF'
_DUMMY_SUPERGROUP_ID = '-1001234567890'
_DUMMY_API_HOST = 'https://tg-proxy.example.com/'
_DUMMY_PROXY_URL = 'http://127.0.0.1:7890'


class _DummyResponse:
    """模拟 requests.Response，仅暴露 Telegram.push 读取的最小接口。"""

    def __init__(
        self,
        *,
        status_code: int = 200,
        json_data: object = None,
        json_error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._json_data = json_data
        self._json_error = json_error

    def json(self) -> object:
        if self._json_error is not None:
            raise self._json_error
        return self._json_data


class TestTelegram:
    @pytest.mark.requires_secrets('PUSH_TG_BOT_TOKEN', 'PUSH_TG_USER_ID')
    def test_push(self, test_context: TestContext) -> None:
        from test_push_channel_utils import create_test_image

        channel_id = 'TG'

        push_config = test_context.push_service.push_config
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='BOT_TOKEN',
            new_value=os.getenv('PUSH_TG_BOT_TOKEN', ''),
        )
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='USER_ID',
            new_value=os.getenv('PUSH_TG_USER_ID', ''),
        )
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='MESSAGE_THREAD_ID',
            new_value=os.getenv('PUSH_TG_MESSAGE_THREAD_ID', ''),
        )
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='DISABLE_NOTIFICATION',
            new_value=os.getenv('PUSH_TG_DISABLE_NOTIFICATION', '') or 'false',
        )

        # 发送纯文本推送测试
        result, message = test_context.push_service.push(
            channel_id=channel_id,
            content=(
                '这是一条测试推送消息\n\n'
                '包含测试标题和内容，验证推送功能是否正常工作。后续不包含图片。'
            ),
            image=None,
            title='测试推送通知',
        )

        assert result, f'推送测试失败: {message}'

        # 创建测试图片并发送图文推送测试
        test_image = create_test_image(channel_id)
        result, message = test_context.push_service.push(
            channel_id=channel_id,
            content=(
                '这是一条测试推送消息\n\n'
                '包含测试标题和内容，验证推送功能是否正常工作。后续包含图片。'
            ),
            image=test_image,
            title='测试推送通知',
        )

        assert result, f'推送测试失败: {message}'

    @pytest.mark.parametrize(
        'config',
        [
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': '1234567890',
                'DISABLE_NOTIFICATION': 'false',
            },
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': '-123456789',
                'DISABLE_NOTIFICATION': 'true',
            },
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': _DUMMY_SUPERGROUP_ID,
                'MESSAGE_THREAD_ID': '8',
                'DISABLE_NOTIFICATION': '0',
                'API_HOST': _DUMMY_API_HOST,
            },
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': '@example_channel',
                'DISABLE_NOTIFICATION': '1',
            },
            {
                'BOT_TOKEN': f'  {_DUMMY_BOT_TOKEN}  ',
                'USER_ID': f'  {_DUMMY_SUPERGROUP_ID}  ',
                'MESSAGE_THREAD_ID': ' 8 ',
                'DISABLE_NOTIFICATION': ' true ',
                'API_HOST': f'  {_DUMMY_API_HOST}  ',
            },
        ],
    )
    def test_validate_config_accepts_valid_inputs(
        self,
        config: dict[str, str],
    ) -> None:
        ok, message = Telegram().validate_config(config)

        assert ok is True
        assert message == '配置验证通过'

    @pytest.mark.parametrize(
        ('config', 'expected_message'),
        [
            (
                {'BOT_TOKEN': '', 'USER_ID': '1234567890'},
                'BOT_TOKEN 不能为空',
            ),
            (
                {'BOT_TOKEN': '   ', 'USER_ID': '1234567890'},
                'BOT_TOKEN 不能为空',
            ),
            (
                {'BOT_TOKEN': '123456:ABC DEF', 'USER_ID': '1234567890'},
                'BOT_TOKEN 格式无效',
            ),
            (
                {'BOT_TOKEN': '123456:ABC\rDEF', 'USER_ID': '1234567890'},
                'BOT_TOKEN 格式无效',
            ),
            (
                {'BOT_TOKEN': '123456:ABC/DEF', 'USER_ID': '1234567890'},
                'BOT_TOKEN 格式无效',
            ),
            (
                {'BOT_TOKEN': _DUMMY_BOT_TOKEN, 'USER_ID': ''},
                'USER_ID 不能为空',
            ),
            (
                {'BOT_TOKEN': _DUMMY_BOT_TOKEN, 'USER_ID': '0'},
                'USER_ID 格式无效，应为用户/群组数字 ID 或 @频道名',
            ),
            (
                {'BOT_TOKEN': _DUMMY_BOT_TOKEN, 'USER_ID': 'invalid'},
                'USER_ID 格式无效，应为用户/群组数字 ID 或 @频道名',
            ),
            (
                {'BOT_TOKEN': _DUMMY_BOT_TOKEN, 'USER_ID': '@'},
                'USER_ID 格式无效，应为用户/群组数字 ID 或 @频道名',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'MESSAGE_THREAD_ID': '0',
                },
                '话题 ID 必须为正整数',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'MESSAGE_THREAD_ID': '-2',
                },
                '话题 ID 必须为正整数',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'MESSAGE_THREAD_ID': 'abc',
                },
                '话题 ID 必须为正整数',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'DISABLE_NOTIFICATION': 'maybe',
                },
                '静默推送配置无效',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'API_HOST': 'ftp://example.com',
                },
                'API_HOST 格式无效，需以 http:// 或 https:// 开头',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'API_HOST': 'api.telegram.org',
                },
                'API_HOST 格式无效，需以 http:// 或 https:// 开头',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'API_HOST': 'https://example.com?a=1',
                },
                'API_HOST 格式无效，需以 http:// 或 https:// 开头',
            ),
            (
                {
                    'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                    'USER_ID': _DUMMY_SUPERGROUP_ID,
                    'API_HOST': 'https://[::1',
                },
                'API_HOST 格式无效，需以 http:// 或 https:// 开头',
            ),
        ],
    )
    def test_validate_config_rejects_invalid_inputs(
        self,
        config: dict[str, str],
        expected_message: str,
    ) -> None:
        ok, message = Telegram().validate_config(config)

        assert ok is False
        assert message == expected_message
        assert _DUMMY_BOT_TOKEN not in message
        raw_token = config.get('BOT_TOKEN', '').strip()
        if raw_token:
            assert raw_token not in message

    def test_push_text_builds_request(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[dict[str, object]] = []

        def _fake_post(url: str, **kwargs: object) -> _DummyResponse:
            calls.append({'url': url, **kwargs})
            return _DummyResponse(status_code=200, json_data={'ok': True})

        monkeypatch.setattr(telegram.requests, 'post', _fake_post)

        channel = Telegram()
        ok, message = channel.push(
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': _DUMMY_SUPERGROUP_ID,
                'MESSAGE_THREAD_ID': '',
                'DISABLE_NOTIFICATION': 'false',
            },
            title='标题',
            content='内容',
        )

        assert (ok, message) == (True, '推送成功')
        assert len(calls) == 1
        assert calls[0]['url'] == (
            f'https://api.telegram.org/bot{_DUMMY_BOT_TOKEN}/sendMessage'
        )
        assert calls[0]['json'] == {
            'chat_id': _DUMMY_SUPERGROUP_ID,
            'text': '标题\n内容',
        }
        assert calls[0]['timeout'] == 15
        assert calls[0]['proxies'] == {'http': None, 'https': None, 'all': None}

        ok, message = channel.push(
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': _DUMMY_SUPERGROUP_ID,
                'MESSAGE_THREAD_ID': ' 8 ',
                'DISABLE_NOTIFICATION': 'true',
                'API_HOST': _DUMMY_API_HOST,
            },
            title='标题',
            content='内容',
            proxy_url=_DUMMY_PROXY_URL,
        )

        assert (ok, message) == (True, '推送成功')
        assert len(calls) == 2
        assert calls[1]['url'] == (
            f'https://tg-proxy.example.com/bot{_DUMMY_BOT_TOKEN}/sendMessage'
        )
        assert calls[1]['json'] == {
            'chat_id': _DUMMY_SUPERGROUP_ID,
            'text': '标题\n内容',
            'message_thread_id': 8,
            'disable_notification': True,
        }
        assert calls[1]['timeout'] == 15
        expected_proxies = channel.get_proxy(_DUMMY_PROXY_URL)
        assert calls[1]['proxies'] == expected_proxies
        assert expected_proxies['http'] == _DUMMY_PROXY_URL
        assert expected_proxies['https'] == _DUMMY_PROXY_URL

    def test_push_photo_builds_multipart_request(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[dict[str, object]] = []

        def _fake_post(url: str, **kwargs: object) -> _DummyResponse:
            calls.append({'url': url, **kwargs})
            return _DummyResponse(status_code=200, json_data={'ok': True})

        monkeypatch.setattr(telegram.requests, 'post', _fake_post)

        channel = Telegram()
        image = np.zeros((32, 32, 3), dtype=np.uint8)
        config = {
            'BOT_TOKEN': _DUMMY_BOT_TOKEN,
            'USER_ID': _DUMMY_SUPERGROUP_ID,
            'MESSAGE_THREAD_ID': '8',
            'DISABLE_NOTIFICATION': 'true',
        }

        ok, message = channel.push(
            config,
            title='标题',
            content='内容',
            image=image,
        )

        assert (ok, message) == (True, '推送成功')
        assert len(calls) == 1
        assert calls[0]['url'] == (
            f'https://api.telegram.org/bot{_DUMMY_BOT_TOKEN}/sendPhoto'
        )
        assert calls[0]['data'] == {
            'chat_id': _DUMMY_SUPERGROUP_ID,
            'caption': '标题\n内容',
            'message_thread_id': '8',
            'disable_notification': 'true',
        }
        assert calls[0]['timeout'] == 30
        files = calls[0]['files']
        assert isinstance(files, dict)
        photo = files['photo']
        assert isinstance(photo, tuple)
        assert photo[0] == 'image.jpg'
        assert isinstance(photo[1], bytes)
        assert photo[1].startswith(b'\xff\xd8')
        assert photo[2] == 'image/jpeg'

        # 图片编码失败时应直接中止，不发起网络请求
        calls.clear()
        monkeypatch.setattr(channel, 'image_to_bytes', lambda _img: None)
        ok, message = channel.push(
            config,
            title='标题',
            content='内容',
            image=image,
        )

        assert (ok, message) == (False, '图片处理失败')
        assert calls == []

    @pytest.mark.parametrize(
        ('status_code', 'json_data', 'json_error', 'expected_message'),
        [
            (
                400,
                {
                    'ok': False,
                    'error_code': 400,
                    'description': 'Bad Request: message thread not found',
                },
                None,
                'Telegram 推送失败: Bad Request: message thread not found',
            ),
            (
                502,
                None,
                ValueError('non-json body'),
                'Telegram 推送失败: HTTP 502',
            ),
            (
                200,
                None,
                ValueError('invalid json'),
                'Telegram 响应格式异常',
            ),
            (
                200,
                {'unexpected': True},
                None,
                'Telegram 响应格式异常',
            ),
            (
                400,
                {
                    'ok': False,
                    'description': f'Invalid /bot{_DUMMY_BOT_TOKEN}/sendMessage',
                },
                None,
                'Telegram 推送失败: Invalid /bot***/sendMessage',
            ),
            (
                403,
                {
                    'ok': False,
                    'error_code': 403,
                    'description': "Forbidden: bots can't send messages to bots",
                },
                None,
                "Telegram 推送失败: Forbidden: bots can't send messages to bots",
            ),
        ],
    )
    def test_push_handles_api_and_http_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status_code: int,
        json_data: object,
        json_error: Exception | None,
        expected_message: str,
    ) -> None:
        monkeypatch.setattr(
            telegram.requests,
            'post',
            lambda *_args, **_kwargs: _DummyResponse(
                status_code=status_code,
                json_data=json_data,
                json_error=json_error,
            ),
        )

        ok, message = Telegram().push(
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': _DUMMY_SUPERGROUP_ID,
            },
            title='标题',
            content='内容',
        )

        assert ok is False
        assert message == expected_message
        assert _DUMMY_BOT_TOKEN not in message

    @pytest.mark.parametrize(
        ('exc_cls', 'expected_message'),
        [
            (requests.Timeout, 'Telegram 推送超时，请检查网络或代理配置'),
            (
                requests.ConnectionError,
                'Telegram 无法连接服务器，请检查网络、代理或 API_HOST 配置',
            ),
            (requests.RequestException, 'Telegram 推送请求失败'),
        ],
    )
    def test_push_request_exception_does_not_leak_token(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exc_cls: type[requests.RequestException],
        expected_message: str,
    ) -> None:
        log_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def _fake_post(*_args: object, **_kwargs: object) -> object:
            raise exc_cls(
                'request failed for '
                f'https://api.telegram.org/bot{_DUMMY_BOT_TOKEN}/sendMessage'
            )

        def _fake_log_error(*args: object, **kwargs: object) -> None:
            log_calls.append((args, kwargs))

        monkeypatch.setattr(telegram.requests, 'post', _fake_post)
        monkeypatch.setattr(telegram.log, 'error', _fake_log_error)

        ok, message = Telegram().push(
            {
                'BOT_TOKEN': _DUMMY_BOT_TOKEN,
                'USER_ID': _DUMMY_SUPERGROUP_ID,
            },
            title='标题',
            content='内容',
        )

        assert ok is False
        assert message == expected_message
        assert _DUMMY_BOT_TOKEN not in message
        assert log_calls
        assert _DUMMY_BOT_TOKEN not in str(log_calls)
