"""故障归档保留上限验收测试。

锁定的行为：
- 同一应用只保留最近 3 个错误压缩包，生成第 4 份时清理最旧包；
- 不同应用分别计算上限，互不删除对方的压缩包；
- 历史列表读取遗留的超额压缩包时同样按应用裁剪到 3 份。

导出目录（.log/faults）经 os_utils._work_dir 隔离到 tmp_path，不写真实目录。
"""
from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

import pytest

from one_dragon.base.debug import fault_records
from one_dragon.utils import os_utils


def _wait_background_settled(timeout: float = 30.0) -> None:
    """等发布与临时材料清理完成后再还原测试目录。"""
    fault_records.wait_for_all_faults(timeout=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with fault_records._lock:  # noqa: SLF001
            if not fault_records._runs:  # noqa: SLF001
                break
        time.sleep(0.05)


@pytest.fixture
def fault_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离故障目录，并在前后清空进程级台账与上下文。"""
    monkeypatch.setattr(os_utils, '_work_dir', Path(tmp_path).resolve())
    with fault_records._lock:  # noqa: SLF001
        fault_records._runs.clear()  # noqa: SLF001
        fault_records._faults.clear()  # noqa: SLF001
        fault_records._fault_order.clear()  # noqa: SLF001
        fault_records._snapshots.clear()  # noqa: SLF001
        fault_records._pack_futures.clear()  # noqa: SLF001
        fault_records._run_tokens.clear()  # noqa: SLF001
    fault_records._context_run_id.set(None)  # noqa: SLF001
    fault_records._last_fault.set(None)  # noqa: SLF001
    yield tmp_path
    _wait_background_settled()
    with fault_records._lock:  # noqa: SLF001
        fault_records._runs.clear()  # noqa: SLF001
        fault_records._faults.clear()  # noqa: SLF001
        fault_records._fault_order.clear()  # noqa: SLF001
        fault_records._snapshots.clear()  # noqa: SLF001
        fault_records._pack_futures.clear()  # noqa: SLF001
        fault_records._run_tokens.clear()  # noqa: SLF001
    fault_records._context_run_id.set(None)  # noqa: SLF001
    fault_records._last_fault.set(None)  # noqa: SLF001


def _fail_run(app_id: str, reason: str) -> Path:
    run_id = fault_records.begin_run(app_id=app_id, app_name=app_id)
    fault_id = fault_records.record_fault(reason=reason, node='验收节点', run_id=run_id)
    fault_records.end_run(run_id, 'fail')
    record = fault_records.wait_for_fault(fault_id, timeout=30)
    assert record.archive_path
    return Path(record.archive_path)


def _archive_dir(root: Path) -> Path:
    return root / '.log' / 'faults' / 'archives'


def test_keep_latest_three_archives_per_app(fault_dirs: Path) -> None:
    """同一应用超出 3 份时清理最旧包，另一个应用不受影响。"""
    paths_a = [_fail_run('app_a', f'a-{i}') for i in range(4)]
    paths_b = [_fail_run('app_b', f'b-{i}') for i in range(2)]

    files = sorted(_archive_dir(fault_dirs).glob('*.zip'))
    kept_a = {path for path in files if '_app_a_' in path.name}
    kept_b = {path for path in files if '_app_b_' in path.name}
    assert len(kept_a) == 3
    assert paths_a[0] not in kept_a
    assert kept_a == set(paths_a[1:])
    assert kept_b == set(paths_b)

    history = fault_records.FeedbackHistory().merge([])
    records_a = [record for record in history if record.app_id == 'app_a']
    assert {record.archive_path for record in records_a} == {str(path) for path in paths_a[1:]}
    assert len(history) == 5


def test_history_prunes_legacy_archives_per_app(fault_dirs: Path) -> None:
    """历史列表遇到遗留的超额压缩包时，按应用裁剪到最新 3 份。"""
    base = _fail_run('app_a', 'seed')
    with zipfile.ZipFile(base) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    base_summary = json.loads(entries['summary.json'])

    for index in range(1, 5):
        summary = json.loads(json.dumps(base_summary))
        summary['fault']['fault_id'] = f'legacy_{index:02d}'
        summary['fault']['occurred_at'] = f'2000-01-01T00:00:0{index}+00:00'
        target = _archive_dir(fault_dirs) / f'legacy_{index:02d}.zip'
        with zipfile.ZipFile(target, 'w') as archive:
            for name, data in entries.items():
                payload = json.dumps(summary).encode('utf-8') if name == 'summary.json' else data
                archive.writestr(name, payload)

    history = fault_records.FeedbackHistory().merge([])
    kept = sorted(path.name for path in _archive_dir(fault_dirs).glob('*.zip'))
    assert len(kept) == 3
    assert base.name in kept
    assert [name for name in kept if name.startswith('legacy_')] == ['legacy_03.zip', 'legacy_04.zip']
    assert sorted(record.fault_id for record in history) == sorted([
        base_summary['fault']['fault_id'],
        'legacy_03',
        'legacy_04',
    ])
