"""资源页只注册当前安装方式可用的更新入口，模型下载独立可用。"""

import sys
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from one_dragon.base.config.basic_model_config import BasicModelConfig
from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.envs.env_config import EnvConfig
from one_dragon.envs.repo_config import RepoConfig
from one_dragon_qt.services.download_queue_service import DownloadQueueService
from one_dragon_qt.view.resource_management_interface import ResourceManagementInterface
from one_dragon_qt.widgets.download_card.launcher_download_card import (
    LauncherVersionChecker,
)
from one_dragon_qt.widgets.install_card.code_install_card import CodeInstallCard


def _resource_context() -> OneDragonContext:
    ctx = object.__new__(OneDragonContext)
    ctx.repo_config = RepoConfig()
    ctx.project_config = Mock()
    ctx.git_service = Mock()
    ctx.env_config = object.__new__(EnvConfig)
    YamlConfig.__init__(ctx.env_config, 'env', is_mock=True)
    ctx.env_config.repo_config = ctx.repo_config
    ctx.env_config.developer_mode = True
    ctx.model_config = object.__new__(BasicModelConfig)
    YamlConfig.__init__(ctx.model_config, 'model', is_mock=True)
    ctx.model_config.repo_config = ctx.repo_config
    ctx.model_config.ocr_use_gpu = True  # 模拟从其他平台迁移的配置。
    return ctx


@pytest.mark.parametrize(
    'code_sync,launcher_updates,gpu',
    [
        (True, True, True),
        (True, False, False),
        (False, False, False),
        (False, False, True),
    ],
)
def test_resource_controls_follow_independent_capabilities(
    monkeypatch, code_sync, launcher_updates, gpu
):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    ctx = _resource_context()
    assert ctx.update_service.supports_code_sync == (sys.platform != 'darwin')
    ctx.update_service.supports_code_sync = code_sync
    ctx.update_service.supports_launcher_updates = launcher_updates
    ctx.supports_gpu_inference = gpu
    refresh = Mock()
    monkeypatch.setattr(CodeInstallCard, 'check_and_update_display', refresh)
    monkeypatch.setattr(LauncherVersionChecker, 'start', Mock())
    page = ResourceManagementInterface(ctx, DownloadQueueService(ctx))
    reload_ocr = Mock()
    monkeypatch.setattr(page, '_on_ocr_gpu_changed', reload_ocr)
    page.on_interface_shown()
    page.on_interface_shown()
    page._update_developer_visibility()
    app.processEvents()

    assert hasattr(page, 'launcher_opt') is launcher_updates
    assert page.model_resource_cards
    for card in [page.ocr_opt, *page.model_resource_cards.values()]:
        assert card.download_btn.isVisibleTo(page)
        assert card.gpu_opt.isVisibleTo(page) is gpu
    assert ctx.model_config.ocr_use_gpu
    if not gpu:
        reload_ocr.assert_not_called()
    for resource in ctx.model_config.get_model_resources():
        if resource.gpu_config_key is not None:
            page.model_resource_cards[resource.config_key].gpu_changed.emit(True)
            assert ctx.model_config.get(resource.gpu_config_key, False) is gpu
    if code_sync:
        assert page.code_card.isVisibleTo(page)
        assert page.history_button.isVisibleTo(page)
        assert page.settings_button.isVisibleTo(page)
        assert refresh.called
    else:
        assert page.code_card is None
        assert not hasattr(page, 'history_button')
        assert not hasattr(page, 'repository_url_opt')
        refresh.assert_not_called()
        ctx.git_service.update_remote.assert_not_called()
    page.close()
