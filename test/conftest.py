"""ZZZ 测试公共脚手架：MockController、TestContext、test_context 夹具，以及测试进程的各项隔离。

从 SR 测试仓的 test/conftest.py 同步过来，按本项目的框架现状适配。
和 SR 做法不一样的地方，登记在 docs/develop/testing/README.md 第 2 节的差异表里。

本文件管的都是测试侧的事，不改产品代码：

- 测试进程不启动输入监听、不初始化遥测、不写共用的真实配置（TestContext 和 test_context）；
- 识别结果按图片内容缓存，同一张存档截图只识别一次（_install_ocr_content_memo）；
- 共享上下文被测试整个替换又没还原时，在收尾处警告并还原（守卫的两个钩子）；
- 测试代码直接连外网时拦下（_block_external_network）；
- 调试截图改写到 pytest 的临时目录（_isolate_debug_images）；
- 慢速名单和收集期守卫（文件末尾的几个钩子）。

进程级的另外两件事（日志不写共享文件、进程降优先级）在测试仓根目录的外层 conftest.py 里。
它们必须早于所有项目模块的导入，所以不放在这里。
"""

import asyncio
import asyncio.proactor_events
import hashlib
import importlib.util
import inspect
import logging
import os
import pickle
import secrets
import socket
import time
import warnings
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from contextlib import suppress
from functools import cached_property
from pathlib import Path
from typing import Any

import pytest
from cv2.typing import MatLike

import one_dragon.base.matcher.ocr.ocr_service as ocr_service_module
from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
from one_dragon.base.matcher.ocr.onnx_ocr_matcher import get_ocr_model_dir
from one_dragon.base.operation.application.plugin_info import PluginSource
from one_dragon.base.push.push_config import PushProxy
from one_dragon.envs.env_config import ProxyTypeEnum
from one_dragon.envs.ghproxy_service import GhProxyService
from one_dragon.utils import cv2_utils, debug_utils, file_utils
from zzz_od.config.game_config import GameConfig
from zzz_od.context.zzz_context import ZContext

TEST_OCR_MODEL_NAME = 'ppocrv6'
"""测试统一使用的识别模型。框架的默认值也是它，写死是为了不随本机配置变化。"""


class MockController(ControllerBase):

    def __init__(self, game_config: GameConfig,
                 standard_width: int = 1920,
                 standard_height: int = 1080) -> None:
        ControllerBase.__init__(self)
        self.game_config: GameConfig = game_config
        self.standard_width: int = standard_width
        self.standard_height: int = standard_height
        self.mock_screenshot: MatLike | None = None

    def set_window_title(self, new_title: str) -> None:
        self.window_title = new_title

    def click(self, pos: Point | None = None, press_time: float = 0, pc_alt: bool = False, gamepad_key: str | None = None) -> bool:
        if pos is None:
            return True
        return 0 <= pos.x < self.standard_width and 0 <= pos.y < self.standard_height

    def screenshot(self, independent: bool = False) -> tuple[float, MatLike]:
        return time.time(), self.mock_screenshot

    def dodge(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def switch_next(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def switch_prev(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def normal_attack(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def special_attack(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def ultimate(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def chain_left(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def chain_right(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def move_w(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def move_s(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def move_a(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def move_d(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def interact(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def turn_by_distance(self, d: float) -> None:
        pass

    def lock(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass

    def chain_cancel(self, press: bool = False, press_time: float | None = None, release: bool = False) -> None:
        pass


class TestContext(ZContext):
    """测试用上下文：在父类的基础上加存档截图读取，并且关掉两个真实副作用。"""

    __test__ = False
    """告诉 pytest 这不是测试类。类名以 Test 开头又带 __init__，不加这一行，每个导入它的测试模块都报一条收集警告。"""

    def __init__(self) -> None:
        ZContext.__init__(self)

        self.controller: MockController | None = None

    def create_pc_controller(self) -> MockController:
        """普通客户端截图用例使用替身设备，仍由正式 init_controller 装配。"""
        self.game_account_config.update('client_type', 'local', save=False)
        return MockController(
            game_config=self.game_config,
            standard_width=self.project_config.screen_standard_width,
            standard_height=self.project_config.screen_standard_height,
        )

    def _start_btn_listener(self) -> None:
        """空操作：测试进程不启动全系统的鼠标键盘监听。

        父类在 init() 的最后一步调它启动监听。监听挂的是全系统钩子，测试进程忙起来时，
        同一台机器上的鼠标键盘会卡住，所以测试里干脆不启动。
        不改成「启动后再停」：那样会留下一小段钩子生效的窗口。
        """

    def init_others(self) -> None:
        """空操作：测试进程不初始化遥测。

        父类在这里调 telemetry.initialize()：它向外发一条启动事件，并且在发之前就把
        「已初始化」写下去。只靠外网拦截不够，请求被拦下了，标志却已经写成真，
        之后产品代码会以为遥测可用，继续尝试发事件。
        """

    @cached_property
    def application_plugin_dirs(self) -> list[tuple[Path, PluginSource]]:
        """覆盖父类属性，使用 ZContext 的文件位置来定位应用目录"""
        dirs: list[tuple[Path, PluginSource]] = []

        cls_file = inspect.getfile(ZContext)
        parent_dir = Path(cls_file).parent.parent

        application_dir = parent_dir / 'application'
        if application_dir.is_dir():
            dirs.append((application_dir, PluginSource.BUILTIN))

        src_dir = file_utils.find_src_dir(cls_file)
        if src_dir is not None:
            project_root = src_dir.parent
            plugins_dir = project_root / 'plugins'
            if plugins_dir.is_dir():
                dirs.append((plugins_dir, PluginSource.THIRD_PARTY))

        return dirs

    def get_test_image(self, file_name: str, check_image_exist: bool = True) -> MatLike:
        """
        在调用者所在文件的目录 获取对应的图片

        Args:
            file_name: 图片名称 包含后缀
            check_image_exist: 是否检查图片是否存在

        Returns:
            MatLike: 图片 RGB格式
        """
        import inspect
        # 获取当前帧
        current_frame = inspect.currentframe()
        # 获取调用者的帧
        caller_frame = current_frame.f_back
        # 调用文件所在目录
        img_dir = os.path.dirname(caller_frame.f_code.co_filename)
        img_path = os.path.join(img_dir, file_name)
        if check_image_exist:
            assert os.path.exists(img_path), f'图片不存在: {img_path}'
        return cv2_utils.read_image(img_path)

    def add_mock_screenshot_by_path(self, file_name: str, check_image_exist: bool = True) -> None:
        """
        在调用者所在文件的目录 获取对应的图片 并设置到 controller 作为下一次 screenshot() 中获取到的截图

        Args:
            file_name: 图片名称 包含后缀
            check_image_exist: 是否检查图片是否存在
        """
        import inspect
        # 获取当前帧
        current_frame = inspect.currentframe()
        # 获取调用者的帧
        caller_frame = current_frame.f_back
        # 调用文件所在目录
        img_dir = os.path.dirname(caller_frame.f_code.co_filename)
        img_path = os.path.join(img_dir, file_name)
        if check_image_exist:
            assert os.path.exists(img_path), f'图片不存在: {img_path}'
        self.controller.mock_screenshot = cv2_utils.read_image(img_path)

    def add_mock_screenshot(self, screen: MatLike) -> None:
        """
        设置图片到 controller 作为下一次 screenshot() 中获取到的截图

        Args:
            screen: 图片
        """
        assert screen is not None and isinstance(screen, MatLike)
        self.controller.mock_screenshot = screen

    def load_screen(self, screen_name: str, state: str) -> MatLike:
        """从中央存档 ``screens/<screen_name>/<state>.webp`` 读一张截图。

        Args:
            screen_name: 画面名(对应 docs/game/screens/ + screen_info,如 ``打开游戏``)。
            state: 子态可读名(如 ``ready``、``账号密码登录``),即存档文件名(不带后缀)。

        Returns:
            RGB 图像;底层 cv2_utils.read_image 支持中文路径 + webp。
        """
        screens_dir = Path(__file__).parent.parent / 'screens'
        path = screens_dir / screen_name / f'{state}.webp'
        assert path.exists(), f'存档截图不存在: {path}'
        return cv2_utils.read_image(str(path))

    def has_screen(self, screen_name: str, state: str) -> bool:
        """存档截图 ``screens/<screen_name>/<state>.webp`` 是否存在。

        缺 fixture 的用例用它 skip(而非 error);fixture 采到后自动恢复运行,无需改代码。
        """
        screens_dir = Path(__file__).parent.parent / 'screens'
        return (screens_dir / screen_name / f'{state}.webp').exists()

    def mock_screen(self, screen_name: str, state: str) -> None:
        """从存档读截图并设为 controller 下一帧(= load_screen + add_mock_screenshot)。

        Args:
            screen_name: 画面名。
            state: 子态名。
        """
        self.add_mock_screenshot(self.load_screen(screen_name, state))


# --------------------------------------------------------------------------- #
# 识别结果的内容缓存
# --------------------------------------------------------------------------- #
# 产品代码的识别缓存按 id(image) 键控，语义是「同一帧的多个区域查询复用一次全图识别」。
# 测试里同一张存档截图会被很多测试反复读取，每次读出来的都是新对象，于是每读一次就重算一次全图识别。
# 这里按图片内容的哈希另做两层缓存：进程内一层，磁盘一层（磁盘层跨会话复用）。
#
# 交给调用方的永远是从缓存复制出来的副本。原因见 _copy_ocr_results 和 _copy_run_ocr_result。

_OCR_MEMO_STATS: dict[str, int] = {'miss': 0, 'mem_hit': 0, 'disk_hit': 0}
"""识别结果缓存每查一次就累加一项：未命中、进程内命中、磁盘命中。测试结尾会打印。"""

_DIGEST_CACHE_MAX = 8
"""按对象身份记内容哈希的最多个数。持引用是为了防止对象回收后地址被别的对象复用。"""


def _copy_ocr_results(results: list[MatchResult]) -> list[MatchResult]:
    """识别结果列表的元素级副本。

    调用方会原地改写结果元素。OcrService 的裁剪路径拿到结果后给每个元素加偏移，
    本项目还有 4 个业务文件对 run_ocr 的结果做同样的事。
    缓存里存的那一份不能交给调用方，否则第二次查同样内容的图，拿到的是已经加过偏移的坐标。
    """
    return [
        type(r)(c=r.confidence, x=r.x, y=r.y, w=r.w, h=r.h,
                template_scale=r.template_scale, data=r.data)
        for r in results
    ]


def _copy_run_ocr_result(result: dict[str, MatchResultList]) -> dict[str, MatchResultList]:
    """run_ocr 返回值的副本：新建字典，每个 MatchResultList 新建，元素逐个重建。

    max 必须指向新列表里的元素。调用方会对元素加偏移，max 还指着旧元素的话，这份副本就不是完整的副本。
    """
    copied: dict[str, MatchResultList] = {}
    for key, mrl in result.items():
        new_list = MatchResultList(only_best=mrl.only_best)
        new_list.arr = _copy_ocr_results(mrl.arr)
        new_list.max = None
        if mrl.max is not None:
            for old, new in zip(mrl.arr, new_list.arr, strict=False):
                if old is mrl.max:
                    new_list.max = new
                    break
        copied[key] = new_list
    return copied


def _ocr_code_fingerprint() -> str:
    """识别代码的指纹：相关包目录下全部 .py 的内容哈希，取前 16 位。

    识别结果除了取决于模型文件，还取决于识别代码（框的归一化、阈值过滤这些后处理）和结果类的字段定义。
    磁盘缓存跨会话复用，这些代码改了以后旧结果必须失效。
    目录从包的实际位置取，不写死路径。任何一个文件读不了就返回随机串，
    效果是这次会话的磁盘层全部不命中。
    """
    try:
        onnxocr_spec = importlib.util.find_spec('onnxocr')
        if onnxocr_spec is None or onnxocr_spec.origin is None:
            raise ImportError('找不到 onnxocr 包')
        roots = (
            Path(onnxocr_spec.origin).parent,
            Path(ocr_service_module.__file__).parent,
        )
        base = roots[0].parent
        files: list[Path] = []
        for root in roots:
            files.extend(sorted(root.rglob('*.py')))
        files.append(Path(inspect.getfile(MatchResultList)))
        digest = hashlib.sha256()
        for path in files:
            # 喂进哈希的是相对 src 的路径，读内容仍然用原来的绝对路径。
            try:
                rel_path: Path = path.relative_to(base)
            except ValueError:
                rel_path = path
            digest.update(rel_path.as_posix().encode('utf-8'))
            digest.update(path.read_bytes())
        return digest.hexdigest()[:16]
    except Exception:
        # 不出声的话，磁盘那一层会悄悄失效：进程内那一层照样命中，只是每次运行都要重新识别一遍。
        warnings.warn(
            '识别代码的指纹算不出来，这次运行里识别结果的磁盘缓存不会命中。',
            RuntimeWarning,
            stacklevel=2,
        )
        return secrets.token_hex(8)


def _cache_namespace(matcher: Any) -> str:
    """缓存键的第一段：模型文件的指纹加识别代码的指纹。

    模型指纹取检测和识别两个模型文件的大小与修改时间，再加用的是不是显卡。
    两类指纹任何一个变了，旧缓存都不该再命中。
    """
    parts = [f'gpu={matcher.is_use_gpu()}']
    for attr in ('det_model_dir', 'rec_model_dir'):
        raw_path = getattr(matcher._ocr_param, attr, '')
        if not raw_path:
            parts.append('missing')
            continue
        path = Path(raw_path)
        try:
            st = path.stat()
            parts.append(f'{path.name}:{st.st_size}:{int(st.st_mtime)}')
        except OSError:
            parts.append(f'{path.name}:missing')
    raw = '|'.join(parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16] + ':' + _ocr_code_fingerprint()


def _pytest_cache_dir(request: pytest.FixtureRequest) -> Path | None:
    """pytest 缓存目录下的 ocr_memo 目录。缓存目录由主仓 pyproject.toml 的 cache_dir 指定，
    现在是主仓根目录的 .temp/pytest_cache/，所以这里是指 .temp/pytest_cache/d/ocr_memo/。
    路径里的 d/ 来自 pytest 9.1 的 Cache.mkdir，它把新建的目录统一放在那里。

    命令带了 -p no:cacheprovider 时没有缓存机制，返回 None。
    """
    try:
        return request.config.cache.mkdir('ocr_memo')
    except Exception:
        return None


def _install_ocr_content_memo(ocr_service: Any, cache_dir: Path | None) -> None:
    """给识别的三个入口装「按图片内容缓存」的包装。只在测试侧安装。

    被包的三个入口：

    - ocr_service.get_ocr_result_list。包装的默认值和被包的函数一致，crop_first 是 True。
    - matcher.ocr。框架的画面识别走这个入口。
    - matcher.run_ocr。业务代码直接调这个入口，拿到结果后会原地加偏移，所以这一层也返回副本。

    未命中时原样透传全部参数去调原函数。
    """
    orig_get = ocr_service.get_ocr_result_list
    memo: dict[tuple, list[OcrMatchResult]] = {}
    namespace = _cache_namespace(ocr_service.ocr_matcher)
    _digest_by_obj: OrderedDict[int, tuple[MatLike, str]] = OrderedDict()

    def _content_digest(image: MatLike) -> str:
        """图片内容的哈希。同一个对象反复查询时不重复算。"""
        cached = _digest_by_obj.get(id(image))
        if cached is not None and cached[0] is image:
            _digest_by_obj.move_to_end(id(image))
            return cached[1]
        digest = hashlib.sha256(image.tobytes()).hexdigest()
        _digest_by_obj[id(image)] = (image, digest)
        while len(_digest_by_obj) > _DIGEST_CACHE_MAX:
            _digest_by_obj.popitem(last=False)
        return digest

    def _disk_path(key: tuple) -> Path | None:
        """缓存键对应的磁盘文件。键做哈希当文件名。"""
        if cache_dir is None:
            return None
        key_hash = hashlib.sha256(repr(key).encode()).hexdigest()[:40]
        return cache_dir / f'{key_hash}.pkl'

    def _lookup(store: dict[tuple, Any], key: tuple, compute: Callable[[], Any]) -> Any:
        """先查进程内，再查磁盘，都没有才算一次。任何读写失败都按未命中处理。"""
        if key in store:
            _OCR_MEMO_STATS['mem_hit'] += 1
            return store[key]
        value: Any = None
        from_disk = False
        dpath = _disk_path(key)
        if dpath is not None and dpath.exists():
            with suppress(Exception):
                with dpath.open('rb') as f:
                    value = pickle.load(f)
                from_disk = True
        if not from_disk:
            value = compute()
            if dpath is not None:
                with suppress(Exception):
                    tmp = dpath.with_suffix('.tmp')
                    with tmp.open('wb') as f:
                        pickle.dump(value, f)
                    tmp.replace(dpath)
        _OCR_MEMO_STATS['disk_hit' if from_disk else 'miss'] += 1
        store[key] = value
        return value

    def _memo_get_ocr_result_list(
        image: MatLike,
        color_range: list[list[int]] | None = None,
        rect: Rect | None = None,
        crop_first: bool = True,
        threshold: float = 0,
        merge_line_distance: float = -1,
    ) -> list[OcrMatchResult]:
        if image is None:
            return orig_get(
                image=image, color_range=color_range, rect=rect,
                crop_first=crop_first, threshold=threshold,
                merge_line_distance=merge_line_distance,
            )
        key = (
            namespace,
            _content_digest(image),
            image.shape, image.dtype.str,
            None if color_range is None else tuple(tuple(c) for c in color_range),
            bool(crop_first),
            rect,
            threshold, merge_line_distance,
        )
        return _copy_ocr_results(_lookup(
            memo, key,
            lambda: orig_get(
                image=image, color_range=color_range, rect=rect,
                crop_first=crop_first, threshold=threshold,
                merge_line_distance=merge_line_distance,
            ),
        ))

    ocr_service.get_ocr_result_list = _memo_get_ocr_result_list

    matcher = ocr_service.ocr_matcher
    orig_run_ocr = matcher.run_ocr
    orig_ocr = matcher.ocr

    run_ocr_memo: dict[tuple, dict[str, MatchResultList]] = {}
    ocr_memo: dict[tuple, list[OcrMatchResult]] = {}

    def _matcher_base_key(image: MatLike, threshold: float | None, merge_line_distance: float) -> tuple:
        return (
            namespace,
            _content_digest(image),
            image.shape, image.dtype.str,
            threshold, merge_line_distance,
        )

    def _memo_run_ocr(image: MatLike, threshold: float | None = 0,
                      merge_line_distance: float = -1) -> dict[str, MatchResultList]:
        if image is None:
            return orig_run_ocr(image, threshold, merge_line_distance)
        key = ('run_ocr',) + _matcher_base_key(image, threshold,
                                               merge_line_distance)
        return _copy_run_ocr_result(_lookup(
            run_ocr_memo, key,
            lambda: orig_run_ocr(image, threshold, merge_line_distance),
        ))

    matcher.run_ocr = _memo_run_ocr

    def _memo_ocr(image: MatLike, threshold: float = 0,
                  merge_line_distance: float = -1) -> list[OcrMatchResult]:
        if image is None:
            return orig_ocr(image, threshold, merge_line_distance)
        key = ('ocr',) + _matcher_base_key(image, threshold,
                                           merge_line_distance)
        return _copy_ocr_results(_lookup(
            ocr_memo, key,
            lambda: orig_ocr(image, threshold, merge_line_distance),
        ))

    matcher.ocr = _memo_ocr


# --------------------------------------------------------------------------- #
# 会话级测试上下文
# --------------------------------------------------------------------------- #

_SESSION_CTX: TestContext | None = None
"""会话级共享的测试上下文。惰性介入的设施先看它，是 None 就不介入。"""


def _has_directml() -> bool:
    """本机的推理库能不能用 DirectML（Windows 上让显卡跑模型计算的接口）。导入失败按不能用处理。"""
    try:
        import onnxruntime

        return 'DmlExecutionProvider' in onnxruntime.get_available_providers()
    except Exception:
        return False


def _no_update_proxy_url(self: GhProxyService) -> bool:
    """临时替身：让 init() 不去请求真实的免费代理地址。"""
    return False


@pytest.fixture(scope='session')
def test_context(request: pytest.FixtureRequest) -> TestContext:
    """会话级测试上下文：整个进程只创建一次、只初始化一次。"""
    global _SESSION_CTX

    ctx = TestContext()

    # 改配置都用 update(..., save=False)，只改内存。模型配置和环境配置是所有实例共用的真实文件，
    # 用属性赋值的话会立刻写盘。
    ctx.env_config.update('is_debug', True, save=False)
    ctx.current_instance_idx = 99
    ctx.model_config.update('ocr', TEST_OCR_MODEL_NAME, save=False)
    # 测试进程不用任何代理，不随开发者本机的环境配置变化。整个会话里只有放行夹具会给带标记的测试设代理。
    ctx.env_config.update('proxy_type', ProxyTypeEnum.NONE.value.value, save=False)

    # 识别设备要在 init() 之前定：init() 里会按这个配置创建识别器并当场加载模型，定在前面就只加载一次。
    # 有 DirectML 就用，识别快得多。设了 ZZZ_TEST_OCR_CPU 就不切设备：
    # 迭代前后的失败集合对不上时，用它按同样的设备重跑，排除设备因素。
    if not os.environ.get('ZZZ_TEST_OCR_CPU') and not ctx.model_config.ocr_use_gpu and _has_directml():
        ctx.model_config.update('ocr_use_gpu', True, save=False)

    # 模型、环境、推送这三个配置是所有实例共用的真实文件，测试里让它们只驻内存。
    # 两个路径都要置空：save() 发现 file_path 为空会退回 _write_file_path，只置空一个拦不住写盘。
    # 框架没有公开的「只驻内存」开关，这里只能动它的私有属性 _write_file_path。
    # 排在 init() 之前：初始化过程中也会改配置，比如模型文件缺失时要改环境配置。
    for config in (ctx.model_config, ctx.env_config, ctx.push_service.push_config):
        config.file_path = None
        config._write_file_path = None

    # init() 在配了免费代理时会去请求真实的代理地址。临时把那个方法换成返回 False，初始化后还原。
    real_update_proxy_url = GhProxyService.update_proxy_url
    GhProxyService.update_proxy_url = _no_update_proxy_url
    try:
        ctx.init()
    finally:
        GhProxyService.update_proxy_url = real_update_proxy_url

    # 走到这里监听器必须没在运行。TestContext 把启动监听的方法覆盖成了空操作，
    # 那个覆盖哪天被删掉，钩子会被悄悄挂上。在这里当场失败，好过带着钩子跑完一整批测试。
    # 先停掉再抛：不停的话钩子会一直挂到测试进程结束。
    listeners_running = (ctx.btn_listener.keyboard_listener.running,
                         ctx.btn_listener.mouse_listener.running)
    if any(listeners_running):
        ctx.btn_listener.stop()
    assert not any(listeners_running), '测试进程启动了输入监听，已经停掉。TestContext 对启动监听的覆盖没有生效'

    # 模型已经加载时 init_model() 直接返回 True，不会重复加载。
    # 加载失败它只返回 False、不抛异常，后面的测试会在很深的地方报 AttributeError，看不出原因，所以在这里报。
    # 显卡加载不了就退回处理器再试一次。
    if not ctx.ocr.init_model():
        loaded = False
        if ctx.ocr.is_use_gpu():
            ctx.ocr.update_use_gpu(False)
            ctx.model_config.update('ocr_use_gpu', False, save=False)
            loaded = ctx.ocr.init_model()
        if not loaded:
            raise RuntimeError('OCR 模型加载失败，看上面的错误日志')

    _install_ocr_content_memo(ctx.ocr_service, cache_dir=_pytest_cache_dir(request))

    _SESSION_CTX = ctx
    _GUARD_BASELINE.clear()
    _GUARD_BASELINE.update(_snapshot_guarded(ctx))
    return ctx


# --------------------------------------------------------------------------- #
# 共享上下文的守卫
# --------------------------------------------------------------------------- #
# test_context 是会话级共享的。测试如果用裸赋值把它上面的对象整个换掉又不还原，
# 污染会留到后面别的测试文件里才炸，表现是「单跑能过、全量必挂」。
#
# 守卫在每条测试开始前记下几个属性的对象身份，收尾时发现被换了就警告并还原。
# 用 monkeypatch.setattr 做的替换是合法的，不触发守卫。

_GUARDED_CTX_ATTRS: tuple[str, ...] = ('run_context', 'controller')
"""只守「整个对象被替换」这一类污染。对象内部的状态是测试的常规工作面，不守。"""

_RUN_LEFTOVER_ATTRS: tuple[str, ...] = ('last_run_result',)
"""运行上下文里的残留字段。任何一条残留都会让后面的 execute() 认为上一次运行还没结束。"""

_GUARD_SNAPSHOT = pytest.StashKey[dict[str, tuple[bool, object]]]()
"""每条测试开始前记下的原状，存在这条测试自己的储物格里。"""

_GUARD_BASELINE: dict[str, tuple[bool, object]] = {}
"""会话夹具创建上下文之后的状态。会话里第一条用到上下文的测试拿它当原状，见 pytest_runtest_teardown。"""

_GUARD_LOG: dict[str, list[str]] = {}
"""每条测试收尾时守卫还原了哪些属性，键是测试的节点路径。没发现问题记一个空列表。"""


def _snapshot_guarded(ctx: object) -> dict[str, tuple[bool, object]]:
    """记下每个守卫属性「原本有没有」和「原本的对象」。"""
    return {name: (hasattr(ctx, name), getattr(ctx, name, None))
            for name in _GUARDED_CTX_ATTRS}


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """每条测试开始前记原状。tryfirst 让它排在夹具的准备之前，那时替换还没发生。"""
    ctx = _SESSION_CTX
    if ctx is None:
        return
    item.stash[_GUARD_SNAPSHOT] = _snapshot_guarded(ctx)


def _restore_shared_ctx(ctx: object, before: dict[str, tuple[bool, object]]) -> list[str]:
    """把被整个换掉的守卫属性还原，并警告。返回被还原的属性名。"""
    restored: list[str] = []
    for name, (had, orig) in before.items():
        cur_has = hasattr(ctx, name)
        cur = getattr(ctx, name, None) if cur_has else None
        polluted = (cur_has != had) or (had and cur is not orig)
        if not polluted:
            continue
        warnings.warn(
            f'test_context.{name} 被本测试替换且未还原（已自动还原）。'
            f'合法替换请用 monkeypatch.setattr，它自动还原。',
            stacklevel=2,
        )
        if had:
            setattr(ctx, name, orig)
        else:
            delattr(ctx, name)
        restored.append(name)
    return restored


def _reset_run_leftovers(ctx: object) -> list[str]:
    """把运行上下文里的残留字段设回 None，并警告。返回被复位的字段名。"""
    reset: list[str] = []
    rc = getattr(ctx, 'run_context', None)
    if rc is None:
        return reset
    for field in _RUN_LEFTOVER_ATTRS:
        if getattr(rc, field, None) is None:
            continue
        warnings.warn(
            f'run_context.{field} 被本测试遗留（已自动复位）。'
            f'残留会让后面的 execute() 认为上一次运行还没结束。',
            stacklevel=2,
        )
        setattr(rc, field, None)
        reset.append(field)
    return reset


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None) -> Iterator[None]:
    """这条测试的全部夹具收完之后再做守卫的比较。

    不做成夹具的原因：比较必须发生在所有 monkeypatch 还原之后。pytest 按名字的字母序登记
    conftest 里的夹具，名字排在守卫前面、又用到 monkeypatch 的自动生效夹具，会把 monkeypatch 的
    准备提到守卫前面，它的收尾就落在守卫后面。那样守卫比较时替换还没还原，合法替换被误报成污染。
    收尾钩子的包装器在 yield 之后执行，这时全部夹具已经收尾，和夹具的名字、顺序无关。
    """
    yield
    ctx = _SESSION_CTX
    if ctx is None:
        return
    # 没有快照只有一种情形：这条测试是会话里第一个用到上下文的，
    # 它的准备钩子跑在会话夹具创建上下文之前。拿创建之后记下的状态当原状。
    before = item.stash.get(_GUARD_SNAPSHOT, None)
    if before is None:
        before = dict(_GUARD_BASELINE)
    _GUARD_LOG[item.nodeid] = _restore_shared_ctx(ctx, before) + _reset_run_leftovers(ctx)


# --------------------------------------------------------------------------- #
# 外网拦截
# --------------------------------------------------------------------------- #
# 测试里的真实外网连接又慢又不稳定，断网或换代理时会变成假失败，推送测试还会往真实渠道发消息。
# 这里保证两件事：
# - 测试代码用 Python 套接字连非回环地址会被拦下，同步、异步都算；
# - urllib、requests、websocket 不会自动采用本机的代理设置：代理类环境变量置空，NO_PROXY 设成 *。
#
# 拦不住的三类流量，它们不经过 Python 套接字的连接方法：
# - 域名解析。socket.getaddrinfo 是请操作系统解析域名，不是一次连接；
# - 不先建连接就发数据，例如 UDP 套接字的 sendto；
# - 不走 Python 套接字的联网，例如 pygit2 拉代码用的是 libgit2 自己的网络实现，测试起的子进程联网。
# 自己另外去读本机代理设置的库也管不到，实测只覆盖了 urllib、requests、websocket 三家。
# 所以需要外网的测试必须带 requires_secrets 标记，这靠纪律，机器拦不全。

_LOOPBACK_HOSTS = frozenset({'127.0.0.1', '::1', 'localhost', ''})
"""放行的回环地址。socket 连接的 address 可能是元组，也可能是裸字符串，空串也按回环放行。"""

_NET_ALLOWED: bool = False
"""当前测试是否放行外网。用模块级变量而不用 contextvars：推送可能在工作线程里发请求，线程不继承上下文变量。"""

_PROXY_ENV_NAMES = frozenset({'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'})
"""网络库会自动采用的代理环境变量名，比较时不分大小写。"""

_NO_PROXY_ENV_NAME = 'NO_PROXY'


def _assert_target_allowed(address: object) -> None:
    """连接目标是回环地址，或者当前测试被放行，就什么都不做；否则报错。"""
    if _NET_ALLOWED:
        return
    host = address[0] if isinstance(address, tuple) else address
    if not isinstance(host, str) or host in _LOOPBACK_HOSTS:
        return
    raise AssertionError(
        f'测试禁止真实外网连接: {address!r}。'
        '需要外网的测试要带 requires_secrets 标记；'
        '确需联网（比如全新环境下载模型）设 ZZZ_TEST_ALLOW_NET=1。'
    )


def _make_guarded_connect(orig_connect: Callable[..., Any]) -> Callable[..., Any]:
    """给 socket 的同步连接方法包一层检查。"""
    def _guarded_connect(self: socket.socket, address: Any) -> Any:
        _assert_target_allowed(address)
        return orig_connect(self, address)
    return _guarded_connect


def _make_guarded_sock_connect(orig_sock_connect: Callable[..., Any]) -> Callable[..., Any]:
    """给 asyncio 事件循环的 sock_connect 包一层同样的检查。

    Windows 上默认的事件循环发起连接走的是系统接口 ConnectEx，不经过 Python 套接字的 connect，
    只换 connect 拦不住异步连接。包在基类 BaseProactorEventLoop 上，之后新建的事件循环实例都带着包装。
    """
    async def _guarded_sock_connect(self: Any, sock: socket.socket, address: Any) -> Any:
        _assert_target_allowed(address)
        return await orig_sock_connect(self, sock, address)
    return _guarded_sock_connect


def _neutralize_ambient_proxies(environ: MutableMapping[str, str]) -> dict[str, str | None]:
    """让网络库不去采用本机的代理设置：代理类环境变量置空，NO_PROXY 设成 *。

    返回被改动的变量，键是变量名，值是原值，新建的变量值记 None。
    把它交给 _restore_ambient_proxies 就能原样还原。
    """
    saved: dict[str, str | None] = {}
    has_no_proxy = False
    for name in list(environ):
        upper = name.upper()
        if upper in _PROXY_ENV_NAMES:
            saved[name] = environ[name]
            environ[name] = ''
        elif upper == _NO_PROXY_ENV_NAME:
            has_no_proxy = True
            saved[name] = environ[name]
            environ[name] = '*'
    if not has_no_proxy:
        environ[_NO_PROXY_ENV_NAME] = '*'
        saved[_NO_PROXY_ENV_NAME] = None
    return saved


def _restore_ambient_proxies(environ: MutableMapping[str, str], saved: Mapping[str, str | None]) -> None:
    """按 _neutralize_ambient_proxies 返回的记录还原环境变量。值是 None 的把变量删掉。"""
    for name, value in saved.items():
        if value is None:
            environ.pop(name, None)
        else:
            environ[name] = value


@pytest.fixture(autouse=True, scope='session')
def _block_external_network() -> Iterator[None]:
    """测试进程里禁止真实的外网连接，并且不采用本机的代理设置。对所有测试生效。

    设了 ZZZ_TEST_ALLOW_NET 就什么都不做：那个开关的意思是这次运行完全不拦。
    """
    if os.environ.get('ZZZ_TEST_ALLOW_NET'):
        yield
        return

    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex
    orig_sock_connect = asyncio.proactor_events.BaseProactorEventLoop.sock_connect
    saved_proxies: dict[str, str | None] = {}
    try:
        # connect_ex 不经过 connect，只换 connect 拦不住走 connect_ex 的连接，所以三个都换。
        saved_proxies = _neutralize_ambient_proxies(os.environ)
        socket.socket.connect = _make_guarded_connect(orig_connect)
        socket.socket.connect_ex = _make_guarded_connect(orig_connect_ex)
        asyncio.proactor_events.BaseProactorEventLoop.sock_connect = _make_guarded_sock_connect(orig_sock_connect)
        yield
    finally:
        _restore_ambient_proxies(os.environ, saved_proxies)
        socket.socket.connect = orig_connect
        socket.socket.connect_ex = orig_connect_ex
        asyncio.proactor_events.BaseProactorEventLoop.sock_connect = orig_sock_connect


def _placeholder_env_names(environ: Mapping[str, str], prefix: str) -> list[str]:
    """名字以 prefix 开头、值的占位符还没换掉的变量名，按名字排序。占位值的判法是值的小写形式含 xxx。"""
    return sorted(name for name, value in environ.items()
                  if name.startswith(prefix) and 'xxx' in value.lower())


@pytest.fixture(autouse=True)
def _allow_net_for_marked(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """带 requires_secrets 标记的测试放行外网，并且只有这类测试才按环境变量设代理。"""
    global _NET_ALLOWED

    if request.node.get_closest_marker('requires_secrets') is None:
        yield
        return

    # 整个会话的代理是「无」，见 test_context。个人代理是回环地址，外网拦截会放行，
    # 所以只有确实要联网的测试才采用它。全部走 monkeypatch，测试结束自动还原。
    ctx = _SESSION_CTX
    if ctx is not None:
        proxy_url = os.getenv('ENV_PERSONAL_PROXY', '')
        if len(proxy_url) > 0:
            monkeypatch.setattr(ctx.env_config, 'proxy_type', ProxyTypeEnum.PERSONAL.value.value)
            monkeypatch.setattr(ctx.env_config, 'personal_proxy', proxy_url)
        monkeypatch.setattr(ctx.push_service.push_config, 'proxy',
                            os.getenv('PUSH_PROXY', PushProxy.NONE.value.value))
    # 选填的推送变量还是占位值时，当成没配置。不置空的话，测试会带着 xxx 去连真实接口，
    # 然后因为推送失败变红，看不出原因。标记只列必需的变量，所以这一步放在夹具里。
    for name in _placeholder_env_names(os.environ, 'PUSH_'):
        monkeypatch.setenv(name, '')
    _NET_ALLOWED = True
    try:
        yield
    finally:
        _NET_ALLOWED = False


def _secret_skip_reason(names: tuple[str, ...], environ: Mapping[str, str]) -> str | None:
    """这条需要密钥的测试该不该跳过。该跳过就返回原因，否则返回 None。

    按测试逐个判定，不看「有没有任何一个渠道配了密钥」：只配了一个渠道时，
    其余渠道的测试会拿占位值去连真实接口，然后因为推送失败变红。
    """
    for name in names:
        value = (environ.get(name) or '').strip()
        if not value:
            return f'未配置推送密钥：{name}'
        if 'xxx' in value.lower():
            return f'推送密钥是占位值：{name}'
    return None


def _skip_unconfigured_secret_tests(items: list[pytest.Item], environ: Mapping[str, str]) -> int:
    """给不该跑的 requires_secrets 测试加上跳过标记，返回加了几条。标记的参数不全是变量名时，按没配置处理。"""
    skipped = 0
    for item in items:
        mark = item.get_closest_marker('requires_secrets')
        if mark is None:
            continue
        names = tuple(mark.args)
        if not names or not all(isinstance(name, str) and name for name in names):
            reason = 'requires_secrets 标记要列出这条测试必需的环境变量名'
        else:
            reason = _secret_skip_reason(names, environ)
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=reason))
            skipped += 1
    return skipped


# 带 requires_secrets 标记的测试会往真实渠道发消息，所以做成默认不选入的一组：
# 平时跑全量不跑它们；要跑就点名这组，或者直接指定测试文件。

def _secret_group_selected(args: list[str], markexpr: str) -> bool:
    """这次运行有没有点名要跑需要真实密钥的那组测试。

    两种情况算点名：`-m` 的表达式里出现了 `requires_secrets`；命令行的目标里有具体的测试文件
    或者测试用例，在 IDE 里直接运行某条测试就是这种。只给目录不算，所以全量运行时这组测试不跑。
    """
    if 'requires_secrets' in markexpr:
        return True
    return any('::' in arg or os.path.isfile(arg) for arg in args)


def _deselect_secret_group(config: pytest.Config, items: list[pytest.Item]) -> None:
    """把需要真实密钥的那组测试移出本次运行。pytest 会在结尾报出移出了几条。"""
    kept: list[pytest.Item] = []
    deselected: list[pytest.Item] = []
    for item in items:
        if item.get_closest_marker('requires_secrets') is None:
            kept.append(item)
        else:
            deselected.append(item)
    if deselected:
        items[:] = kept
        config.hook.pytest_deselected(items=deselected)


# --------------------------------------------------------------------------- #
# 调试截图重定向
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _isolate_debug_images(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """把 debug_utils.save_debug_image 的写入重定向到 pytest 的临时目录。

    op 框架的异常处理和部分业务代码会往真实的 .debug/images/ 存调试图。测试里一次异常就落一张，
    测试照样绿，目录却越堆越大。改写到临时目录，真实目录不再被写，文件名返回值的含义不变。
    """
    debug_dir = tmp_path / 'debug_images'
    debug_dir.mkdir(exist_ok=True)

    def _save_to_tmp(image: MatLike, file_name: str | None = None, prefix: str = '',
                     copy_screenshot: bool = False) -> str:
        # 文件名的生成规则和原实现一致。copy_screenshot 是写系统剪贴板，测试里跳过。
        if file_name is None:
            file_name = f'{prefix}_{round(time.time() * 1000)}'
        target = debug_dir / f'{file_name}.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        cv2_utils.save_image(image, str(target))
        return file_name

    monkeypatch.setattr(debug_utils, 'save_debug_image', _save_to_tmp)


# --------------------------------------------------------------------------- #
# 慢速名单与收集期钩子
# --------------------------------------------------------------------------- #

MARKS_FILE = Path(__file__).parent.parent / 'slow_marks.txt'
"""慢速名单，测试仓根目录下。每行一条用例节点路径的后缀。"""


def pytest_configure(config: pytest.Config) -> None:
    """注册标记。注册是为了消掉「未知标记」的警告。"""
    config.addinivalue_line(
        'markers',
        'slow: 慢速集，单条实测 2 秒及以上，名单见 slow_marks.txt。快速集用 -m "not slow" 跳过，全量不过滤。',
    )
    config.addinivalue_line(
        'markers',
        'requires_secrets(*变量名): 需要真实密钥与外网，会往真实渠道发消息。默认不选入，'
        '用 -m requires_secrets 点名、或者直接指定测试文件时才跑。'
        '变量名列出这条测试必需的环境变量。',
    )


def _load_marks() -> list[str]:
    """读慢速名单：去掉空行和注释行，其余去首尾空白。文件不存在返回空列表。"""
    if not MARKS_FILE.exists():
        return []
    marks: list[str] = []
    for line in MARKS_FILE.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith('#'):
            marks.append(stripped)
    return marks


def _match_slow(nodeid: str, marks: list[str]) -> bool:
    """测试的节点路径是不是以名单里的某一条结尾。

    用结尾匹配而不用包含：包含会把「长名字里含短名字」的兄弟用例误标成慢速。
    """
    return any(nodeid.endswith(mark) for mark in marks)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """收集完之后：需要真实密钥的那组测试，没点名就移出本次运行；按慢速名单打 slow 标记，再按 -m 选摘。"""
    # 这一段必须排在「名单为空就结束」之前，否则名单为空时它永远执行不到。
    args = [str(arg) for arg in getattr(config.option, 'file_or_dir', None) or []]
    markexpr = (getattr(config.option, 'markexpr', '') or '').strip()
    if _secret_group_selected(args, markexpr):
        _skip_unconfigured_secret_tests(items, os.environ)
    else:
        _deselect_secret_group(config, items)

    marks = _load_marks()
    if not marks:
        return
    slow: list[pytest.Item] = []
    kept: list[pytest.Item] = []
    for item in items:
        if _match_slow(item.nodeid, marks):
            item.add_marker(pytest.mark.slow)
            slow.append(item)
        else:
            kept.append(item)
    if 'not slow' in markexpr:
        items[:] = kept
    elif markexpr == 'slow':
        items[:] = slow


def pytest_collection_finish(session: pytest.Session) -> None:
    """收集完之后的两项检查，任何一项不过就整轮报错。"""
    # logging.disable 是进程级的全局状态。pytest 在收集期导入全部测试模块，
    # 任何一个模块在顶层调用它，都会静默影响后面的所有测试。发现就复位并报错。
    disable_level = logging.root.manager.disable
    if disable_level >= logging.WARNING:
        logging.disable(logging.NOTSET)
        raise pytest.UsageError(
            f'收集期检测到模块级 logging.disable 泄漏（全局禁言级别 {disable_level} >= WARNING）。'
            '禁止在测试模块顶层调用 logging.disable，请改为模块内自动生效的夹具，'
            '否则会静默破坏其他测试的日志断言。'
        )
    _check_ocr_models_ready()


def _check_ocr_models_ready() -> None:
    """收集期预检识别模型文件在位，缺了就整轮报错并给恢复指引。

    模型目录不进仓库。测试里不会临时补下载：下载要走外网，走不走得通取决于本机的代理配置，
    不该由测试结果来碰运气。缺了模型又不在收集期报错的话，加载会在夹具里失败，
    后面的测试在很深的地方报错，看不出原因。
    """
    model_dir = Path(get_ocr_model_dir(TEST_OCR_MODEL_NAME))
    missing = [name for name in ('det.onnx', 'rec.onnx', 'cls.onnx')
               if not (model_dir / name).exists()]
    if missing:
        raise pytest.UsageError(
            f'识别模型文件缺失: {model_dir} 下缺 {missing}。'
            '恢复办法，任选其一：'
            '①启动一条龙图形界面，触发识别模型的下载；'
            '②设 ZZZ_TEST_ALLOW_NET=1 后跑一次测试，让识别初始化自动下载。'
        )


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """测试结尾打印一行识别缓存的命中情况。验收「磁盘缓存生效」看这一行，比总用时可靠。"""
    # 只收集不运行的时候什么都没识别，这一行没有意义。
    if terminalreporter.config.option.collectonly:
        return
    terminalreporter.write_line(
        f'OCR 结果缓存：未命中 {_OCR_MEMO_STATS["miss"]}，'
        f'内存命中 {_OCR_MEMO_STATS["mem_hit"]}，'
        f'磁盘命中 {_OCR_MEMO_STATS["disk_hit"]}'
    )
