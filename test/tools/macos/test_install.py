"""用临时项目验证安装、升级和校验。编译、签名、下载与 pip 均不执行。"""

import hashlib
import importlib.util
import io
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

import zzz_od


@pytest.fixture
def installer(tmp_path, monkeypatch):
    script = Path(zzz_od.__file__).resolve().parents[2] / 'tools/macos/install.py'
    spec = importlib.util.spec_from_file_location('mac_install', script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ROOT = tmp_path / 'project'
    (mod.ROOT / '.install/macos').mkdir(parents=True)
    mod.subprocess = Mock()
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path / 'home'))
    return mod


@pytest.fixture
def installed_app(installer, tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(Image, 'open', MagicMock())
    installer.APP_NAME = 'OneDragon.app'
    installer.install_qt_plugins = Mock()
    app = installer.install_gui(tmp_path / 'Applications')
    (app / 'marker').write_bytes(b'original')
    return app


def test_install_refuses_same_name_from_another_project(installer, installed_app):
    installer.ROOT = installer.ROOT.with_name('other')
    installer.subprocess.run.reset_mock()
    with pytest.raises(RuntimeError, match='其他项目'):
        installer.install_gui(installed_app.parent)
    installer.subprocess.run.assert_not_called()
    assert (installed_app / 'marker').read_bytes() == b'original'


def test_upgrade_restores_backup_if_publishing_fails(installer, installed_app, monkeypatch):
    rename = Path.rename

    def fail_publish(source, target):
        if source.name == installer.APP_NAME and target == installed_app:
            assert not installed_app.exists()
            raise OSError('模拟替换失败')
        return rename(source, target)

    monkeypatch.setattr(Path, 'rename', fail_publish)
    with pytest.raises(OSError, match='模拟替换失败'):
        installer.install_gui(installed_app.parent)
    assert (installed_app / 'marker').read_bytes() == b'original'


@pytest.fixture
def qt_entry(installer, tmp_path, monkeypatch):
    if sys.platform == 'win32':
        pytest.skip('Qt 插件使用 macOS 目录符号链接')
    from PySide6.QtCore import QLibraryInfo

    plugins = tmp_path / 'plugins'
    library = plugins / 'platforms/libqcocoa.dylib'
    library.parent.mkdir(parents=True)
    library.touch()
    monkeypatch.setattr(QLibraryInfo, 'path', lambda _: str(plugins))
    return installer.ROOT / '.install/macos/qt-plugins', library


def test_qt_plugin_links_survive_reinstall(installer, qt_entry):
    entry, library = qt_entry
    cache = installer.install_qt_plugins()
    link = entry / 'platforms/libqcocoa.dylib'
    assert link.samefile(library) and not link.readlink().is_absolute()
    assert installer.install_qt_plugins() == cache
    assert entry.samefile(cache / 'qt-plugins') and link.samefile(library)


@pytest.mark.parametrize('occupied', ['file', 'directory', 'foreign_link'])
def test_qt_plugin_migration_preserves_unknown_files(installer, qt_entry, occupied):
    entry, _ = qt_entry
    if occupied == 'foreign_link':
        foreign = entry.parent / 'unrelated'
        foreign.mkdir()
        entry.symlink_to(foreign, target_is_directory=True)
    elif occupied == 'directory':
        entry.mkdir()
    marker = entry if occupied == 'file' else entry / 'user-data'
    marker.write_bytes(b'keep')
    with pytest.raises(RuntimeError, match='其他文件|其他目录'):
        installer.install_qt_plugins()
    assert marker.read_bytes() == b'keep'


def _download(payload, root):
    def run(command, *, check):
        assert check and command[0] == 'curl' and command[-2] == '-o'
        dest = Path(command[-1])
        assert dest.is_relative_to(root)
        dest.write_bytes(payload)

    return run


@pytest.mark.parametrize(
    ('group', 'files'),
    [
        ('onnx_ocr', ['rec.onnx', 'det.onnx', 'cls.onnx', 'ppocrv6_dict.txt', 'simfang.ttf']),
        ('flash_classifier', ['model.onnx', 'labels.csv']),
    ],
    ids=['ocr', 'yolo'],
)
def test_verified_model_is_not_downloaded_twice(installer, group, files):
    archive = io.BytesIO()
    content = hashlib.sha256()
    with zipfile.ZipFile(archive, 'w') as bundle:
        for filename in files:
            bundle.writestr(filename, filename.encode())
            content.update(hashlib.sha256(filename.encode()).digest())
    payload = archive.getvalue()
    installer.subprocess.run.side_effect = _download(payload, installer.ROOT)
    digest = hashlib.sha256(payload).hexdigest()
    for _ in range(2):
        installer.install_model(group, 'demo', digest, content.hexdigest())
    installer.subprocess.run.assert_called_once()
    folder = installer.ROOT / 'assets/models' / group / 'demo'
    assert all((folder / f).read_bytes() == f.encode() for f in files)


def test_corrupt_download_does_not_replace_existing_model(installer):
    model = installer.ROOT / 'assets/models/flash_classifier/demo/model.onnx'
    model.parent.mkdir(parents=True)
    model.write_bytes(b'original')
    installer.subprocess.run.side_effect = _download(b'corrupt', installer.ROOT)
    with pytest.raises(RuntimeError, match='摘要不符'):
        installer.install_model('flash_classifier', 'demo', '0' * 64, '1' * 64)
    assert model.read_bytes() == b'original'


@pytest.mark.parametrize('dev', [False, True], ids=['runtime', 'dev'])
def test_mac_dependencies_keep_dev_tools_optional(installer, dev):
    (installer.ROOT / 'pyproject.toml').write_text(
        '[project]\ndependencies = ["pywin32<312", "onnxruntime-directml==1"]\n'
        '[dependency-groups]\ndev = ["pytest>=8", "ruff>=1", "pyuac==1"]\n'
    )
    installer.install_dependencies(dev)
    install, check = installer.subprocess.run.call_args_list
    args = install.args[0]
    assert 'onnxruntime==1' in args
    assert not {'pywin32<312', 'onnxruntime-directml==1', 'pyuac==1'}.intersection(args)
    assert ('pytest>=8' in args) is dev and ('ruff>=1' in args) is dev
    assert check.args[0][-2:] == ['pip', 'check']
