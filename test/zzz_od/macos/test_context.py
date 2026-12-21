"""Mac 原生控制器通过真实 ZContext 装配时始终绑定云会话。"""

import sys
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='需要 macOS 原生控制器')


def test_plain_game_context_binds_real_mac_controller_before_switch(monkeypatch, test_context):
    from zzz_od.cloud.client import get_cloud_session
    from zzz_od.cloud.session import CloudGameSession
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.controller.zzz_pc_controller import ZPcController
    from zzz_od.macos.controller import MacController
    from zzz_od.operation.enter_game.open_game import OpenGame
    from zzz_od.operation.enter_game.switch_account import SwitchAccount

    # 使用真实的 Mac 驱动类型和 ZContext 装配，仅替换外设的构造及打开函数。
    ctx = object.__new__(ZContext)
    ctx.__dict__.update(vars(test_context))
    ctx.controller = None
    game_window = Mock()
    monkeypatch.setattr(ZPcController, '__init__', lambda self, **kwargs: setattr(self, 'game_win', game_window))
    ZContext.init_controller(ctx)
    assert isinstance(ctx.controller, MacController)
    session = get_cloud_session(ctx)
    assert isinstance(session, CloudGameSession)
    assert ctx.controller.cloud_session is session
    op = OpenGame(ctx)
    monkeypatch.setattr(op, 'round_success', Mock())
    op.open_game()
    ctx.controller.game_win.open.assert_called_once_with()
    switch = SwitchAccount(ctx)
    result = switch.open_menu()
    assert result.is_fail and result.status == session.account_switch_error
    ctx.controller = Mock()
    assert get_cloud_session(ctx) is None
