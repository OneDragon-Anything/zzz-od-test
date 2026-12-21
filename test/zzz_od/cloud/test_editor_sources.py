"""两个客户端模式共用编辑器，保存始终写源定义与最初的分档。"""

from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest
import yaml
from PySide6.QtWidgets import QApplication
from qfluentwidgets import InfoBar

from one_dragon.base.cv_process.cv_service import CvService
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext
from one_dragon_qt.view.devtools.devtools_image_analysis_interface import (
    DevtoolsImageAnalysisInterface,
)
from one_dragon_qt.view.devtools.devtools_screen_manage_interface import (
    DevtoolsScreenManageInterface,
)
from zzz_od.cloud.context import configure_cloud_screens
from zzz_od.cloud.screens import CloudCvService, CloudScreenContext


@pytest.fixture
def editors(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    builtin, cloud, pipelines = (tmp_path / name for name in ('builtin', 'cloud', 'pipelines'))
    for folder in (builtin, cloud, pipelines):
        folder.mkdir()
    for name in ('电量检测', '调查战略无等级圈圈'):
        file = f'{name}.yml'
        copyfile(Path(CvService.PIPELINE_DIR) / file, pipelines / file)
    monkeypatch.setattr(CvService, 'PIPELINE_DIR', str(pipelines))
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', builtin)
    monkeypatch.setattr(CloudScreenContext, 'cloud_screen_dir', cloud)
    monkeypatch.setattr(InfoBar, 'success', lambda *args, **kwargs: None)
    ctx = SimpleNamespace(ocr=None, template_loader=None, iter_plugin_screen_dirs=tuple, screen_loader=ScreenContext())
    ctx.cv_service = CvService(ctx)
    yield ctx, builtin, cloud, pipelines
    app.processEvents()


@pytest.mark.parametrize('name', ['电量检测', '调查战略无等级圈圈'])
def test_cv_editor_saves_source_steps_in_both_modes(editors, name):
    ctx, _, _, pipelines = editors
    path = pipelines / f'{name}.yml'
    editor = DevtoolsImageAnalysisInterface(ctx)
    editor.pipeline_combo.setCurrentText(name)
    editor._on_save_pipeline()
    source = path.read_bytes()  # 使用原编辑器序列化格式，比较步骤、参数和实际文件。
    assert yaml.safe_load(source) == [step.to_dict() for step in editor.logic.pipeline.steps]

    configure_cloud_screens(ctx, enabled=True)
    assert isinstance(editor.logic.cv_service, CloudCvService)
    assert editor.logic.load_pipeline(name)
    runtime = ctx.cv_service.load_runtime_pipeline(name)
    assert [step.to_dict() for step in runtime.steps] != yaml.safe_load(source)
    editor._on_save_pipeline()
    assert path.read_bytes() == source

    configure_cloud_screens(ctx, enabled=False)
    assert type(editor.logic.cv_service) is CvService
    assert editor.logic.available_steps is ctx.cv_service.available_steps
    assert editor.logic.load_pipeline(name)
    assert [step.to_dict() for step in ctx.cv_service.load_runtime_pipeline(name).steps] == yaml.safe_load(source)
    editor._on_save_pipeline()
    assert path.read_bytes() == source
    editor.close()


def test_screen_editor_keeps_cloud_file_when_local_id_collides(editors):
    ctx, builtin, cloud, _ = editors
    cloud_file = cloud / 'cloud_home.yml'
    cloud_file.write_text(yaml.safe_dump({'screen_id': 'cloud_home', 'screen_name': '云大厅'}))
    configure_cloud_screens(ctx, enabled=True)
    editor = DevtoolsScreenManageInterface(ctx)
    editor.on_interface_shown()
    editor._on_choose_existed_yml('云大厅')
    editor.chosen_screen.screen_name = '正在编辑的云大厅'

    configure_cloud_screens(ctx, enabled=False)
    ctx.screen_loader.save_screen(ScreenInfo({'screen_id': 'cloud_home', 'screen_name': '本地同 ID'}))
    local_file = builtin / 'cloud_home.yml'
    original_local = local_file.read_bytes()
    editor.on_interface_shown()
    assert editor.chosen_screen.screen_name == '正在编辑的云大厅'
    editor._on_save_clicked()
    assert yaml.safe_load(cloud_file.read_text())['screen_name'] == '正在编辑的云大厅'
    assert local_file.read_bytes() == original_local
    assert ctx.screen_loader.get_screen('本地同 ID').screen_id == 'cloud_home'

    editor.chosen_screen.screen_id = '尚未保存的新名称'
    editor._on_delete_clicked()
    assert not cloud_file.exists() and local_file.read_bytes() == original_local
    assert ctx.screen_loader.get_screen('本地同 ID').screen_id == 'cloud_home'
    editor.close()


def test_screen_editor_shared_file_uses_current_index_after_switch(editors):
    ctx, builtin, _, _ = editors
    ctx.screen_loader.save_screen(ScreenInfo({'screen_id': 'basic', 'screen_name': '公共画面'}))
    configure_cloud_screens(ctx, enabled=True)
    editor = DevtoolsScreenManageInterface(ctx)
    editor.on_interface_shown()
    editor._on_choose_existed_yml('公共画面')
    configure_cloud_screens(ctx, enabled=False)
    ctx.screen_loader.save_screen(ScreenInfo({'screen_id': 'later', 'screen_name': '新建画面'}))
    editor.chosen_screen.screen_name = '已改名公共画面'
    editor._on_save_clicked()
    merged = yaml.safe_load((builtin / '_od_merged.yml').read_text())
    assert {s['screen_name'] for s in merged} == {'已改名公共画面', '新建画面'}
    assert ctx.screen_loader.get_screen('已改名公共画面').screen_id == 'basic'
    editor.close()
