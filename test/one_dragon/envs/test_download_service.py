"""环境包下载、镜像回退和安装验证均在临时目录运行。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from one_dragon.envs import python_service
from one_dragon.envs.download_service import DownloadService
from one_dragon.envs.env_config import EnvConfig
from one_dragon.envs.python_service import PythonService
from one_dragon.envs.repo_config import SourceOption
from one_dragon.utils import http_utils

_FIRST = 'https://first.invalid'
_SECOND = 'https://second.invalid'
_THIRD = 'https://third.invalid'


class _Config(EnvConfig):
    """仅使用内存中的下载设置。"""

    def __init__(self) -> None:
        self.data = {'env_source': _FIRST, 'last_env_source': 'third'}
        sources = (
            SourceOption('second', '第二个源', _SECOND),
            SourceOption('first', '首选源', _FIRST + '/'),
            SourceOption('third', '第三个源', _THIRD),
        )
        self.repo_config = SimpleNamespace(
            get_source_values=lambda name: sources,
            get_source_default=lambda name: _SECOND,
        )

    def save(self) -> None:
        pass


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> DownloadService:
    monkeypatch.setattr(http_utils, 'download_file', Mock(return_value=False))
    return DownloadService(SimpleNamespace(project_name='demo', python_version='3.11'), _Config())


def _downloads(*responses: str) -> Mock:
    """替换 HTTP 层，ZIP 读写和解压仍走实际文件系统。"""
    pending = iter(responses)

    def serve(url: str, dest: str, **kwargs) -> bool:
        outcome = next(pending)
        if outcome == 'offline':
            return False
        if outcome == 'broken':
            Path(dest).write_bytes(b'invalid')
        else:
            with ZipFile(dest, 'w') as archive:
                if outcome != 'empty':
                    archive.writestr('runtime.txt', outcome)
        return True

    http_utils.download_file.side_effect = serve
    return http_utils.download_file


def _urls(download: Mock) -> list[str]:
    return [call.args[0] for call in download.call_args_list]


def test_download_prefers_selection_then_last_success(service: DownloadService, tmp_path: Path) -> None:
    download = _downloads('offline', 'offline', 'ok')
    assert service.download_env_file('env.zip', str(tmp_path / 'env.zip'))
    assert _urls(download) == [f'{s}/demo/env.zip' for s in (_FIRST, _THIRD, _SECOND)]
    assert service.env_config.env_source == _FIRST
    assert service.env_config.last_env_source == 'second'


def test_unknown_last_source_is_not_a_download_url(service: DownloadService, tmp_path: Path) -> None:
    service.env_config.data['last_env_source'] = 'https://stale.invalid'
    download = _downloads('offline', 'offline', 'offline')
    assert not service.download_env_file('env.zip', str(tmp_path / 'env.zip'))
    assert _urls(download) == [f'{s}/demo/env.zip' for s in (_FIRST, _SECOND, _THIRD)]


@pytest.mark.parametrize('app', ['python', 'uv'])
def test_install_recovers_from_network_and_archive_errors(
    service: DownloadService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: str,
) -> None:
    download = _downloads('offline', 'broken', 'ok')
    target = tmp_path / app
    target.mkdir()
    (target / 'previous').write_bytes(b'old')
    monkeypatch.setattr(python_service, 'DEFAULT_ENV_PATH', str(tmp_path))
    monkeypatch.setattr(python_service, 'DEFAULT_PYTHON_DIR_PATH', str(target))
    monkeypatch.setattr(python_service, 'DEFAULT_UV_DIR_PATH', str(target))
    installer = PythonService(service.project_config, service.env_config, service)
    monkeypatch.setattr(installer, 'get_uv_version', lambda: None)
    if app == 'uv':
        assert installer.install_default_uv(None)[0]
        filename = 'uv-x86_64-pc-windows-msvc.zip'
    else:
        assert installer.install_standalone_python(None)
        filename = 'cpython-3.11.zip'
    assert _urls(download) == [f'{s}/demo/{filename}' for s in (_FIRST, _THIRD, _SECOND)]
    assert (target / 'runtime.txt').read_bytes() == b'ok'
    assert not (target / 'previous').exists()
    assert not (tmp_path / filename).exists()
    assert service.env_config.last_env_source == 'second'
    assert service.env_config.env_source == _FIRST


@pytest.mark.parametrize('bad', ['broken', 'empty'])
def test_all_fail_keeps_installed_runtime(service: DownloadService, tmp_path: Path, bad: str) -> None:
    download = _downloads(bad, 'offline', bad)
    target = tmp_path / 'runtime'
    target.mkdir()
    original = target / 'python.exe'
    original.write_bytes(b'old')
    progress = Mock()
    assert not service.download_and_extract_env_file('env.zip', str(tmp_path), str(target), progress)
    assert original.read_bytes() == b'old'
    assert download.call_count == 3
    assert service.env_config.data['last_env_source'] == 'third'
    assert not (tmp_path / 'env.zip').exists()
    assert progress.call_args.args[0] == 0


def test_bad_cache_does_not_consume_download_budget(service: DownloadService, tmp_path: Path) -> None:
    download = _downloads('offline', 'ok')
    cache = tmp_path / 'env.zip'
    cache.write_bytes(b'old error page')
    target = tmp_path / 'runtime'
    assert service.download_and_extract_env_file(
        cache.name, str(tmp_path), str(target), clean_temp=False, retry_count=2,
    )
    assert download.call_count == 2
    assert cache.is_file()
    assert (target / 'runtime.txt').read_bytes() == b'ok'


def test_cache_hit_preserves_preference(service: DownloadService, tmp_path: Path) -> None:
    cache = tmp_path / 'env.zip'
    with ZipFile(cache, 'w') as archive:
        archive.writestr('runtime.txt', 'ok')
    assert service.download_and_extract_env_file(cache.name, str(tmp_path), str(tmp_path / 'runtime'))
    http_utils.download_file.assert_not_called()
    assert not cache.exists()
    assert service.env_config.data['last_env_source'] == 'third'


@pytest.mark.parametrize(('budget', 'attempts'), [(0, 0), (1, 1), (2, 2), (8, 3)])
def test_retry_limit_never_repeats_a_source(
    service: DownloadService, tmp_path: Path, budget: int, attempts: int,
) -> None:
    download = _downloads('offline', 'offline', 'offline')
    assert not service.download_and_extract_env_file(
        'env.zip', str(tmp_path), str(tmp_path / 'runtime'), retry_count=budget,
    )
    assert download.call_count == attempts
    assert len(set(_urls(download))) == attempts


def test_env_source_proxy_does_not_leak_to_mirror(service: DownloadService, tmp_path: Path) -> None:
    service.env_config.data.update(
        env_source='https://github.com/example/releases/', proxy_type='ghproxy', gh_proxy_url='https://proxy.invalid',
    )
    download = _downloads('offline', 'ok')
    assert service.download_env_file('env.zip', str(tmp_path / 'env.zip'))
    assert _urls(download) == [
        'https://proxy.invalid/https://github.com/example/releases/demo/env.zip',
        f'{_THIRD}/demo/env.zip',
    ]


def test_preference_write_failure_keeps_success(
    service: DownloadService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _downloads('ok')
    save = Mock(side_effect=PermissionError('settings locked'))
    monkeypatch.setattr(service.env_config, 'save', save)
    target = tmp_path / 'runtime'
    assert service.download_and_extract_env_file('env.zip', str(tmp_path), str(target))
    assert (target / 'runtime.txt').read_bytes() == b'ok'
    save.assert_called_once()


def test_locked_destination_restores_previous_install(
    service: DownloadService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    download = _downloads('ok')
    target = tmp_path / 'runtime'
    target.mkdir()
    (target / 'previous').write_bytes(b'old')
    rename = Path.rename

    def reject_install(path: Path, destination: Path) -> Path:
        if destination == target and path.name == 'files':
            raise PermissionError('target locked')
        return rename(path, destination)

    monkeypatch.setattr(Path, 'rename', reject_install)
    progress = Mock()
    assert not service.download_and_extract_env_file('env.zip', str(tmp_path), str(target), progress)
    assert (target / 'previous').read_bytes() == b'old'
    assert not (target / 'runtime.txt').exists()
    assert download.call_count == 1
    assert service.env_config.data['last_env_source'] == 'third'
    assert progress.call_args.args[0] == 0


def test_install_completion_only_after_extraction(service: DownloadService, tmp_path: Path) -> None:
    """下载器单独的 100% 进度不表示安装已完成。"""
    pending = iter(('broken', 'ok'))

    def serve(url: str, dest: str, **kwargs) -> bool:
        if next(pending) == 'broken':
            Path(dest).write_bytes(b'invalid')
        else:
            with ZipFile(dest, 'w') as archive:
                archive.writestr('runtime.txt', 'ok')
        kwargs['progress_callback'](1, '下载完成')
        return True

    http_utils.download_file.side_effect = serve
    target = tmp_path / 'runtime'
    finished = []
    assert service.download_and_extract_env_file(
        'env.zip', str(tmp_path), str(target),
        progress_callback=lambda value, _: finished.append(target.exists()) if value == 1 else None,
    )
    assert finished == [True]


def test_install_keeps_file_at_destination(service: DownloadService, tmp_path: Path) -> None:
    _downloads('ok')
    target = tmp_path / 'runtime'
    target.write_bytes(b'original')
    assert not service.download_and_extract_env_file('env.zip', str(tmp_path), str(target))
    assert target.read_bytes() == b'original'


def test_locked_cache_cleanup_does_not_invalidate_install(
    service: DownloadService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _downloads('ok')
    target = tmp_path / 'runtime'
    cache = tmp_path / 'env.zip'
    unlink = Path.unlink

    def reject_cleanup(path: Path, *args, **kwargs) -> None:
        if path == cache:
            raise PermissionError('cache locked')
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', reject_cleanup)
    assert service.download_and_extract_env_file(cache.name, str(tmp_path), str(target))
    assert (target / 'runtime.txt').read_bytes() == b'ok'
    assert cache.is_file()
