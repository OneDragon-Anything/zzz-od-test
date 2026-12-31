from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.utils import os_utils
from zzz_od.gui.view.hollow_zero.lost_void_challenge_config_interface import (
    LostVoidChallengeConfigInterface,
)
from zzz_od.gui.view.hollow_zero.withered_domain_challenge_config_interface import (
    WitheredDomainChallengeConfigInterface,
)


@pytest.mark.parametrize(
    ('interface', 'directory'),
    [
        (LostVoidChallengeConfigInterface, 'lost_void_challenge'),
        (WitheredDomainChallengeConfigInterface, 'hollow_zero_challenge'),
    ],
)
def test_copy_rename_and_close_in_editor(
    interface: type[
        LostVoidChallengeConfigInterface | WitheredDomainChallengeConfigInterface
    ],
    directory: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    _app = QApplication.instance() or QApplication([])
    ctx = SimpleNamespace(
        team_config=SimpleNamespace(team_list=[]),
        lost_void=SimpleNamespace(investigation_strategy_list=[]),
    )
    folder = tmp_path / 'config' / directory
    folder.mkdir(parents=True)
    sample = folder / '默认.sample.yml'
    content = '# 保留原样\npath_finding: 自定义\nresonium_priority: [测试]\n'
    sample.write_text(content, encoding='utf-8')

    page = interface(ctx)
    page._init_layout()
    page._update_whole_display()
    page.existed_yml_btn.setCurrentIndex(0)
    assert not page.name_opt.isEnabled()
    assert not page.delete_btn.isEnabled()
    assert page.copy_btn.isEnabled()

    page.copy_btn.click()
    assert page.name_opt.isEnabled()
    assert page.name_opt.getValue() == '默认_copy'
    assert (folder / '默认_copy.yml').is_file()
    page.name_opt.line_edit.setText('默认')
    page.name_opt.line_edit.editingFinished.emit()
    assert page.name_opt.getValue() == '默认_copy'
    assert '已存在' in page.error_message.text()

    page.name_opt.line_edit.setText('新名称')
    page.name_opt.line_edit.editingFinished.emit()
    assert page.error_message.isHidden()
    page.cancel_btn.click()
    assert page.chosen_config is None
    assert page.existed_yml_btn.findText('新名称') >= 0
    assert page.existed_yml_btn.findText('默认_copy') == -1
    assert sample.read_text(encoding='utf-8') == content
    assert not (folder / '默认.yml').exists()

    page.create_btn.click()
    assert page.name_opt.getValue() == '自定义-01'
    page.cancel_btn.click()
    assert (folder / '自定义-01.yml').is_file()
    page.close()
