from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.base.config.yaml_config import YamlConfig
from zzz_od.application.battle_assistant.battle_assistant_config import (
    BattleAssistantConfig,
)
from zzz_od.gui.view.battle_assistant import assistant_input_card
from zzz_od.gui.view.battle_assistant.battle_assistant_interface import (
    BattleAssistantInterface,
)
from zzz_od.gui.view.devtools.operation_debug_interface import OperationDebugInterface


@pytest.mark.parametrize('page_type', [BattleAssistantInterface, OperationDebugInterface])
def test_cloud_input_card_never_installs_driver_or_overwrites_desktop_mode(page_type, monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = object.__new__(BattleAssistantConfig)
    YamlConfig.__init__(config, 'battle_assistant', is_mock=True)
    config.background_mode = True
    probe = Mock(return_value=True)
    monkeypatch.setattr(assistant_input_card, 'check_background_mode_available', probe)
    ctx = SimpleNamespace(battle_assistant_config=config, controller=SimpleNamespace(cloud_session=object()))
    page = page_type(ctx)
    top = page.get_widget_at_top()
    card = page.background_mode_opt
    card.bind(ctx)
    assert card.btn.isHidden() and '前台' in card.contentLabel.text()
    probe.assert_not_called()
    assert config.background_mode

    ctx.controller.cloud_session = None
    card.bind(ctx)
    app.processEvents()
    app.processEvents()
    assert card.btn.isVisibleTo(top) and card.btn.isChecked()
    probe.assert_called_once_with(page)
    ctx.controller.cloud_session = object()
    card.bind(ctx)
    app.processEvents()
    assert card.btn.isHidden() and not card.btn.isChecked()
    assert config.background_mode
    probe.assert_called_once_with(page)
    top.close()
    page.close()
