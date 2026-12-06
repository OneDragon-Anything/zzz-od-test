import os

import pytest
from test.conftest import TestContext
from test_push_channel_utils import create_test_image


class TestPushPlus:

    @pytest.mark.requires_secrets('PUSH_PUSH_PLUS_TOKEN')
    def test_push(self, test_context: TestContext):
        channel_id = 'PUSH_PLUS'

        push_config = test_context.push_service.push_config
        push_config.update_channel_config_value(
            channel_id=channel_id,
            field_name='TOKEN',
            new_value=os.getenv('PUSH_PUSH_PLUS_TOKEN')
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
