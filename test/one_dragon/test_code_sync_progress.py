from types import SimpleNamespace

import pytest

import one_dragon.devtools.python_launcher as python_launcher
import one_dragon.envs.git_service as git_service_module


def test_git_service_transfer_progress_limits_transfer_messages(monkeypatch) -> None:
    messages: list[tuple[float, str]] = []
    callback = git_service_module._FetchProgressRemoteCallbacks(
        lambda progress, message: messages.append((progress, message)),
        timeout=None,
    )
    timestamps = iter([0.0, 0.1, 0.4])
    monkeypatch.setattr(git_service_module.time, 'monotonic', lambda: next(timestamps))

    callback.transfer_progress(SimpleNamespace(total_objects=10, received_objects=1, received_bytes=0))
    callback.transfer_progress(SimpleNamespace(total_objects=10, received_objects=2, received_bytes=0))
    callback.transfer_progress(SimpleNamespace(total_objects=10, received_objects=3, received_bytes=0))

    assert messages == [
        (0.1, '拉取对象 1/10 (10%)'),
        (0.3, '拉取对象 3/10 (30%)'),
    ]


def test_git_service_transfer_progress_always_shows_final_100_percent(monkeypatch) -> None:
    messages: list[tuple[float, str]] = []
    callback = git_service_module._FetchProgressRemoteCallbacks(
        lambda progress, message: messages.append((progress, message)),
        timeout=None,
    )
    timestamps = iter([0.0, 0.1])
    monkeypatch.setattr(git_service_module.time, 'monotonic', lambda: next(timestamps))

    callback.transfer_progress(SimpleNamespace(total_objects=10, received_objects=1, received_bytes=0))
    callback.transfer_progress(SimpleNamespace(total_objects=10, received_objects=10, received_bytes=0))

    assert messages == [
        (0.1, '拉取对象 1/10 (10%)'),
        (1.0, '拉取对象 10/10 (100%), done.'),
    ]


def test_python_launcher_fetch_latest_code_passes_progress_callback(
    monkeypatch,
) -> None:
    messages: list[tuple[str, str]] = []

    class FakeGitService:

        def __init__(self) -> None:
            self.progress_callback = None

        def fetch_latest_code(self, progress_callback=None):
            self.progress_callback = progress_callback
            progress_callback(0.421, '拉取对象 3/10 (30%)')
            progress_callback(0.500, '检查运行环境兼容性')
            return (
                git_service_module.GitSyncStatus.SUCCESS,
                git_service_module.GitSyncStatus.SUCCESS.value,
            )

    git_service = FakeGitService()
    ctx = SimpleNamespace(
        env_config=SimpleNamespace(auto_update_code=True),
        git_service=git_service,
    )

    monkeypatch.setattr(
        python_launcher,
        'print_message',
        lambda message, level='INFO', flush=False: messages.append((level, message)),
    )

    python_launcher.fetch_latest_code(ctx)

    assert git_service.progress_callback is not None
    assert ('INFO', '拉取对象 3/10 (30%)') in messages
    assert ('INFO', '检查运行环境兼容性') in messages
    assert ('PASS', '更新完成') in messages


def test_python_launcher_fetch_latest_code_silences_framework_console_log(
    monkeypatch,
) -> None:
    configured: list[tuple[object, str | None, bool, bool]] = []

    class FakeGitService:

        def fetch_latest_code(self, progress_callback=None):
            progress_callback(0.500, '检查运行环境兼容性')
            return (
                git_service_module.GitSyncStatus.SUCCESS,
                git_service_module.GitSyncStatus.SUCCESS.value,
            )

    messages: list[tuple[str, str]] = []
    ctx = SimpleNamespace(
        env_config=SimpleNamespace(auto_update_code=True),
        git_service=FakeGitService(),
    )

    def _fake_configure_logger(logger, config):
        configured.append(
            (
                logger,
                config.log_file_path,
                config.add_console_handler,
                config.propagate,
            )
        )
        return logger

    monkeypatch.setattr(
        python_launcher,
        'configure_logger',
        _fake_configure_logger,
    )
    monkeypatch.setattr(
        python_launcher,
        'print_message',
        lambda message, level='INFO', flush=False: messages.append((level, message)),
    )

    python_launcher.fetch_latest_code(ctx)

    assert configured
    assert configured[0][0] is python_launcher.framework_log
    assert configured[0][1] is not None
    assert configured[0][2] is False
    assert configured[0][3] is False
    assert ('INFO', '检查运行环境兼容性') in messages


@pytest.mark.parametrize(
    ('status', 'expected_level', 'expected_message'),
    [
        (git_service_module.GitSyncStatus.SUCCESS, 'PASS', '更新完成'),
        (git_service_module.GitSyncStatus.UP_TO_DATE, 'PASS', '当前已是最新版本'),
        (
            git_service_module.GitSyncStatus.RUNTIME_INCOMPATIBLE,
            'WARNING',
            '新版本需要更新启动器才能使用, 继续使用当前版本',
        ),
        (
            git_service_module.GitSyncStatus.BUILTIN_TAG_UNAVAILABLE,
            'WARNING',
            '暂时无法获取当前版本所需文件, 继续使用内置版本',
        ),
        (
            git_service_module.GitSyncStatus.REMOTE_UNAVAILABLE,
            'WARNING',
            '暂时无法获取更新, 继续使用当前版本',
        ),
        (
            git_service_module.GitSyncStatus.LOCAL_CHANGES,
            'WARNING',
            '检测到程序文件有改动，未自动更新, 继续使用当前版本',
        ),
        (
            git_service_module.GitSyncStatus.LOCAL_UPDATE_FAILED,
            'ERROR',
            '更新没有完成, 请重新运行启动器；仍然失败时请重新安装',
        ),
        (git_service_module.GitSyncStatus.FAILED, 'ERROR', '更新失败, 请查看日志后重试'),
    ],
)
def test_python_launcher_uses_status_specific_result_message(
    monkeypatch: pytest.MonkeyPatch,
    status: git_service_module.GitSyncStatus,
    expected_level: str,
    expected_message: str,
) -> None:
    class FakeGitService:
        def fetch_latest_code(self, progress_callback=None):
            return status, status.value

    messages: list[tuple[str, str]] = []
    ctx = SimpleNamespace(
        env_config=SimpleNamespace(auto_update_code=True),
        git_service=FakeGitService(),
    )
    monkeypatch.setattr(python_launcher, '_configure_runtime_logger', lambda: None)
    monkeypatch.setattr(
        python_launcher,
        'print_message',
        lambda message, level='INFO', flush=False: messages.append((level, message)),
    )

    python_launcher.fetch_latest_code(ctx)

    assert messages[-1] == (expected_level, expected_message)


def test_python_launcher_progress_callback_passes_stage_messages_through() -> None:
    messages: list[tuple[str, str, bool]] = []

    callback = python_launcher.create_git_progress_callback()
    original_print_message = python_launcher.print_message
    python_launcher.print_message = lambda message, level='INFO', flush=False: messages.append((level, message, flush))
    try:
        callback(0.2, '获取远程代码')
        callback(0.5, '检查工作区状态')
        callback(0.3, '拉取对象 3/10 (30%)')
        callback(1.0, '拉取对象 10/10 (100%), done.')
    finally:
        python_launcher.print_message = original_print_message

    assert messages == [
        ('INFO', '获取远程代码', False),
        ('INFO', '检查工作区状态', False),
        ('INFO', '拉取对象 3/10 (30%)', True),
        ('INFO', '拉取对象 10/10 (100%), done.', False),
    ]
