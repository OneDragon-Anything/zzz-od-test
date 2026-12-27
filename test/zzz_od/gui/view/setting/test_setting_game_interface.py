from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.utils import os_utils
from zzz_od.config.game_config import GameConfig
from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface


def test_pc_game_settings_switch_cloud_and_restore_local_controls(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    config = object.__new__(GameConfig)
    YamlConfig.__init__(config, 'game', is_mock=True)
    config.background_mode = True
    ctx = SimpleNamespace(game_config=config, controller=SimpleNamespace(cloud_session=object()))
    page = SettingGameInterface(ctx)
    page.on_interface_shown()
    app.processEvents()
    app.processEvents()
    local_controls = (page._background_group, page._gamepad_group, page.hdr_btn, page._launch_group)
    assert all(card.isHidden() for card in local_controls)
    assert '前台' in page.help_opt.contentLabel.text()
    assert page._keyboard_group.isVisibleTo(page)
    ctx.controller.cloud_session = None
    page.on_interface_shown()
    app.processEvents()
    app.processEvents()
    assert all(card.isVisibleTo(page) for card in local_controls)
    assert page.background_mode_switch.btn.isChecked() and config.background_mode
    page.close()
