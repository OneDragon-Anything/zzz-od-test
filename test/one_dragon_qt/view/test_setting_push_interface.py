"""通知页的复制按钮应将生成的命令写入桌面剪贴板。"""

from unittest.mock import Mock

from one_dragon_qt.view.setting import setting_push_interface


def test_copy_webhook_command(monkeypatch):
    view = Mock()
    view.ctx.push_service.get_channel_config.return_value = {'URL': 'https://example.test/push'}
    clipboard = Mock()
    monkeypatch.setattr(setting_push_interface.QApplication, 'clipboard', lambda: clipboard)

    setting_push_interface.SettingPushInterface._generate_curl(view, 'unix')

    clipboard.setText.assert_called_once()
    command = clipboard.setText.call_args.args[0]
    assert 'curl' in command and 'https://example.test/push' in command
    view._show_success_message.assert_called_once()
