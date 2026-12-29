"""应用级故障记录（fault_records）恢复、隔离与归档验收测试。

锁定的行为：
- 真实 Application 执行入口：节点报错后恢复成功，故障记录不被成功撤销，
  归档含首条 DEBUG 起的完整序列、异常栈与现场截图；
- 采集前不按展示级别过滤：测试进程展示级别锁在警告，DEBUG 仍进归档；
- 并发运行与迟到回调：两个运行不串包，运行结束后的迟到线程日志不再入账；
- 无运行归属的错误单列为系统错误，不带截图、不混入应用包；
- 连续错误各自留证，同一次异常经日志入口与显式入口只登记一条；
- 打包失败状态可见、材料保留，恢复 IO 后 retry_fault 可重试成功。

导出目录（.log/faults）经 os_utils.set_work_dir 隔离到 tmp_path，
任何用例都不写真实的 .log/；失败注入按 monkeypatch IO 边界（os.replace），
不依赖生产专用钩子。
"""
from __future__ import annotations

import json
import os
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from test.conftest import TestContext
from test.harness.fixture_controller import (
    enter_running_state,
    reset_running_state,
)

from one_dragon.base.debug import fault_records
from one_dragon.base.operation.application_base import Application
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import os_utils
from one_dragon.utils.log_utils import log
from one_dragon.utils.thread_utils import RunContextExecutor


def _wait_background_settled(timeout: float = 30.0) -> None:
    """等发布与临时材料清理完成后再还原测试目录。"""
    fault_records.wait_for_all_faults(timeout=timeout)
    # 清理线程收敛的判据：本用例登记的 run 已从台账消失（清理完成的标志）
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with fault_records._lock:  # noqa: SLF001
            if not fault_records._runs:  # noqa: SLF001
                break
        time.sleep(0.05)


@pytest.fixture
def fault_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把故障根目录隔离到 tmp_path，收尾等后台任务落定并清空模块级状态。

    fault_records 是进程级单例：_runs/_faults 跨用例共享，setup 与 teardown
    都清空一次——teardown 兜住正常收尾，setup 兜住上一个用例失败在中途
    （如断言炸在 end_run 之前）留下的泄漏，避免后续用例的
    `current_run_id() is None` 前置被污染。work_dir 经 monkeypatch 改
    os_utils._work_dir，还原发生在 fixture teardown 链的最后一步，
    晚于上面的清台账与后台收敛。
    """
    monkeypatch.setattr(os_utils, '_work_dir', Path(tmp_path).resolve())
    with fault_records._lock:  # noqa: SLF001 - 主线程上下文与台账一并复位，防跨用例泄漏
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


class RecoveryApp(Application):
    """第一轮触发异常，第二轮按用例返回应用最终结果。"""

    fail_after_retry: bool = False

    def __init__(self, ctx: TestContext) -> None:
        self._recovered: bool = False
        Application.__init__(
            self,
            ctx,
            app_id='fault_test_recovery',
            node_max_retry_times=1,
            op_name='故障恢复验收应用',
            need_check_game_win=False,
            use_factory_run_record=False,
        )

    @operation_node(name='出错后恢复', is_start_node=True, node_max_retry_times=1)
    def fail_then_recover(self) -> OperationRoundResult:
        if not self._recovered:
            self._recovered = True
            log.debug('恢复应用 观察 第一轮画面异常 password=hunter2')
            raise RuntimeError('节点首次执行异常')
        log.debug('恢复应用 观察 第二轮画面正常')
        if self.fail_after_retry:
            return self.round_fail('未完成')
        return self.round_success('已恢复')


def _open_archive(record: fault_records.FaultRecord) -> zipfile.ZipFile:
    path = Path(record.archive_path)
    assert path.is_file(), f'归档文件不存在: {record.archive_path}'
    return zipfile.ZipFile(path)


def _seq_of(log_text: str, needle: str) -> int:
    """取包含 needle 的那一行的序号（形如 [000012]），找不到返回 -1。"""
    for line in log_text.splitlines():
        if needle in line and line.startswith('['):
            return int(line[1:7])
    return -1


def _faults_of(all_records: list[fault_records.FaultRecord], run_id: str) -> list[fault_records.FaultRecord]:
    """按 run_id 过滤，避免断言被同进程其他测试文件的遗留记录污染。"""
    return [f for f in all_records if f.run_id == run_id]


# --------------------------------------------------------------------------- #
# 1. 真实 Application：报错后恢复成功
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize('fail_after_retry', [False, True])
def test_application_recovers_after_error(fail_after_retry: bool, test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
                                          fault_dirs: Path) -> None:
    """真实执行入口 + log.debug/error：错误留证、仅最终失败归档、ZIP 内容完整脱敏。

    测试进程的框架展示日志级别锁在警告（外层 conftest），本用例不改动任何
    展示配置：若展示级别能挡住采集，DEBUG 序列断言当场失败。
    """
    error_screen = np.zeros((16, 24, 3), dtype=np.uint8)
    error_screen[..., 0] = 123  # R
    error_screen[..., 2] = 77  # B
    # MockController 未实现 get_screenshot（基类返回 None），provider 会因
    # 「现场截图不可用」让归档缺帧；替换成合成帧后才能核对像素进包。
    monkeypatch.setattr(test_context.controller, 'get_screenshot',
                        lambda independent: error_screen.copy(), raising=False)

    app = RecoveryApp(test_context)
    app.fail_after_retry = fail_after_retry
    enter_running_state(test_context)
    try:
        result = app.execute()
    finally:
        reset_running_state(test_context, app)

    assert result.success != fail_after_retry

    fault_records.wait_for_all_faults(timeout=30)
    mine = [f for f in fault_records.list_faults() if f.app_id == 'fault_test_recovery']
    if not fail_after_retry:
        assert not mine and not list(fault_dirs.rglob("*.zip"))
        return
    assert len(mine) == 1, f'期望恰好一条故障，实际 {len(mine)}'
    record = mine[0]
    assert record.app_name == '故障恢复验收应用'
    assert record.run_result == 'fail'
    assert record.node == '出错后恢复'  # 框架经 extra.fault_node 传递
    assert record.is_plugin is False
    rec = fault_records.wait_for_fault(record.fault_id, timeout=30)
    assert rec.state == 'ready', f'归档状态异常: {rec.state}'

    with _open_archive(rec) as zf:
        names = set(zf.namelist())
        for required in ('summary.json', 'app_log.txt', 'exception.txt', 'frames.json',
                         'images/error.png'):
            assert required in names

        log_text = zf.read('app_log.txt').decode('utf-8')
        debug_seq = _seq_of(log_text, '第一轮画面异常')
        error_seq = _seq_of(log_text, '节点 出错后恢复 执行出错')
        # DEBUG 在异常 ERROR 之前进入同一条序列（序号从 1 起，展示级别不筛采集）
        assert 0 < debug_seq < error_seq, f'DEBUG→ERROR 序列不符: {log_text[:300]!r}'
        # 错误序号定位现场，运行结束时日志还应包含恢复后的结果
        summary = zf.read('summary.json').decode('utf-8')
        data = json.loads(summary)
        assert data['errors'][0]['log_seq'] == error_seq < data['log_cutoff_seq']
        assert data['run_result'] == 'fail'
        assert '第二轮画面正常' in log_text
        exception_text = zf.read('exception.txt').decode('utf-8')
        assert '节点首次执行异常' in exception_text
        assert 'Traceback' in exception_text
        # 凭据在采集源脱敏
        assert 'hunter2' not in log_text
        assert 'password=***' in log_text
        assert 'hunter2' not in summary

        # 现场截图像素与 provider 返回值一致（编码按 RGB→BGR 口径）
        png_bytes = zf.read('images/error.png')
        decoded = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert decoded is not None and decoded.shape == error_screen.shape
        expected_bgr = cv2.cvtColor(error_screen, cv2.COLOR_RGB2BGR)
        assert np.array_equal(decoded, expected_bgr)


# --------------------------------------------------------------------------- #
# 2. 并发隔离与迟到回调
# --------------------------------------------------------------------------- #


def test_concurrent_runs_do_not_mix(fault_dirs: Path) -> None:
    """两个应用在各自工作线程里并发登记故障：归档各含各的日志，互不串包。

    屏障保证两个运行在时间上真正重叠（各自 begin 后未 end 时另一个也在跑）；
    RunContextExecutor 按提交时刻复制上下文，日志归属只认 ContextVar。
    """
    barrier = threading.Barrier(2, timeout=10)

    def make_fault(tag: str) -> tuple[str, str]:
        run_id = fault_records.begin_run(app_id=f'app_{tag}', app_name=f'应用{tag}')
        log.debug(f'运行{tag} 观察 本运行特有日志')
        barrier.wait()  # 双方都完成 begin + 日志写入后同时放行
        fid = fault_records.record_fault(reason=f'运行{tag} 出错')
        fault_records.end_run(run_id, 'fail')
        return run_id, fid

    executors = [RunContextExecutor(max_workers=1, thread_name_prefix=f'od_test_fault_{t}')
                 for t in ('a', 'b')]
    try:
        fa = executors[0].submit(make_fault, 'A')
        fb = executors[1].submit(make_fault, 'B')
        _, id_a = fa.result(10)
        _, id_b = fb.result(10)
    finally:
        for ex in executors:
            ex.shutdown(wait=False)

    rec_a = fault_records.wait_for_fault(id_a, timeout=30)
    rec_b = fault_records.wait_for_fault(id_b, timeout=30)
    assert rec_a.app_id == 'app_A' and rec_b.app_id == 'app_B'
    with _open_archive(rec_a) as zf:
        log_a = zf.read('app_log.txt').decode('utf-8')
    with _open_archive(rec_b) as zf:
        log_b = zf.read('app_log.txt').decode('utf-8')
    assert '运行A 观察' in log_a and '运行B 观察' not in log_a
    assert '运行B 观察' in log_b and '运行A 观察' not in log_b


def test_late_thread_log_after_run_end(fault_dirs: Path) -> None:
    """线程提交时绑定了运行，实际执行发生在 end_run 之后：不得入账、不得新增故障。

    这是「迟到回调不串入下一应用」的核心场景：ContextVar 复制的是提交时的
    run_id，运行已 finished / 已清理时，日志采集与显式登记都必须静默丢弃。
    """
    assert fault_records.current_run_id() is None
    run_id = fault_records.begin_run(app_id='app_late')
    fid = fault_records.record_fault(reason='运行中登记的故障')

    entered = threading.Event()
    gate = threading.Event()

    def late_task() -> tuple[str | None, str]:
        bound = fault_records.current_run_id()
        entered.set()
        gate.wait(10)  # 卡在 end_run 之后
        log.error('迟到线程的错误日志')
        return bound, fault_records.record_fault(reason='迟到的显式故障')

    executor = RunContextExecutor(max_workers=1, thread_name_prefix='od_test_late')
    try:
        submitted = executor.submit(late_task)
        assert entered.wait(10), '工作线程应已进入任务'
        fault_records.end_run(run_id, 'fail')
        gate.set()
        bound, explicit_fid = submitted.result(10)
    finally:
        gate.set()
        executor.shutdown(wait=True)

    assert bound == run_id, '提交时应已复制运行上下文'
    assert explicit_fid == '', '结束后的显式登记不应找到归属运行'
    rec = fault_records.wait_for_fault(fid, timeout=30)
    with _open_archive(rec) as zf:
        log_text = zf.read('app_log.txt').decode('utf-8')
    assert '迟到' not in log_text
    # 迟到错误日志不得产生归属本 run 的新故障
    final = fault_records.wait_for_all_faults(timeout=20)
    assert [f.fault_id for f in _faults_of(final, run_id)] == [fid]


# --------------------------------------------------------------------------- #
# 3. 无归属错误与连续错误
# --------------------------------------------------------------------------- #


def test_system_fault_without_run(fault_dirs: Path) -> None:
    """无运行上下文时登记的错误单列为系统故障：不冒充应用、不带截图。"""
    assert fault_records.current_run_id() is None
    fid = fault_records.record_fault(reason='启动阶段失败 token=abc123')
    assert fid
    rec = fault_records.wait_for_fault(fid, timeout=30)
    assert rec.run_id == ''
    assert rec.app_name == '系统'
    assert rec.run_result == 'fail'
    assert rec.state == 'ready'
    with _open_archive(rec) as zf:
        names = set(zf.namelist())
        assert not any(n.startswith('images/') for n in names)
        summary = zf.read('summary.json').decode('utf-8')
        assert '"complete": true' in summary
        assert '启动阶段失败' in summary and 'abc123' not in summary


def test_repeated_errors_keep_each_evidence(fault_dirs: Path) -> None:
    """同一运行内两次独立异常：共用一份完整日志；同一异常两个入口只留一条。"""
    run_id = fault_records.begin_run(app_id='app_multi')
    try:
        raise ValueError('第一次异常')
    except ValueError:
        log.error('节点 步骤一 执行出错', exc_info=True)
    fid_first = fault_records.current_fault_id()
    assert fid_first

    try:
        raise ValueError('同一异常')
    except ValueError:
        log.error('节点 步骤二 执行出错', exc_info=True)
        fid_log = fault_records.current_fault_id()
        # 显式入口在 except 块内调用，同异常对象去重
        fid_explicit = fault_records.record_fault('应用执行异常')
    assert fid_log != fid_first, '不同异常对象应各自留证'
    assert fid_explicit == fid_log, '同一次异常的日志入口与显式入口应合并为一条'

    assert not fault_records.get_fault(fid_first).archive_path
    assert not list(fault_dirs.rglob('*.zip'))
    log.debug('应用收尾完成')
    fault_records.end_run(run_id, 'fail')
    fault_records.end_run(run_id, 'success')
    first = fault_records.wait_for_fault(fid_first)
    second = fault_records.wait_for_fault(fid_log)
    assert first.archive_path == second.archive_path
    assert list(fault_dirs.rglob('*.zip')) == [Path(first.archive_path)]
    assert _faults_of(fault_records.list_faults(), run_id) == [first]
    with _open_archive(first) as zf:
        summary = json.loads(zf.read('summary.json'))
        assert [e['fault_id'] for e in summary['errors']] == [fid_first, fid_log]
        assert summary['run_result'] == 'fail'
        assert '应用收尾完成' in zf.read('app_log.txt').decode()
        traces = zf.read('exception.txt').decode()
        assert '第一次异常' in traces and '同一异常' in traces
    assert fault_records.FeedbackHistory().merge([]) == [first]


def test_no_fault_no_archive(fault_dirs: Path) -> None:
    run_id = fault_records.begin_run(app_id='clean')
    log.debug('正常完成')
    fault_records.end_run(run_id, 'success')
    assert not fault_records.wait_for_all_faults()
    assert not list(fault_dirs.rglob('*.zip'))


# --------------------------------------------------------------------------- #
# 4. 打包失败注入与重试（monkeypatch IO 边界）
# --------------------------------------------------------------------------- #


def test_pack_failure_then_retry(fault_dirs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """发布归档的 os.replace 抛错 → state=failed 且材料保留；恢复后 retry_fault 成功。

    在 end_run 之前注入发布失败，验证整次运行使用原始现场重试。
    """
    real_replace = os.replace

    def boom(*args: Any, **kwargs: Any) -> None:
        raise OSError('模拟磁盘写失败')

    scene = np.full((8, 8, 3), 42, dtype=np.uint8)
    run_id = fault_records.begin_run(app_id='app_retry', screenshot_provider=lambda: scene)
    monkeypatch.setattr(os, 'replace', boom)
    fid = fault_records.record_fault(reason='需要重试打包')
    fault_records.end_run(run_id, 'fail')

    rec = fault_records.wait_for_fault(fid, timeout=30)
    monkeypatch.setattr(os, 'replace', real_replace)
    assert rec.state == 'failed'
    assert rec.archive_path == ''
    material = fault_records.get_fault_material_dir(fid)
    assert material is not None and material.is_dir(), '失败后应保留可重试材料'
    assert (material / 'pack_error.txt').is_file()
    assert '模拟磁盘写失败' in (material / 'pack_error.txt').read_text(encoding='utf-8')

    assert not list(material.rglob('*.png'))
    scene.fill(0)
    assert fault_records.retry_fault(fid) is True
    rec2 = fault_records.wait_for_fault(fid, timeout=30)
    assert rec2.state == 'ready'
    with _open_archive(rec2) as zf:
        assert 'app_log.txt' in zf.namelist()

        pixels = cv2.imdecode(np.frombuffer(zf.read('images/error.png'), dtype=np.uint8), cv2.IMREAD_COLOR)
        assert (pixels == 42).all()
    assert not material.exists()
    assert not list(fault_dirs.rglob('*.png'))

    # 已成功的记录不允许再重试（快照已释放）
    assert fault_records.retry_fault(fid) is False


# --------------------------------------------------------------------------- #
# 5. 运行边界守卫
# --------------------------------------------------------------------------- #


def test_fault_screen_provider_called_once(fault_dirs: Path) -> None:
    """现场截图按 begin_run 注入的 provider 取，每次故障恰好调用一次。"""
    calls: list[int] = []

    def provider() -> Any:
        calls.append(1)
        return np.zeros((4, 4, 3), dtype=np.uint8)

    run_id = fault_records.begin_run(app_id='app_provider', screenshot_provider=provider)
    fid = fault_records.record_fault('provider 故障')
    fault_records.end_run(run_id, 'fail')
    rec = fault_records.wait_for_fault(fid, timeout=30)
    assert calls == [1], '每次故障只取一次现场截图'
    assert rec.state == 'ready'
    with _open_archive(rec) as zf:
        assert 'images/error.png' in zf.namelist()


def test_fault_without_provider_has_no_images(fault_dirs: Path) -> None:
    """运行不带 provider 时归档仍完整，只是没有截图条目。"""
    run_id = fault_records.begin_run(app_id='app_no_provider')
    fid = fault_records.record_fault('无 provider 故障')
    fault_records.end_run(run_id, 'fail')
    rec = fault_records.wait_for_fault(fid, timeout=30)
    assert rec.state == 'ready'
    with _open_archive(rec) as zf:
        assert not any(n.startswith('images/') for n in zf.namelist())


def test_end_run_rejects_non_final_result(fault_dirs: Path) -> None:
    """end_run 只接受终态；invalid 值抛错且不改变运行状态。"""
    run_id = fault_records.begin_run(app_id='app_guard')
    with pytest.raises(ValueError):
        fault_records.end_run(run_id, 'running')
    fault_records.end_run(run_id, 'stopped')
    assert not any(f.run_id == run_id for f in fault_records.list_faults())


@pytest.mark.parametrize('parameter', ['corpsecret', 'access_token'])
def test_http_error_archive_masks_wecom_credentials(fault_dirs: Path, parameter: str) -> None:
    from requests import HTTPError

    run = fault_records.begin_run('wecom')
    try:
        url = f'https://example.invalid/api?agent=1&{parameter}=private-test-value'
        raise HTTPError(f'503 Server Error for url: {url}')
    except HTTPError:
        log.exception('企业微信请求失败')
    finally:
        fault_records.end_run(run, 'fail')
    record, = _faults_of(fault_records.wait_for_all_faults(), run)
    with _open_archive(record) as archive:
        for name in ('app_log.txt', 'exception.txt', 'summary.json'):
            text = archive.read(name).decode()
            assert 'private-test-value' not in text
            if name != 'summary.json':
                assert '503 Server Error' in text and f'{parameter}=***' in text
