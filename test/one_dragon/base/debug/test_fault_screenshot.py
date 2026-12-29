import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import cv2
import numpy as np
import pytest

from one_dragon.base.debug import fault_records as faults
from one_dragon.utils.log_utils import log


def test_success_releases_staged_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    run = faults.begin_run('recovered', screenshot_provider=lambda: np.zeros((8, 8, 3), dtype=np.uint8))
    try:
        faults.record_fault('中途失败')
        directory = faults.get_run_temp_dir(run)
        assert directory is not None and any(directory.glob('*.png'))
    finally:
        faults.end_run(run, 'success')
    assert not directory.exists() and not list(tmp_path.rglob('*.zip'))


def test_only_faults_take_independent_screenshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """正常轮次不留图，错误与卡死分别冻结当时的画面，最终失败时有完整日志。"""
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    capture = Mock(return_value=image)
    run_id = faults.begin_run('fault-screen', screenshot_provider=capture)
    try:
        for i in range(625):
            log.debug('正常识别 %s', i)
        capture.assert_not_called()
        image[:] = [12, 20, 31]
        log.error('模拟错误', extra={'fault_node': '识别'})
        capture.assert_called_once_with()
        image[:] = [99, 20, 31]
        faults.report_stall(run_id, '等待', '模拟卡死')
        directory = faults.get_run_temp_dir(run_id)
        assert directory is not None and len(list(directory.glob('*.png'))) == 2
        image.fill(0)
    finally:
        faults.end_run(run_id, 'fail')
        faults.wait_for_all_faults()
    assert capture.call_count == 2
    record, = [r for r in faults.list_faults() if r.run_id == run_id]
    result = faults.wait_for_fault(record.fault_id)
    assert result.state == 'ready' and result.run_result == 'fail'
    with ZipFile(result.archive_path) as archive:
        summary = json.loads(archive.read('summary.json'))
        assert [e['node'] for e in summary['errors']] == ['识别', '等待']
        frames = {frame['frame_id']: frame['file'] for frame in summary['frames']}
        for event, red in zip(summary['errors'], [12, 99], strict=True):
            encoded = np.frombuffer(archive.read(frames[event['frame_id']]), dtype=np.uint8)
            assert (cv2.imdecode(encoded, cv2.IMREAD_COLOR) == [31, 20, red]).all()
        text = archive.read('app_log.txt').decode()
        assert '正常识别 0' in text and '正常识别 624' in text and '模拟卡死' in text


def test_unavailable_screen_preserves_logs_without_recapture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    capture = Mock(return_value=None)
    run_id = faults.begin_run('missing-screen', screenshot_provider=capture)
    try:
        fault_id = faults.record_fault('模拟故障')
    finally:
        faults.end_run(run_id, 'fail')
        faults.wait_for_all_faults()
    result = faults.wait_for_fault(fault_id)
    assert result.state == 'failed'
    with ZipFile(result.archive_path) as archive:
        assert '模拟故障' in archive.read('app_log.txt').decode()
        assert 'MISSING_FRAMES.txt' in archive.namelist()
        assert not any(name.endswith('.png') for name in archive.namelist())
    # 已发布的缺图包不能通过重打包恢复现场。
    assert not faults.retry_fault(fault_id)
    capture.assert_called_once_with()


def test_late_frame_does_not_recreate_run_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faults.os_utils, 'get_work_dir', lambda: str(tmp_path))
    started = threading.Event()
    resume = threading.Event()

    def capture() -> np.ndarray:
        started.set()
        assert resume.wait(5)
        return np.zeros((8, 8, 3), dtype=np.uint8)

    run = faults.begin_run('late', screenshot_provider=capture)
    directory = faults.get_run_temp_dir(run)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(faults.record_fault, '中途失败', run_id=run)
        try:
            assert started.wait(5)
            faults.end_run(run, 'success')
        finally:
            resume.set()
        assert pending.result(timeout=5)
    assert directory is not None and not directory.exists()
    assert not list(tmp_path.rglob('*.zip'))
