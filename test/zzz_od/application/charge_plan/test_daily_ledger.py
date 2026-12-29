"""每日补电记录的异常读写只在临时实例内复现。"""
import builtins
import io
import os
from pathlib import Path

import pytest
import yaml

from one_dragon.base.config.yaml_operator import invalidate_cache
from one_dragon.base.operation.application_run_record import AppRunRecord
from one_dragon.utils import os_utils
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import DailyCharge


@pytest.fixture
def ledger_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def under_test(*parts: str) -> str:
        folder = tmp_path.joinpath(*parts)
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    monkeypatch.setattr(os_utils, 'get_path_under_work_dir', under_test)
    return tmp_path


def _open(instance: int = 1) -> ChargePlanRunRecord:
    record = ChargePlanRunRecord(instance, game_refresh_hour_offset=4)
    record.daily_dt = record.get_current_dt()
    record.daily_left = 60
    record.daily_charge = DailyCharge.plan((7, 53, 1), 20)
    return record


def _restart(path: Path) -> ChargePlanRunRecord:
    invalidate_cache(str(path))
    record = _open()
    record.check_and_update_status()
    record.update_status(AppRunRecord.STATUS_RUNNING)
    return record


def _pending() -> Path:
    record = _open()
    assert record.begin_daily_restore(1)
    path = Path(record.file_path)
    assert yaml.safe_load(path.read_bytes())['daily_restore']['expected'] == [20, 40, 1]
    return path


def test_one_failed_read_cannot_reset_an_unsettled_restore(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _pending()
    failed = False
    normal = builtins.open

    def unavailable(name, mode='r', *args, **kwargs):
        nonlocal failed
        if not failed and 'r' in mode and Path(name) == path:
            failed = True
            raise PermissionError('账本暂不可读')
        return normal(name, mode, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(builtins, 'open', unavailable)
        guard.setattr(io, 'open', unavailable)
        restarted = _restart(path)
    assert failed
    assert not restarted.can_plan_daily_charge(1)
    assert not restarted.begin_daily_restore(1)
    assert yaml.safe_load(path.read_bytes())['daily_restore']['expected'] == [20, 40, 1]
    assert restarted.verify_daily_restore((20, 40, 1))
    assert not _open().can_plan_daily_charge(1)


@pytest.mark.parametrize('damage', ['syntax', 'empty', 'list', 'cut', 'no-receipt', 'wrong-balance'])
def test_damaged_record_recovers_only_after_valid_read(ledger_dir: Path, damage: str) -> None:
    path = _pending()
    saved = path.read_bytes()
    data = yaml.safe_load(saved)
    if damage == 'syntax':
        partial = saved + b'partial: ['
    elif damage == 'empty':
        partial = b''
    elif damage == 'list':
        partial = b'[]'
    else:
        if damage == 'cut':
            data['daily_restore'].pop('expected')
        elif damage == 'no-receipt':
            data.pop('daily_restore')
        else:
            data['daily_restore']['expected'][0] += 1
        partial = yaml.safe_dump(data).encode()
    path.write_bytes(partial)
    restarted = _restart(path)
    assert not restarted.can_plan_daily_charge(1)
    assert not restarted.begin_daily_restore(1)
    assert not restarted.verify_daily_restore((20, 40, 1))
    assert path.read_bytes() == partial
    path.write_bytes(saved)
    assert not restarted.can_plan_daily_charge(1)
    assert restarted.verify_daily_restore((20, 40, 1))
    restarted.daily_left = 40
    assert restarted.can_plan_daily_charge(1)


def test_old_status_and_unrelated_fields_do_not_invalidate_daily(ledger_dir: Path) -> None:
    record = _open()
    path = Path(record.file_path)
    assert not path.exists() and record.can_plan_daily_charge(1)
    path.write_text('run_status: 0\nother: old\n', encoding='utf-8')
    assert _restart(path).begin_daily_restore(1)
    data = yaml.safe_load(path.read_bytes())
    assert data['other'] == 'old'
    data['other'] = 'new'
    path.write_text(yaml.safe_dump(data), encoding='utf-8')
    fresh = _restart(path)
    assert fresh.verify_daily_restore((20, 40, 1))
    assert yaml.safe_load(path.read_bytes())['other'] == 'new'


def test_broken_charge_file_does_not_block_other_instance_or_free_task(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _pending()
    damaged = path.read_bytes() + b'\nunreadable: ['
    path.write_bytes(damaged)
    monkeypatch.setattr(ChargePlanRunRecord, 'get_current_dt', lambda self: '20990101')
    record = _restart(path)
    assert not record.can_plan_daily_charge(1)
    assert not record.can_plan_daily_charge(2)
    assert _open(2).can_plan_daily_charge(2)
    free = AppRunRecord('engagement_reward', instance_idx=1, game_refresh_hour_offset=4)
    free.update_status(AppRunRecord.STATUS_SUCCESS)
    assert AppRunRecord('engagement_reward', instance_idx=1).is_done
    assert path.read_bytes() == damaged


def test_deploy_loss_never_reopens_the_same_progress(ledger_dir: Path) -> None:
    record = _open()
    record.daily_resources = (40, 0, 1)
    record.daily_cost = 20
    record.begin_daily_deploy()
    path = Path(record.file_path)
    original = path.read_bytes()
    data = yaml.safe_load(original)
    data.pop('daily_deploy')
    partial = yaml.safe_dump(data).encode()
    path.write_bytes(partial)
    restarted = _restart(path)
    assert not restarted.accepts_daily_progress(60)
    assert not restarted.can_plan_daily_charge(1)
    assert path.read_bytes() == partial
    path.write_bytes(original)
    assert not restarted.accepts_daily_progress(60)
    assert restarted.accepts_daily_progress(40)


def test_failed_replace_preserves_last_receipt_and_does_not_authorize(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _open()
    record.check_and_update_status()
    file = Path(record.file_path)
    initial = file.read_bytes()

    def unavailable(*args, **kwargs):
        raise PermissionError('无法提交')

    with monkeypatch.context() as guard:
        guard.setattr(os, 'replace', unavailable)
        assert not record.begin_daily_restore(1)
        assert file.read_bytes() == initial
    assert record.begin_daily_restore(1)
    assert not _restart(file).can_plan_daily_charge(1)


@pytest.mark.parametrize('legacy', [{}, {'run_status': 0}])
def test_initial_and_legacy_status_can_still_start(ledger_dir: Path, legacy: dict) -> None:
    path = Path(_open().file_path)
    path.write_text(yaml.safe_dump(legacy), encoding='utf-8')
    assert _restart(path).begin_daily_restore(1)
    assert not _restart(path).begin_daily_restore(1)


@pytest.mark.parametrize('bad', [False, True])
def test_old_pending_receipt_is_read_without_reauthorizing(ledger_dir: Path, bad: bool) -> None:
    record = _open()
    path = Path(record.file_path)
    receipt = {'dt': record.daily_dt, 'left': 60}
    if not bad:
        receipt['expected'] = [20, 40, 1]
    old = yaml.safe_dump({'daily_restore': receipt}).encode()
    path.write_bytes(old)
    restarted = _restart(path)
    assert not restarted.begin_daily_restore(1)
    if bad:
        assert not restarted.verify_daily_restore((20, 40, 1))
        assert path.read_bytes() == old
    else:
        assert restarted.verify_daily_restore((20, 40, 1))
        assert not _restart(path).begin_daily_restore(1)


def test_parseable_prefix_cannot_hide_a_lost_receipt(ledger_dir: Path) -> None:
    record = _open()
    record.update_status(AppRunRecord.STATUS_RUNNING)
    assert record.begin_daily_restore(1)
    path = Path(record.file_path)
    partial, key, _ = path.read_bytes().partition(b'daily_restore:')
    assert key and yaml.safe_load(partial)['run_status'] == AppRunRecord.STATUS_RUNNING
    path.write_bytes(partial)
    assert not _restart(path).begin_daily_restore(1)
    assert path.read_bytes() == partial


def test_wrong_instance_does_not_settle_a_copied_receipt(ledger_dir: Path) -> None:
    original = _pending().read_bytes()
    other = _open(2)
    path = Path(other.file_path)
    path.write_bytes(original)
    other = _open(2)
    other.check_and_update_status()
    assert not other.verify_daily_restore((20, 40, 1))
    assert path.read_bytes() == original
    assert _open(1).verify_daily_restore((20, 40, 1))


def test_disappearance_after_observation_is_not_initialization(ledger_dir: Path) -> None:
    path = _pending()
    current = _open()
    saved = path.read_bytes()
    path.unlink()
    current.check_and_update_status()
    assert not path.exists()
    assert not current.verify_daily_restore((20, 40, 1))
    path.write_bytes(saved)
    assert current.verify_daily_restore((20, 40, 1))


def test_new_done_status_invalidates_a_previously_open_order(ledger_dir: Path) -> None:
    earlier, current = _open(), _open()
    current.update('daily_charge_done_dt', current.daily_dt)
    assert not earlier.accepts_daily_progress(60)
    assert not earlier.begin_daily_restore(1)
    assert earlier.accepts_daily_progress(0)


def test_previously_open_instance_cannot_accept_another_writers_identical_receipt(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    winner, stale = _open(), _open()
    can_plan = stale.can_plan_daily_charge

    def interleave(instance: int) -> bool:
        assert can_plan(instance)
        assert winner.begin_daily_restore(1)
        return True

    monkeypatch.setattr(stale, 'can_plan_daily_charge', interleave)
    assert not stale.begin_daily_restore(1)
    assert not _open().begin_daily_restore(1)


@pytest.mark.parametrize('last', ['daily_restore', 'daily_deploy'])
@pytest.mark.parametrize('legacy', [False, True])
def test_short_first_read_does_not_drop_the_second_receipt(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch, last: str, legacy: bool,
) -> None:
    record = _open()
    record.update_status(AppRunRecord.STATUS_RUNNING)
    record.daily_resources, record.daily_cost = (20, 40, 1), 20
    if last == 'daily_restore':
        record.begin_daily_deploy()
        record.daily_left = 40
        record.verify_daily_deploy((0, 40, 1))
        record.daily_charge = DailyCharge.plan((0, 40, 1), 20)
        assert record.begin_daily_restore(1)
    else:
        assert record.begin_daily_restore(1)
        assert record.verify_daily_restore((20, 40, 1))
        record.begin_daily_deploy()
    path = Path(record.file_path)
    original = yaml.safe_load(path.read_bytes())
    if legacy:
        original.pop('daily_digest', None)
        path.write_text(yaml.safe_dump(original, sort_keys=False), encoding='utf-8')
    prefix, marker, _ = path.read_bytes().partition(f'{last}:'.encode())
    assert marker and last not in yaml.safe_load(prefix)
    opened, normal = False, builtins.open

    def interrupted(name, mode='r', *args, **kwargs):
        nonlocal opened
        if not opened and 'r' in mode and Path(name) == path:
            opened = True
            return io.BytesIO(prefix) if 'b' in mode else io.StringIO(prefix.decode())
        return normal(name, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, 'open', interrupted)
        restarted = _restart(path)
    assert opened
    for key in ('daily_restore', 'daily_deploy'):
        assert yaml.safe_load(path.read_bytes())[key] == original[key]
    restarted.daily_left = record.daily_left
    assert not restarted.can_plan_daily_charge(1)
    if last == 'daily_deploy':
        assert not restarted.accepts_daily_progress(60)


@pytest.mark.parametrize('restore', [True, False])
def test_reentrant_write_only_holds_the_same_instance(
    ledger_dir: Path, monkeypatch: pytest.MonkeyPatch, restore: bool,
) -> None:
    first, repeated, other = _open(), _open(), _open(2)
    first.update_status(AppRunRecord.STATUS_RUNNING)
    attempts = []
    sync = os.fsync

    def begin(record: ChargePlanRunRecord) -> bool:
        if restore:
            return record.begin_daily_restore(record.instance_idx)
        record.daily_resources, record.daily_cost = (20, 40, 1), 20
        return record.begin_daily_deploy()

    def during_write(fd: int) -> None:
        sync(fd)
        monkeypatch.setattr(os, 'fsync', sync)
        attempts.extend([begin(repeated), begin(other)])

    monkeypatch.setattr(os, 'fsync', during_write)
    accepted = begin(first)
    assert len(attempts) == 2 and attempts[1]
    assert accepted != attempts[0]
    assert not begin(_open())
