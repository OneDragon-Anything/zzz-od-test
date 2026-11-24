"""启动器下载任务的去重键与目标版本无关。"""

from __future__ import annotations

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from types import SimpleNamespace  # noqa: E402

from one_dragon_qt.services.download_queue_service import (  # noqa: E402
    DownloadQueueService,
    ResourceDownloadSpec,
    ResourceDownloadTaskState,
)


def _launcher_spec(target: str) -> ResourceDownloadSpec:
    return ResourceDownloadSpec(
        resource_id='launcher_runtime',
        resource_type='launcher',
        title='启动器',
        current_version='v1.0.0',
        target_version=target,
        downloader_factory=lambda: None,
        version_independent=True,
    )


def test_launcher_key_ignores_target_version() -> None:
    assert _launcher_spec('latest').task_key == _launcher_spec('v2.0.0').task_key
    model = ResourceDownloadSpec(
        resource_id='ocr',
        resource_type='model',
        title='OCR',
        current_version='a',
        target_version='b',
        downloader_factory=lambda: None,
    )
    assert model.task_key == 'ocr:b'


def test_enqueue_returns_existing_launcher_task_for_other_version() -> None:
    queue = DownloadQueueService(SimpleNamespace())
    queue._start_next = lambda: None  # 不启动下载线程
    first = queue.enqueue(_launcher_spec('latest'))

    assert queue.enqueue(_launcher_spec('v2.0.0')) is first
    assert len(queue.tasks) == 1


def test_retry_with_new_spec_replaces_target_version() -> None:
    queue = DownloadQueueService(SimpleNamespace())
    queue._start_next = lambda: None
    task = queue.enqueue(_launcher_spec('v1.5.0'))
    task.state = ResourceDownloadTaskState.FAILED

    queue.retry(task.task_key, _launcher_spec('v2.0.0'))

    assert task.state == ResourceDownloadTaskState.WAITING
    assert task.spec.target_version == 'v2.0.0'
