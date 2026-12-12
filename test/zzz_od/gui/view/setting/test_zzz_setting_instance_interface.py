from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from one_dragon.base.config.game_account_config import GameAccountConfig
from one_dragon.base.config.one_dragon_config import OneDragonConfig, OneDragonInstance
from one_dragon.base.config.yaml_config import YamlConfig
from zzz_od.gui.view.setting.zzz_setting_instance_interface import (
    ZSettingInstanceInterface,
)


@pytest.mark.parametrize('fixed', [True, False])
def test_cloud_allows_fixing_previous_forced_login_and_region(fixed, monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    account = object.__new__(GameAccountConfig)
    YamlConfig.__init__(account, 'game_account', is_mock=True)
    account.game_region = 'cn_b'
    account.password = 'saved'
    account.game_path = 'local.exe'
    od = object.__new__(OneDragonConfig)
    YamlConfig.__init__(od, 'one_dragon', is_mock=True)
    od.instance_list = [OneDragonInstance(1, 'test', True, True, force_login_before_run=True)]
    ctx = SimpleNamespace(
        one_dragon_config=od, game_account_config=account, fixed_cloud_client=fixed,
        env_config=SimpleNamespace(developer_mode=True), run_context=SimpleNamespace(is_context_stop=True),
        init_controller=Mock(),
    )
    page = ZSettingInstanceInterface(ctx)
    page.on_interface_shown()
    app.processEvents()
    app.processEvents()
    if fixed:
        assert page.custom_win_title_opt.isHidden() and page.game_path_opt.isHidden()
    else:
        assert page.bilibili_account_name.isVisibleTo(page)
        page.client_type_opt.combo_box.setCurrentIndex(1)
        assert account.client_type == 'cloud'
        exe = str(tmp_path / 'cloud.EXE')
        picker = Mock(return_value=(exe, ''))
        monkeypatch.setattr(QFileDialog, 'getOpenFileName', picker)
        page._on_game_path_clicked()
        assert '云' in picker.call_args.args[1]
        assert account.game_path == exe
    assert page.cloud_hint.isVisibleTo(page) and page.bilibili_account_name.isHidden()
    assert page.force_login_opt.isVisibleTo(page) and od.current_instance_force_login
    assert page.game_region_opt.isVisibleTo(page) and account.game_region == 'cn_b'
    assert page.instance_card_list[0].login_btn.isHidden()

    page.force_login_opt.btn.setChecked(False)
    page.game_region_opt.combo_box.setCurrentIndex(0)
    assert page.game_region_opt.isHidden() and account.game_region == 'cn'
    assert page.force_login_opt.isHidden() and not od.current_instance_force_login
    assert page.game_account_opt.isHidden() and page.game_password_opt.isHidden()
    if not fixed:
        page.client_type_opt.combo_box.setCurrentIndex(0)
        assert account.game_path == 'local.exe'
        assert page.game_password_opt.isVisibleTo(page) and account.password == 'saved'
        assert page.game_region_opt.isVisibleTo(page) and page.force_login_opt.isVisibleTo(page)
        assert page.cloud_hint.isHidden()
    page.close()
