"""Fixture 驱动的 op 流程测试脚手架。

设计来源：``docs/superpowers/specs/2026-07-07-fixture-driven-op-testing-design.md``。
本模块提供两类能力：

1. :class:`FixtureController` —— 继承现有 ``MockController``，充当“反应式假游戏”：
   按剧本（phase 列表）在多帧间推进，记录所有 click / 输入 / 按键动作，供多节点 op
   跑完整 ``execute()`` 循环。
2. :class:`WatchdogOperationMixin` —— 测试专用看门狗，覆盖 ``_execute_one_round``
   计总轮次，超阈值即置 ``_run_state=STOP``（框架的 WAIT 段无轮次上限）。

以及三个辅助：

- :func:`enter_running_state` —— 建立 op 执行前的运行态前置（``is_context_stop``
  默认 True 会让 op 首轮即退出）。
- :func:`reset_running_state` —— ``finally`` 中复位运行态 + 清理 event_bus 监听。
- :func:`fast_sleep` —— 流程测试里把 op 框架的等待变成只记录、不真睡。
"""

from __future__ import annotations

import sys
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from cv2.typing import MatLike

import one_dragon.base.operation.operation as operation_module
from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEnum,
)
from one_dragon.envs.env_config import ScreenshotMethodEnum
from test.conftest import MockController

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

    from test.conftest import TestContext


# --------------------------------------------------------------------------- #
# 假的子控制器 / 窗口对象：MockController 没有这些，而 op 会触达。
# --------------------------------------------------------------------------- #


class _FakeKeyboard:
    """pynput ``keyboard.Controller`` 的空实现：``type`` 把文本追加到给定的列表，供断言输入了什么。"""

    def __init__(self, recorder: list[str]) -> None:
        self._recorder: list[str] = recorder

    def type(self, text: str) -> None:  # noqa: A003 - 对齐 pynput 接口名
        self._recorder.append(text)


class _FakeKeyboardMouse:
    """``KeyboardMouseController`` 的空实现。"""

    def __init__(self, recorder: list[str]) -> None:
        self.keyboard: _FakeKeyboard = _FakeKeyboard(recorder)

    def reset(self) -> None:
        pass


class _FakeBtnController:
    """``PcButtonController`` 的空实现，仅保留 ``tap`` 等按键接口。

    ``tap`` 把键名追加到给定的列表，供断言 op 按了什么键。``press`` 和 ``release`` 不记录。
    """

    def __init__(self, recorder: list[str]) -> None:
        self._recorder: list[str] = recorder

    def tap(self, key: str) -> None:
        self._recorder.append(key)

    def press(self, key: str, press_time: float | None = None) -> None:
        pass

    def release(self, key: str) -> None:
        pass

    def tap_combo(self, keys: list[str]) -> None:
        pass

    def reset(self) -> None:
        pass


class _FakeScreenshotController:
    """``PcScreenshotController`` 的最小替身：只记录被设置的截图方式。

    ``init_screenshot`` 的返回值照真控制器的约定：成功时返回最终生效的方式名。假的永远成功。
    """

    def __init__(self, recorder: list[str]) -> None:
        self._recorder: list[str] = recorder

    def init_screenshot(self, method: str) -> str | None:
        self._recorder.append(method)
        return method


class _FakeGameWin:
    """``PcGameWindow`` 的最小替身，只暴露 ``win_title``。"""

    def __init__(self) -> None:
        self.win_title: str = '<fixture-fake-game-window>'


# --------------------------------------------------------------------------- #
# 剧本类型约定（phase）。
# --------------------------------------------------------------------------- #
#
# phase = {
#   'frame': (screen_name, state),            # 经 ctx.load_screen 读取的存档截图
#   'exit' : exit_spec,                       # 推进条件，见下；末 phase 可省略
# }
#
# exit_spec 取值：
#   ('on_click_in', screen_name, area_name)   # click 落在 area 的 pc_rect 内才推进
#   ('on_click_in', [x1, y1, x2, y2])         # click 落在显式坐标矩形内才推进
#   ('on_action',)                            # 任意 click/input 都推进（仅无恢复 click 的 phase）
#   ('on_polls', n)                           # screenshot() 调用 n 次后推进（游戏自动流转）


class FixtureController(MockController):
    """反应式假游戏控制器：按剧本人为推进画面、记录动作。

    继承 ``MockController``（已有 screenshot/click/战斗按键 stub），新增：

    - 多帧推进（phase 列表 + exit 条件）；
    - 补全 op 会触达的 stub 面（keyboard_controller/btn_controller/game_win/drag_to）；
    - 带 ``screenshot_method`` 和假的 ``screenshot_controller``，对应真控制器的两样；
    - ``is_game_window_ready = True``，绕过框架注入的“检测游戏窗口→打开游戏”前置链；
    - 记录所有 click 位置、输入文本、按键，供断言。
    """

    def __init__(
        self,
        ctx: TestContext,
        standard_width: int = 1920,
        standard_height: int = 1080,
        screenshot_method: str = ScreenshotMethodEnum.AUTO.value.value,
    ) -> None:
        MockController.__init__(
            self,
            game_config=ctx.game_config,
            standard_width=standard_width,
            standard_height=standard_height,
        )
        self.ctx: TestContext = ctx
        # 默认取「自动」，不读本机的环境配置。测试要用别的方式，构造时传。
        self.screenshot_method: str = screenshot_method

        # 剧本与推进状态
        self._phases: list[dict] = []
        self._phase_idx: int = 0
        self._poll_count: int = 0
        # 帧解码缓存，键是 (画面名, 子态)。返回同一个数组对象，生产识别服务按对象身份做的
        # 帧内缓存才能命中：每次重新解码都是新对象，缓存永远不命中。
        self._frame_cache: dict[tuple[str, str], MatLike] = {}

        # 动作记录（供测试断言）
        self.recorded_clicks: list[Point] = []
        self.recorded_inputs: list[str] = []
        self.recorded_btn_taps: list[str] = []
        self.recorded_screenshot_methods: list[str] = []

        # MockController 缺失、但 op 会触达的子对象
        self.keyboard_controller: _FakeKeyboardMouse = _FakeKeyboardMouse(self.recorded_inputs)
        self.btn_controller: _FakeBtnController = _FakeBtnController(self.recorded_btn_taps)
        self.screenshot_controller: _FakeScreenshotController = _FakeScreenshotController(
            self.recorded_screenshot_methods
        )
        self.game_win: _FakeGameWin = _FakeGameWin()

    # ----------------------------- 剧本管理 ----------------------------- #

    def set_phases(self, phases: list[dict]) -> None:
        """载入剧本并重置推进状态。"""
        self._phases = list(phases)
        self._phase_idx = 0
        self._poll_count = 0
        self.recorded_clicks.clear()
        self.recorded_inputs.clear()
        self.recorded_btn_taps.clear()

    @property
    def phase_idx(self) -> int:
        return self._phase_idx

    @property
    def current_frame(self) -> MatLike:
        """当前 phase 对应的存档截图，同一张只解码一次。"""
        phase = self._phases[self._phase_idx]
        screen_name, state = phase['frame']
        cached = self._frame_cache.get((screen_name, state))
        if cached is None:
            cached = self.ctx.load_screen(screen_name, state)
            self._frame_cache[(screen_name, state)] = cached
        return cached

    # ----------------------------- 框架接口 ----------------------------- #

    @property
    def is_game_window_ready(self) -> bool:
        """恒为 True：绕过“检测游戏窗口→打开游戏”前置链（§4.5）。"""
        return True

    # 真控制器有、``MockController`` 没有的几个顶层方法。op 走到按键分支时调不到会报
    # ``AttributeError``，被框架的异常处理吞成重试，测试可能照样绿。这里补上，转发给假的按键控制器。

    def btn_tap(self, key: str) -> None:
        self.btn_controller.tap(key)

    def btn_press(self, key: str, press_time: float | None = None) -> None:
        self.btn_controller.press(key, press_time)

    def btn_release(self, key: str) -> None:
        self.btn_controller.release(key)

    def active_window(self) -> None:
        pass

    def screenshot(self, independent: bool = False) -> tuple[float, MatLike]:
        """返回当前 phase 的帧，并按 ``on_polls`` 推进。"""
        frame = self.current_frame
        # 同步到父类 mock_screenshot，保持与 MockController 行为一致
        self.mock_screenshot = frame

        self._maybe_advance_on_polls()

        return time.time(), frame

    def click(
        self,
        pos: Point | None = None,
        press_time: float = 0,
        pc_alt: bool = False,
        gamepad_key: str | None = None,
    ) -> bool:
        """记录 click，并按 ``on_click_in``/``on_action`` 推进。

        Returns:
            与 ``MockController`` 一致的 in-bounds 布尔（供框架判断点击是否成功）。
        """
        if pos is not None:
            self.recorded_clicks.append(Point(int(pos.x), int(pos.y)))
            in_bounds = (
                0 <= pos.x < self.standard_width
                and 0 <= pos.y < self.standard_height
            )
        else:
            in_bounds = True

        self._maybe_advance_on_click(pos)
        return in_bounds

    # op 偶尔触达的输入/拖拽接口：MockController 未覆盖，这里补 stub + 记录。 */

    def input_str(self, to_input: str, interval: float = 0.1) -> None:
        self.recorded_inputs.append(to_input)

    def delete_all_input(self) -> None:  # noqa: D401 - stub
        pass

    def drag_to(
        self,
        end: Point,
        start: Point | None = None,
        duration: float = 0.5,
    ) -> None:
        # 国际服换服滚动会触达；CN 登录流程不会。记录一次 click 以便调试。
        self.recorded_clicks.append(Point(int(end.x), int(end.y)))

    # ----------------------------- 推进判定 ----------------------------- #

    def _current_exit(self) -> tuple | None:
        if self._phase_idx >= len(self._phases):
            return None
        return self._phases[self._phase_idx].get('exit')

    def _advance_phase(self) -> None:
        """推进到下一 phase（末 phase 不越界）。"""
        if self._phase_idx < len(self._phases) - 1:
            self._phase_idx += 1
            self._poll_count = 0

    def _maybe_advance_on_click(self, pos: Point | None) -> None:
        exit_spec = self._current_exit()
        if exit_spec is None or pos is None:
            return
        kind = exit_spec[0]
        if kind == 'on_click_in':
            region = self._resolve_region(exit_spec)
            if region is not None and self._pos_in_region(pos, region):
                self._advance_phase()
        elif kind == 'on_action':
            self._advance_phase()
        # on_polls / 未知类型：不在 click 时推进

    def _maybe_advance_on_polls(self) -> None:
        exit_spec = self._current_exit()
        if exit_spec is None:
            return
        if exit_spec[0] != 'on_polls':
            return
        n: int = int(exit_spec[1])
        self._poll_count += 1
        if self._poll_count >= n:
            self._advance_phase()

    def _resolve_region(self, exit_spec: tuple) -> tuple[int, int, int, int] | None:
        """``on_click_in`` 的目标区域 → ``(x1, y1, x2, y2)``。

        支持两种形式：

        - ``('on_click_in', [x1, y1, x2, y2])`` 显式坐标矩形；
        - ``('on_click_in', screen_name, area_name)`` 查 screen_info 的 pc_rect。
        """
        arg = exit_spec[1]
        if (
            isinstance(arg, list | tuple)
            and len(arg) == 4
            and all(isinstance(v, int | float) for v in arg)
        ):
            x1, y1, x2, y2 = arg
            return int(x1), int(y1), int(x2), int(y2)

        if len(exit_spec) >= 3:
            screen_name, area_name = exit_spec[1], exit_spec[2]
            area = self.ctx.screen_loader.get_area(screen_name, area_name)
            if area is None:
                return None
            rect = area.pc_rect
            return rect.x1, rect.y1, rect.x2, rect.y2
        return None

    @staticmethod
    def _pos_in_region(
        pos: Point, region: tuple[int, int, int, int]
    ) -> bool:
        x1, y1, x2, y2 = region
        return x1 <= pos.x <= x2 and y1 <= pos.y <= y2

    # ----------------------------- 断言辅助 ----------------------------- #

    def click_hit_area(self, screen_name: str, area_name: str) -> bool:
        """是否记录过落在指定 area 内的 click。"""
        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area is None:
            return False
        rect = area.pc_rect
        region = (rect.x1, rect.y1, rect.x2, rect.y2)
        return any(
            self._pos_in_region(p, region) for p in self.recorded_clicks
        )


# --------------------------------------------------------------------------- #
# 看门狗：覆盖 _execute_one_round，计总轮次，超限即 STOP（§4.4）。
# --------------------------------------------------------------------------- #


class WatchdogOperationMixin:
    """测试专用看门狗混入。

    框架的 round 上限只管 RETRY；WAIT 会重置 ``node_retry_times`` 死循环。
    本混入覆盖 ``_execute_one_round``（循环内每轮调一次），计总轮次 > N 时
    直接置 ``ctx.run_context._run_state = STOP``，父类 ``execute`` 在下轮
    L408 处的 ``is_context_stop`` 检查即退出。

    用法::

        class _WatchedEnterGame(WatchdogOperationMixin, EnterGame):
            pass

    注意 MRO：混入在前，``super()._execute_one_round()`` 解析到真正的 op 实现。
    """

    #: 总轮次上限（覆盖默认请在子类或实例上设置）。
    watchdog_max_rounds: int = 300

    def _init_watchdog(self) -> None:
        """在 ``execute()`` 前调用一次，重置计数。"""
        self._watchdog_round_count: int = 0

    def _execute_one_round(self):  # type: ignore[override]
        count = getattr(self, '_watchdog_round_count', 0) + 1
        self._watchdog_round_count = count
        if count > self.watchdog_max_rounds:
            self.ctx.run_context._run_state = (
                ApplicationRunContextStateEnum.STOP
            )
            return self.round_fail(f'看门狗：轮次超限 ({self.watchdog_max_rounds})')
        return super()._execute_one_round()


# --------------------------------------------------------------------------- #
# 运行态前置（§4.6）：is_context_stop 只读，直接写 _run_state。
# --------------------------------------------------------------------------- #


def enter_running_state(ctx: TestContext) -> None:
    """建立 op 执行前的运行态前置。

    ``test_context`` fixture 从不调 ``start_running()``，而
    ``_run_state`` 默认 STOP → ``is_context_stop=True`` → op 首轮即退出。
    ``start_running()`` 本身要 ``init_before_context_run()`` 返 True，MockController
    继承的默认实现返 False → ``start_running()`` 也会失败。故直接置 ``_run_state``。
    """
    ctx.run_context._run_state = ApplicationRunContextStateEnum.RUNNING  # noqa: SLF001


def reset_running_state(ctx: TestContext, op: object) -> None:
    """``finally`` 中复位运行态 + 清理 event_bus 监听。

    session 级 ``test_context`` 被复用：``_init_before_execute`` 在
    ``run_context.event_bus`` 上注册了 PAUSE/RESUME 监听，不清理会累积泄漏。
    """
    ctx.run_context._run_state = ApplicationRunContextStateEnum.STOP  # noqa: SLF001
    ctx.run_context.event_bus.unlisten_all_event(op)  # noqa: SLF001


# --------------------------------------------------------------------------- #
# 跳过等待：流程测试的时间加速器
# --------------------------------------------------------------------------- #


class _NoSleepTimeProxy:
    """``time`` 模块的替身：``sleep`` 只记录、不真睡，其余属性透传真模块。

    轮次计时用的 ``time()``、``monotonic()`` 仍然是真值，计时语义不变，只是不再真实等待。
    换的是各个模块里的 ``time`` 引用，全局的 ``time`` 模块不动，线程同步那些真实等待不受影响。
    """

    def __init__(self, real_module: ModuleType, skipped: list[float]) -> None:
        self._real_module: ModuleType = real_module
        self.skipped: list[float] = skipped

    def sleep(self, seconds: float) -> None:
        """记录被跳过的等待时长，不真正睡眠。"""
        self.skipped.append(seconds)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real_module, name)


@contextmanager
def fast_sleep(op: object | None = None) -> Iterator[list[float]]:
    """流程测试里把 op 的等待变成只记录、不真睡。

    op 框架的点击前等待、轮次后等待，是给真机等画面切换用的。测试里画面是假的，点了就切，
    这些等待纯属空等。做法：把 ``one_dragon.base.operation.operation`` 模块里的 ``time`` 换成替身。

    Args:
        op: 被测 op，可以不传。传了会顺着它的继承链，把各个类所在模块里的 ``time`` 也换成替身。
            op 模块里直接 ``import time`` 写的等待，只有传了 op 才跳得过。

    Yields:
        被跳过的等待时长列表。
    """
    skipped: list[float] = []

    # 框架模块和 op 类族的模块登记在同一张表里，退出时逆序还原。
    saved: list[tuple[ModuleType, ModuleType]] = [(operation_module, operation_module.time)]
    operation_module.time = _NoSleepTimeProxy(saved[0][1], skipped)

    if op is not None:
        for klass in type(op).__mro__:
            mod = sys.modules.get(getattr(klass, '__module__', None))
            if mod is None or mod is operation_module or not hasattr(mod, 'time'):
                continue
            if any(mod is saved_mod for saved_mod, _ in saved):
                continue
            saved.append((mod, mod.time))
            mod.time = _NoSleepTimeProxy(mod.time, skipped)

    try:
        yield skipped
    finally:
        for mod, orig_time in reversed(saved):
            mod.time = orig_time


__all__ = [
    'FixtureController',
    'WatchdogOperationMixin',
    'enter_running_state',
    'reset_running_state',
    'fast_sleep',
]
