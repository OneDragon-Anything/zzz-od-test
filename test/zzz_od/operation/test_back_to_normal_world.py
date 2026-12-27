"""验证普通客户端从战败结算页沿既有大世界导航处理。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zzz_od.operation.back_to_normal_world import BackToNormalWorld


@pytest.mark.parametrize('context_factory', [SimpleNamespace, Mock])
def test_native_client_delegates_battle_defeat_to_screen_navigation(monkeypatch, context_factory):
    op = BackToNormalWorld(context_factory())
    monkeypatch.setattr(op, 'check_and_update_current_screen', lambda: '迷失之地-战斗失败')
    navigate = Mock(return_value=op.round_success('大世界-普通'))
    monkeypatch.setattr(op, 'round_by_goto_screen', navigate)
    retreat = Mock()
    monkeypatch.setattr(op, 'round_by_find_and_click_area', retreat)

    result = op.check_screen_and_run()

    assert result.is_success and result.status == '大世界-普通'
    navigate.assert_called_once_with(screen=op.last_screenshot, screen_name='大世界-普通', retry_wait=None)
    retreat.assert_not_called()
