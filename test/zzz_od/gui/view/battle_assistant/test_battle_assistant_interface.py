from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.base.config.yaml_config import YamlConfig
from zzz_od.application.battle_assistant.battle_assistant_config import (
    BattleAssistantConfig,
)
from zzz_od.config.model_config import ModelConfig
from zzz_od.gui.view.battle_assistant.battle_assistant_interface import (
    BattleAssistantInterface,
)


@pytest.mark.parametrize('supports_gpu', [True, False])
def test_gpu_control_respects_platform_and_preserves_saved_choice(monkeypatch, supports_gpu):
    app = QApplication.instance() or QApplication([])
    config = object.__new__(BattleAssistantConfig)
    YamlConfig.__init__(config, 'battle_assistant', is_mock=True)
    model = object.__new__(ModelConfig)
    YamlConfig.__init__(model, 'model', is_mock=True)
    model.flash_classifier_gpu = True
    ctx = SimpleNamespace(
        battle_assistant_config=config, model_config=model,
        controller=SimpleNamespace(cloud_session=object()), supports_gpu_inference=supports_gpu,
    )
    page = BattleAssistantInterface(ctx)
    top = page.get_widget_at_top()
    monkeypatch.setattr(page, '_update_auto_battle_config_opts', lambda: None)
    monkeypatch.setattr(page, '_update_dodge_way_opts', lambda: None)
    page._init_config_cards()
    app.processEvents()
    app.processEvents()
    if supports_gpu:
        assert page.gpu_opt.btn.isVisibleTo(top) and page.gpu_opt.btn.isChecked()
    else:
        assert page.gpu_opt.btn.isHidden() and page.gpu_opt.adapter is None
        assert 'CPU' in page.gpu_opt.contentLabel.text() and '声音闪避' in page.gpu_opt.contentLabel.text()
    assert model.flash_classifier_gpu
    top.close()
    page.close()
