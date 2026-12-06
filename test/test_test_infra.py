"""测试基建自己的测试。

每条锁的是一个「写错了不报错、只悄悄改变行为」的约定，所以断言的都是行为，不是实现细节。

放测试仓 test/ 根下：它测的是基建本身，没有对应的 src 文件，不按镜像规则放。
"""

import asyncio
import logging
import os
import socket
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import requests

import one_dragon.base.operation.operation as operation_module
from one_dragon.base.matcher.match_result import MatchResultList
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.utils import debug_utils
from test import conftest
from test.conftest import MockController, TestContext
from test.harness.fixture_controller import fast_sleep

_LOGGER_NAME = 'OneDragon'
_HANDLER_OWNER_ATTR = '_one_dragon_logger_owner'


def _one_element(text: str = 'x', x: int = 10) -> OcrMatchResult:
    return OcrMatchResult(1, x, 20, 30, 40, data=text)


def _same_image() -> Any:
    return np.zeros((4, 4, 3), dtype=np.uint8)


class _FakeParam:
    """假识别器的参数对象。模型路径指向不存在的位置，走「模型文件缺失」的分支。"""

    det_model_dir: str = 'Z:/__no_such_dir__/det.onnx'
    rec_model_dir: str = 'Z:/__no_such_dir__/rec.onnx'


class _FakeMatcher:
    """假识别器：三个入口都固定返回同一个结果，并记下被调了几次。"""

    def __init__(self) -> None:
        self._ocr_param = _FakeParam()
        self.run_ocr_calls: int = 0
        self.ocr_calls: int = 0

    def is_use_gpu(self) -> bool:
        return False

    def run_ocr(self, image: Any, threshold: float | None = 0,
                merge_line_distance: float = -1) -> dict[str, MatchResultList]:
        self.run_ocr_calls += 1
        result = MatchResultList(only_best=False)
        result.arr = [_one_element()]
        result.max = result.arr[0]
        return {'text': result}

    def ocr(self, image: Any, threshold: float = 0,
            merge_line_distance: float = -1) -> list[OcrMatchResult]:
        self.ocr_calls += 1
        return [_one_element()]


class _FakeService:
    """假识别服务：get_ocr_result_list 固定返回一个结果元素，并记下被调了几次。"""

    def __init__(self, matcher: _FakeMatcher | None = None) -> None:
        self.ocr_matcher: _FakeMatcher = matcher if matcher is not None else _FakeMatcher()
        self.get_calls: int = 0

    def get_ocr_result_list(
        self,
        image: Any,
        color_range: list[list[int]] | None = None,
        rect: Any = None,
        crop_first: bool = True,
        threshold: float = 0,
        merge_line_distance: float = -1,
    ) -> list[OcrMatchResult]:
        self.get_calls += 1
        return [_one_element()]


class _FakeItem:
    """假用例：只带收集钩子会用到的三个能力。args 是 requires_secrets 标记的参数，None 表示没有这个标记。"""

    def __init__(self, nodeid: str, args: tuple[str, ...] | None) -> None:
        self.nodeid: str = nodeid
        self._marker_args: tuple[str, ...] | None = args
        self.mark_names: list[str] = []

    def get_closest_marker(self, name: str) -> SimpleNamespace | None:
        if name == 'requires_secrets' and self._marker_args is not None:
            return SimpleNamespace(args=self._marker_args)
        return None

    def add_marker(self, mark: Any) -> None:
        self.mark_names.append(mark.name)


class _FakeConfig:
    """假配置：只带收集钩子会读的命令行参数，和一个记下被移出用例的钩子。"""

    def __init__(self, file_or_dir: list[str], markexpr: str = '') -> None:
        self.option = SimpleNamespace(file_or_dir=file_or_dir, markexpr=markexpr)
        self.deselected: list[Any] = []
        self.hook = SimpleNamespace(pytest_deselected=lambda items: self.deselected.extend(items))


class _OsWithEnviron:
    """os 模块的替身：环境变量换成给定的映射，其余属性透传真的 os。"""

    def __init__(self, environ: dict[str, str]) -> None:
        self.environ: dict[str, str] = environ

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)


def _assert_no_shared_log_file() -> None:
    """「不写共享日志文件」的判据：框架自己的文件处理器没挂上，也没有任何处理器往项目目录的 .log 下写。

    不按「日志器上有没有文件处理器」判。pytest 的日志插件会给不向上传递的日志器挂上它自己的处理器，
    其中一个文件处理器的输出是系统空设备，不是真实的文件。
    """
    log_dir = os.path.normcase(str(Path(__file__).resolve().parents[2] / '.log')) + os.sep
    for handler in logging.getLogger(_LOGGER_NAME).handlers:
        if getattr(handler, _HANDLER_OWNER_ATTR, None) == _LOGGER_NAME:
            assert not isinstance(handler, logging.FileHandler)
        # baseFilename 只有文件处理器有。
        file_path = getattr(handler, 'baseFilename', None)
        if file_path is not None:
            assert not os.path.normcase(os.path.abspath(file_path)).startswith(log_dir), file_path


def test_input_listener_not_started(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """约定：测试进程不启动全系统的鼠标键盘监听。

    先把监听器的 start 换成只做记录的函数，再调启动入口。约定哪天被写坏，钩子也不会真的挂上。
    """
    calls: list[str] = []
    monkeypatch.setattr(test_context.btn_listener, 'start', lambda: calls.append('start'))

    test_context._start_btn_listener()

    assert calls == []
    assert not test_context.btn_listener.keyboard_listener.running
    assert not test_context.btn_listener.mouse_listener.running


def test_telemetry_not_initialized(test_context: TestContext) -> None:
    """约定：测试进程不初始化遥测。"""
    assert test_context.telemetry.is_enabled() is False


def test_default_logging_writes_no_file_and_keeps_warning_level() -> None:
    """约定：默认不往共享日志文件写；警告和错误还能在屏幕上看到；降噪锁得住。"""
    if os.environ.get('ZZZ_TEST_LOG_FILE'):
        pytest.skip('设了 ZZZ_TEST_LOG_FILE 时日志走文件，这条约定不适用')

    _assert_no_shared_log_file()
    handlers = logging.getLogger(_LOGGER_NAME).handlers
    owned = [handler for handler in handlers
             if getattr(handler, _HANDLER_OWNER_ATTR, None) == _LOGGER_NAME]
    assert owned
    assert all(isinstance(handler, logging.StreamHandler) for handler in owned)
    assert all(handler.level == logging.WARNING for handler in owned)
    # 级别锁在处理器上：框架之后调 set_log_level 也改不掉。
    owned[0].setLevel(logging.DEBUG)
    assert owned[0].level == logging.WARNING


def test_external_network_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """约定：测试代码直接连外网会被拦下，同步和异步都算；回环地址放行；带 requires_secrets 标记的测试放行。"""
    reached: list[Any] = []

    def fake_connect(self: object, address: Any) -> str:
        reached.append(address)
        return 'connected'

    guarded = conftest._make_guarded_connect(fake_connect)
    sock = object()
    with pytest.raises(AssertionError):
        guarded(sock, ('8.8.8.8', 53))
    for address in (('127.0.0.1', 80), '::1', 'localhost'):
        assert guarded(sock, address) == 'connected'
    assert reached == [('127.0.0.1', 80), '::1', 'localhost']
    with monkeypatch.context() as allowed:
        allowed.setattr(conftest, '_NET_ALLOWED', True)
        assert guarded(sock, ('8.8.8.8', 53)) == 'connected'

    async_reached: list[Any] = []

    async def fake_sock_connect(self: object, sock: object, address: Any) -> str:
        async_reached.append(address)
        return 'connected'

    guarded_sock_connect = conftest._make_guarded_sock_connect(fake_sock_connect)
    loop = object()
    with pytest.raises(AssertionError):
        asyncio.run(guarded_sock_connect(loop, sock, ('8.8.8.8', 53)))
    assert async_reached == []
    assert asyncio.run(guarded_sock_connect(loop, sock, ('127.0.0.1', 80))) == 'connected'
    with monkeypatch.context() as allowed:
        allowed.setattr(conftest, '_NET_ALLOWED', True)
        assert asyncio.run(guarded_sock_connect(loop, sock, ('8.8.8.8', 53))) == 'connected'
    assert async_reached == [('127.0.0.1', 80), ('8.8.8.8', 53)]

    if os.environ.get('ZZZ_TEST_ALLOW_NET'):
        pytest.skip('设了 ZZZ_TEST_ALLOW_NET 时不拦外网，「夹具换掉了三个方法」这一段不适用')
    # 夹具确实换掉了三个方法。0.0.0.0 不在放行集合里；万一没拦住，系统会直接报地址不可用，不会有流量发出去。
    with socket.socket() as real_sock:
        with pytest.raises(AssertionError):
            real_sock.connect(('0.0.0.0', 1))
        with pytest.raises(AssertionError):
            real_sock.connect_ex(('0.0.0.0', 1))

    async def connect_via_new_loop() -> None:
        _, writer = await asyncio.open_connection('0.0.0.0', 1)
        writer.close()

    with pytest.raises(AssertionError):
        asyncio.run(connect_via_new_loop())


def test_debug_image_goes_to_tmp_dir(tmp_path: Path) -> None:
    """约定：调试截图写到 pytest 的临时目录，不写真实的 .debug/images/。"""
    image = np.zeros((10, 10, 3), dtype=np.uint8)

    file_name = debug_utils.save_debug_image(image, file_name='self_test')

    assert file_name == 'self_test'
    assert (tmp_path / 'debug_images' / 'self_test.png').is_file()


def test_service_ocr_memo_hits_and_returns_copies() -> None:
    """约定：识别服务这一层，同一张图只算一次；每次交出的都是副本；命中情况计数准确；缓存键是确定的。"""
    # 缓存键的第一段必须是确定的。它要是每次都变，进程内那一层照样命中，磁盘那一层却永远不命中，
    # 而且不报错，只是缓存文件越堆越多。
    assert conftest._ocr_code_fingerprint() == conftest._ocr_code_fingerprint()
    service = _FakeService()
    conftest._install_ocr_content_memo(service, cache_dir=None)
    assert conftest._cache_namespace(service.ocr_matcher) == conftest._cache_namespace(service.ocr_matcher)
    image = _same_image()
    before = dict(conftest._OCR_MEMO_STATS)

    first = service.get_ocr_result_list(image)
    second = service.get_ocr_result_list(image)

    assert service.get_calls == 1
    assert first[0] is not second[0]
    first[0].x = 999
    assert second[0].x == 10
    after = dict(conftest._OCR_MEMO_STATS)
    assert after['miss'] - before['miss'] == 1
    assert after['mem_hit'] - before['mem_hit'] == 1

    # 参数不同就是另一次查询。
    service.get_ocr_result_list(image, crop_first=False)
    assert service.get_calls == 2


def test_ocr_memo_disk_layer_round_trip(tmp_path: Path) -> None:
    """约定：识别结果的磁盘那一层换个进程也生效。换一套新的缓存包装、用同一个磁盘目录，同样的图不用再识别。"""
    image = _same_image()
    cache_dir = tmp_path / 'ocr_memo'
    cache_dir.mkdir()
    first_service = _FakeService()
    conftest._install_ocr_content_memo(first_service, cache_dir=cache_dir)
    first_service.get_ocr_result_list(image)
    assert len(list(cache_dir.glob('*.pkl'))) == 1

    # 新的一套包装，进程内那一层是空的，只能靠磁盘。
    second_service = _FakeService()
    conftest._install_ocr_content_memo(second_service, cache_dir=cache_dir)
    before = dict(conftest._OCR_MEMO_STATS)
    result = second_service.get_ocr_result_list(image)

    assert second_service.get_calls == 0
    assert result[0].x == 10
    after = dict(conftest._OCR_MEMO_STATS)
    assert after['disk_hit'] - before['disk_hit'] == 1


def test_run_ocr_memo_returns_copies() -> None:
    """约定：run_ocr 这一层命中时也交副本。

    业务代码会对这一层的结果原地加偏移。交同一个对象的话，第二次同内容的查询拿到的是加过偏移的坐标。
    """
    matcher = _FakeMatcher()
    conftest._install_ocr_content_memo(_FakeService(matcher), cache_dir=None)
    image = _same_image()

    first = matcher.run_ocr(image)
    second = matcher.run_ocr(image)

    assert matcher.run_ocr_calls == 1
    assert first is not second
    first_list = first['text']
    second_list = second['text']
    assert first_list is not second_list
    assert first_list.arr[0] is not second_list.arr[0]
    # max 指向的是新列表里的元素，不是旧元素。
    assert second_list.max is second_list.arr[0]
    first_list.arr[0].x = 999
    assert second_list.arr[0].x == 10

    # 不传图时不走缓存，直接调原函数。
    matcher.run_ocr(None)
    assert matcher.run_ocr_calls == 2


def test_fast_sleep_skips_sleep_and_restores() -> None:
    """约定：跳过等待生效，退出后还原。"""
    real_time = operation_module.time

    started = time.perf_counter()
    with fast_sleep() as skipped:
        operation_module.time.sleep(0.5)
    elapsed = time.perf_counter() - started

    assert skipped == [0.5]
    assert elapsed < 0.1
    assert operation_module.time is real_time


def test_slow_mark_matches_suffix() -> None:
    """约定：慢速名单按节点路径的后缀匹配，长名字里含短名字的兄弟用例不被误标。"""
    assert conftest._match_slow('a/test_x.py::test_a', ['test_x.py::test_a']) is True
    assert conftest._match_slow('a/test_x.py::test_ab', ['test_x.py::test_a']) is False


def test_restore_shared_ctx_warns_and_restores() -> None:
    """约定：守卫属性被整个换掉时，还原函数警告并还原。"""
    original_controller = object()
    original_run_context = object()
    ctx = SimpleNamespace(controller=original_controller, run_context=original_run_context)
    before = conftest._snapshot_guarded(ctx)

    ctx.controller = object()
    del ctx.run_context
    with pytest.warns(UserWarning):
        restored = conftest._restore_shared_ctx(ctx, before)

    assert restored == ['run_context', 'controller']
    assert ctx.controller is original_controller
    assert ctx.run_context is original_run_context


def test_secret_skip_reasons() -> None:
    """约定：选入需要真实密钥的那组测试之后，没配密钥、密钥是占位值的各给一个跳过原因；都配好了才不跳过。"""
    assert conftest._secret_skip_reason(('PUSH_A',), {}) == '未配置推送密钥：PUSH_A'
    assert conftest._secret_skip_reason(('PUSH_A',), {'PUSH_A': 'abc-xxx'}) == '推送密钥是占位值：PUSH_A'
    assert conftest._secret_skip_reason(('PUSH_A',), {'PUSH_A': 'real'}) is None


def test_secret_group_runs_only_when_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    """约定：需要真实密钥的测试默认不选入；用 -m 点名、或者直接指定测试文件时才选入。"""
    assert conftest._secret_group_selected(['zzz-od-test/'], '') is False
    assert conftest._secret_group_selected(['zzz-od-test/'], 'not slow') is False
    assert conftest._secret_group_selected(['zzz-od-test/'], 'requires_secrets') is True
    assert conftest._secret_group_selected(['a/test_s.py::test_a'], '') is True

    monkeypatch.setattr(conftest, '_load_marks', lambda: [])
    # 钩子里读的是本机真实的环境变量。把内层 conftest 里看到的换成空映射，结果不随本机配没配密钥变化。
    monkeypatch.setattr(conftest, 'os', _OsWithEnviron({}))

    def build() -> list[Any]:
        return [
            _FakeItem('a/test_s.py::test_a', ('PUSH_A',)),
            _FakeItem('a/test_s.py::test_b', ('PUSH_B',)),
            _FakeItem('a/test_s.py::test_c', None),
        ]

    # 没点名：两条带标记的被移出本次运行，不带标记的不动。
    items = build()
    first, second, plain = items
    config = _FakeConfig(file_or_dir=['zzz-od-test/'], markexpr='not slow')
    conftest.pytest_collection_modifyitems(config, items)
    assert items == [plain]
    assert config.deselected == [first, second]

    # 点名了：三条都留着，没配密钥的两条被加上跳过标记。
    items = build()
    config = _FakeConfig(file_or_dir=['zzz-od-test/'], markexpr='requires_secrets')
    conftest.pytest_collection_modifyitems(config, items)
    assert [item.mark_names for item in items] == [['skip'], ['skip'], []]
    assert config.deselected == []

    assert conftest._placeholder_env_names(
        {'PUSH_FS_KEY': 'real', 'PUSH_FS_BOT_SECRET': 'xxx', 'OTHER': 'xxx'}, 'PUSH_'
    ) == ['PUSH_FS_BOT_SECRET']


def test_context_setup_conventions(test_context: TestContext) -> None:
    """约定：共用配置只驻内存；识别缓存的包装装在真实对象上；初始化之后日志降噪仍然生效。"""
    for config in (test_context.model_config, test_context.env_config,
                   test_context.push_service.push_config):
        assert config._get_write_path() is None

    assert 'get_ocr_result_list' in vars(test_context.ocr_service)
    assert 'run_ocr' in vars(test_context.ocr)
    assert 'ocr' in vars(test_context.ocr)

    if os.environ.get('ZZZ_TEST_LOG_FILE'):
        return
    _assert_no_shared_log_file()
    assert any(getattr(handler, _HANDLER_OWNER_ATTR, None) == _LOGGER_NAME
               and isinstance(handler, logging.StreamHandler)
               and handler.level == logging.WARNING
               for handler in logging.getLogger(_LOGGER_NAME).handlers)


def test_guard_probe_monkeypatch(test_context: TestContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """探针：用 monkeypatch 做的合法替换。守卫不该把它当成污染。"""
    monkeypatch.setattr(test_context, 'controller', object())


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_guard_probe_bare_assign(test_context: TestContext) -> None:
    """探针：裸赋值污染共享上下文。守卫该报警并还原。"""
    test_context.controller = object()


def test_guard_log(request: pytest.FixtureRequest, test_context: TestContext) -> None:
    """约定：守卫在全部夹具收尾之后才比较。

    读的是上面两条探针留下的记录，所以必须排在它们后面，单独跑会失败。
    """
    prefix = request.node.nodeid.rsplit('::', 1)[0]

    assert conftest._GUARD_LOG[f'{prefix}::test_guard_probe_monkeypatch'] == []
    assert 'controller' in conftest._GUARD_LOG[f'{prefix}::test_guard_probe_bare_assign']
    assert isinstance(test_context.controller, MockController)


def test_ambient_proxies_neutralized() -> None:
    """约定：测试进程不采用本机的代理设置；中和函数改了什么就能原样还原什么。"""
    environ = {'HTTP_PROXY': 'http://127.0.0.1:1', 'https_proxy': 'http://127.0.0.1:1',
               'no_proxy': 'localhost', 'OTHER': 'x'}
    original = dict(environ)
    saved = conftest._neutralize_ambient_proxies(environ)

    assert environ == {'HTTP_PROXY': '', 'https_proxy': '', 'no_proxy': '*', 'OTHER': 'x'}
    assert saved == {'HTTP_PROXY': 'http://127.0.0.1:1', 'https_proxy': 'http://127.0.0.1:1',
                     'no_proxy': 'localhost'}
    conftest._restore_ambient_proxies(environ, saved)
    assert environ == original

    environ = {'OTHER': 'x'}
    saved = conftest._neutralize_ambient_proxies(environ)
    assert environ == {'OTHER': 'x', 'NO_PROXY': '*'}
    assert saved == {'NO_PROXY': None}
    conftest._restore_ambient_proxies(environ, saved)
    assert environ == {'OTHER': 'x'}

    if os.environ.get('ZZZ_TEST_ALLOW_NET'):
        pytest.skip('设了 ZZZ_TEST_ALLOW_NET 时不中和代理，「测试进程里的实际效果」这一段不适用')
    # 不拿整个字典比：.env 里的 ENV_PERSONAL_PROXY、PUSH_PROXY 名字也以 _proxy 结尾，urllib 会把它们收成两个用不上的项。
    proxies = urllib.request.getproxies()
    assert 'http' not in proxies
    assert 'https' not in proxies
    assert proxies.get('no') == '*'
    assert requests.utils.get_environ_proxies('http://example.invalid/') == {}
