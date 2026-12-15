"""LostVoidRunLevel.in_battle 与 LostVoidBattleOp 探索态 HUD 脱战判定测试。

覆盖战斗结束新增信号：探索态 HUD（「迷失之地-大世界」id_mark）连续命中确认 +
自动战斗开始后的宽限期 + 先观察到一次战斗态 HUD 的守卫；同时锁住原有 detector
图标 / OCR 提示 / 非战斗画面分支。

节点逻辑测试不碰桌面/实时画面：帧对象只是占位，所有识别与自动战斗入口都用替身
替换；时间轴由测试显式推进 ``last_screenshot_time``。另有一组用例用测试仓存档
截图（screens/）实跑 ``is_exploration_hud``，确认信号在真实画面上成立。

节流注意：HUD 判定位于原探测块节流内。首轮 ``last_det_time`` 为 0 时直接放开；
HUD 命中后 ``exploration_hud_times > 0``，后续轮间隔 0.1 秒即可再次探测。
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from test.conftest import TestContext

from one_dragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)
from zzz_od.operation.battle.base import BattleOpBase
from zzz_od.operation.battle.lost_void import LostVoidBattleOp

_FRAME = np.zeros((8, 8, 3), dtype=np.uint8)
"""占位帧。所有识别入口都被替身替换，测试不会读取它的内容。"""


def _make_run_level(
    test_context: TestContext,
    region_type: LostVoidRegionType = LostVoidRegionType.ELITE,
) -> LostVoidRunLevel:
    """构造一个 ``in_battle`` 节点可调的 LostVoidRunLevel。

    默认用 ELITE：原实现里 ELITE/BOSS 不进 detector，HUD 相关用例无需再造替代
    detector；需要验证 detector 旧路径的用例显式传其它区域类型。
    """
    op = LostVoidRunLevel(test_context, region_type)
    op.last_screenshot = _FRAME
    return op


def _patch_battle_env(
    monkeypatch: pytest.MonkeyPatch,
    test_context: TestContext,
    *,
    in_battle: bool,
    hud: bool,
) -> SimpleNamespace:
    """替换 in_battle 依赖的自动战斗 / 探索态 HUD / 画面识别入口，返回各替身。"""
    mocks = SimpleNamespace(
        check_battle_state=MagicMock(return_value=in_battle),
        stop_auto_battle=MagicMock(),
        is_exploration_hud=MagicMock(return_value=hud),
        find_area=MagicMock(return_value=FindAreaResultEnum.FALSE),
        find_by_ocr=MagicMock(return_value=False),
    )
    monkeypatch.setattr(test_context.auto_battle_context, 'check_battle_state', mocks.check_battle_state)
    monkeypatch.setattr(test_context.auto_battle_context, 'stop_auto_battle', mocks.stop_auto_battle)
    monkeypatch.setattr(test_context.lost_void, 'is_exploration_hud', mocks.is_exploration_hud)
    monkeypatch.setattr(screen_utils, 'find_area', mocks.find_area)
    monkeypatch.setattr(screen_utils, 'find_by_ocr', mocks.find_by_ocr)
    return mocks


def _run_in_battle_at(op: LostVoidRunLevel, time_sec: float) -> OperationRoundResult:
    """在指定截图时间下直接调一次 ``in_battle`` 节点。"""
    op.last_screenshot_time = time_sec
    return op.in_battle()


# --------------------------------------------------------------------------- #
# 信号底层:LostVoidContext.is_exploration_hud
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize('hit', [True, False], ids=['命中', '未命中'])
def test_is_exploration_hud_delegates_to_target_screen(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch, hit: bool,
) -> None:
    """探索态 HUD 信号 = ``is_target_screen(..., '迷失之地-大世界')`` 的 id_mark 命中。"""
    is_target_screen = MagicMock(return_value=hit)
    monkeypatch.setattr(screen_utils, 'is_target_screen', is_target_screen)
    frame = np.zeros((4, 4, 3), dtype=np.uint8)

    assert test_context.lost_void.is_exploration_hud(frame) is hit

    is_target_screen.assert_called_once()
    args = is_target_screen.call_args.args
    assert args[0] is test_context
    assert args[1] is frame
    assert args[2] == '迷失之地-大世界'


# --------------------------------------------------------------------------- #
# 存档截图实跑:探索态 HUD 信号在真实画面上的区分度
# --------------------------------------------------------------------------- #

# (画面, 存档状态, 期望 is_exploration_hud)。战斗画面里小地图/TAB 隐藏、只剩菜单图标，
# 两个 id_mark 不会同时命中，因此不能把战斗中误判成探索态。通用选择有迷失之地-TAB
# 但缺少战斗-菜单，也必须保持负例（两个 id_mark 同时命中才算探索态）。
ARCHIVED_FIXTURE_CASES: list[tuple[str, str, bool]] = [
    ('迷失之地-大世界', '玛琳前-以太稳定', True),
    ('迷失之地-通用选择', '选1张卡牌', False),
    ('战斗画面', '默认', False),
    ('战斗画面', '精英', False),
]


@pytest.mark.parametrize(
    'screen_name, state, expected', ARCHIVED_FIXTURE_CASES,
    ids=[f'{screen_name}/{state}' for screen_name, state, _ in ARCHIVED_FIXTURE_CASES],
)
def test_exploration_hud_signal_on_archived_fixtures(
    test_context: TestContext, screen_name: str, state: str, expected: bool,
) -> None:
    """真实存档截图：探索态命中（小地图/TAB + 战斗-菜单），战斗画面不命中。"""
    if not test_context.has_screen(screen_name, state):
        pytest.skip(f'缺少存档截图: screens/{screen_name}/{state}.webp')

    image = test_context.load_screen(screen_name, state)
    assert test_context.lost_void.is_exploration_hud(image) is expected


# --------------------------------------------------------------------------- #
# 新信号:探索态 HUD 连续确认 + 宽限期
# --------------------------------------------------------------------------- #


def test_hud_three_consecutive_hits_trigger_battle_end(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """宽限期后连续 3 次命中 HUD 才判脱战;前两次只等待,不停止自动战斗。

    同时让 detector 旧路径也持续命中图标，验证 HUD 命中优先级更高：
    第 3 轮在探测块开头直接按脱战返回，不再走 detector。
    """
    op = _make_run_level(test_context, LostVoidRegionType.ENCOUNTER)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    fake_detector = SimpleNamespace(
        run=MagicMock(return_value=object()),
        is_frame_with_all=MagicMock(return_value=(True, False, False)),
    )
    op.detector = fake_detector
    op.battle_start_time = 100.0
    op.last_det_time = 0.0
    op.battle_hud_seen = True  # 守卫已由之前的战斗态帧置位，聚焦连续确认逻辑

    first = _run_in_battle_at(op, 103.0)
    assert first.result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 1
    assert op.not_in_battle_times == 1
    assert mocks.stop_auto_battle.call_count == 0

    second = _run_in_battle_at(op, 103.25)
    assert second.result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 2
    assert op.not_in_battle_times == 2
    assert mocks.stop_auto_battle.call_count == 0

    third = _run_in_battle_at(op, 103.5)
    assert third.is_success
    assert third.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert mocks.is_exploration_hud.call_count == 3
    assert op.exploration_hud_times == 0, '触发后 HUD 计数应清零'
    assert op.not_in_battle_times == 0, '触发后旧的脱战计数应清零'
    assert fake_detector.run.call_count == 2, 'HUD 命中当轮不应再跑 detector'


def test_hud_interrupted_hits_reset_counter(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """命中被未命中打断后重新计数，未凑满 3 次连续命中不得判脱战。"""
    op = _make_run_level(test_context)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op.battle_start_time = 100.0
    op.last_det_time = 0.0
    op.battle_hud_seen = True

    assert _run_in_battle_at(op, 103.0).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 1

    # 未命中打断 → 计数清零；此后节流回到 0.8 秒（HUD 计数为 0），等满 1 秒再次命中。
    mocks.is_exploration_hud.return_value = False
    assert _run_in_battle_at(op, 103.25).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 0

    mocks.is_exploration_hud.return_value = True
    assert _run_in_battle_at(op, 104.25).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 1
    # 若打断前的命中未清零，这一轮就会凑满 3 次而误判脱战。
    assert _run_in_battle_at(op, 104.5).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 2
    assert mocks.stop_auto_battle.call_count == 0

    result = _run_in_battle_at(op, 104.75)
    assert result.is_success
    assert result.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert op.exploration_hud_times == 0


def test_hud_ignored_during_grace_then_resumes(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自动战斗开始后 2 秒宽限期内 HUD 命中不计且清零计数；宽限结束后恢复计数。"""
    op = _make_run_level(test_context)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op.battle_start_time = 100.0
    op.last_det_time = 0.0
    op.exploration_hud_times = 2  # 若忽略宽限，本轮命中就会凑满 3 次
    op.battle_hud_seen = True

    inside_grace = _run_in_battle_at(op, 101.0)
    assert inside_grace.result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 0
    assert mocks.stop_auto_battle.call_count == 0

    # 恰好 2.0 秒时宽限已结束（判定条件是 < 2.0），开始重新累计。
    assert _run_in_battle_at(op, 102.0).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 1
    assert _run_in_battle_at(op, 102.25).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 2

    result = _run_in_battle_at(op, 102.5)
    assert result.is_success
    assert result.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1


# --------------------------------------------------------------------------- #
# 守卫:本次战斗内先观察到战斗态 HUD（探索态 HUD 消失）才允许按探索态 HUD 脱战
# --------------------------------------------------------------------------- #


def test_hud_guard_blocks_trigger_until_battle_hud_seen(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """开战前探索态 HUD 残留：未观察到战斗态 HUD 前，命中不计、不停自动战斗。"""
    op = _make_run_level(test_context)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op.battle_start_time = 100.0
    op.last_det_time = 0.0
    assert op.battle_hud_seen is False

    for time_sec in (103.0, 104.0, 105.0):
        result = _run_in_battle_at(op, time_sec)
        assert result.result == OperationRoundResultEnum.WAIT
        assert op.exploration_hud_times == 0
        assert op.battle_hud_seen is False
        assert mocks.stop_auto_battle.call_count == 0

    assert mocks.is_exploration_hud.call_count == 3


def test_hud_guard_arms_after_battle_hud_round_then_counts(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """观察到一次战斗态 HUD 后守卫放行，后续 3 次连续命中才判脱战。"""
    op = _make_run_level(test_context)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=False)
    op.battle_start_time = 100.0
    op.last_det_time = 0.0

    assert _run_in_battle_at(op, 103.0).result == OperationRoundResultEnum.WAIT
    assert op.battle_hud_seen is True
    assert op.exploration_hud_times == 0
    assert mocks.stop_auto_battle.call_count == 0

    # 未命中后 HUD 计数为 0，节流回到 0.8 秒；等满 1 秒再开始累计。
    mocks.is_exploration_hud.return_value = True
    assert _run_in_battle_at(op, 104.0).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 1
    assert _run_in_battle_at(op, 104.25).result == OperationRoundResultEnum.WAIT
    assert op.exploration_hud_times == 2
    assert mocks.stop_auto_battle.call_count == 0

    result = _run_in_battle_at(op, 104.5)
    assert result.is_success
    assert result.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert op.exploration_hud_times == 0


# --------------------------------------------------------------------------- #
# 旧路径回归:detector 图标 / OCR 提示 / 非战斗画面
# --------------------------------------------------------------------------- #


def test_legacy_detector_icon_path_exits_after_ten_counts(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HUD 未命中时，detector(conf=0.9) 图标连续命中 10 次仍按旧逻辑脱战。"""
    op = _make_run_level(test_context, LostVoidRegionType.ENCOUNTER)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=False)
    fake_detector = SimpleNamespace(
        run=MagicMock(return_value=object()),
        is_frame_with_all=MagicMock(return_value=(True, False, False)),
    )
    op.detector = fake_detector
    op.battle_start_time = 0.0
    op.last_det_time = 0.0

    for i in range(9):
        result = _run_in_battle_at(op, 10.0 + i)
        assert result.result == OperationRoundResultEnum.WAIT
        assert op.not_in_battle_times == i + 1
    assert mocks.stop_auto_battle.call_count == 0

    result = _run_in_battle_at(op, 19.0)
    assert result.is_success
    assert result.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert fake_detector.run.call_count == 10
    assert all(call.kwargs['conf'] == 0.9 for call in fake_detector.run.call_args_list)


def test_legacy_ocr_next_region_hint_exits_on_single_hit(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HUD 未命中时，OCR 识别到「前往下一个区域」单次命中即判脱战。"""
    op = _make_run_level(test_context, LostVoidRegionType.ELITE)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=False)
    mocks.find_by_ocr.return_value = True
    op.battle_start_time = 0.0
    op.last_det_time = 0.0

    result = _run_in_battle_at(op, 10.0)
    assert result.is_success
    assert result.status == '识别需移动交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert op.not_in_battle_times == 0
    mocks.find_by_ocr.assert_called_once()
    assert mocks.find_by_ocr.call_args.kwargs['target_cn'] == '前往下一个区域'


def test_not_in_battle_challenge_result_returns_interact_after_three_counts(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_battle_state=False 的旧分支不回退：挑战结果画面连续 3 次后交回交互。"""
    op = _make_run_level(test_context)
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=False, hud=False)
    check_screen = MagicMock(return_value='迷失之地-挑战结果')
    monkeypatch.setattr(op, 'check_and_update_current_screen', check_screen)
    confirm = MagicMock(return_value=OperationRoundResult(OperationRoundResultEnum.RETRY, '未找到 按钮-挑战-确认'))
    monkeypatch.setattr(op, 'round_by_find_and_click_area', confirm)
    op.last_check_finish_time = 0.0

    for i in range(2):
        result = _run_in_battle_at(op, 10.0 + i * 0.5)
        assert result.result == OperationRoundResultEnum.WAIT
        assert op.not_in_battle_times == i + 1
    assert mocks.stop_auto_battle.call_count == 0
    assert mocks.is_exploration_hud.call_count == 0, '不在战斗画面时不应探测探索态 HUD'

    result = _run_in_battle_at(op, 11.0)
    assert result.is_success
    assert result.status == '识别正在交互'
    assert mocks.stop_auto_battle.call_count == 1
    assert op.not_in_battle_times == 0
    assert op.interact_target is not None
    assert op.interact_target.name == '战斗后'
    assert op.interact_target.icon == '战斗后'
    assert op.interact_target.after_battle is True
    assert check_screen.call_args.args[1] == [
        '迷失之地-武备选择', '迷失之地-通用选择',
        '迷失之地-挑战结果', '迷失之地-战斗失败',
    ]


# --------------------------------------------------------------------------- #
# 节点准备:init_auto_op 记录宽限期起点并复位计数
# --------------------------------------------------------------------------- #


def test_init_auto_op_records_battle_start_and_resets_counters(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """init_auto_op 以当轮截图时间作为宽限期起点，并清零脱战/HUD 计数。"""
    op = _make_run_level(test_context)
    start_auto_battle = MagicMock()
    monkeypatch.setattr(test_context.auto_battle_context, 'start_auto_battle', start_auto_battle)
    op.last_screenshot_time = 123.0
    op.battle_start_time = 1.0
    op.battle_hud_seen = True
    op.not_in_battle_times = 5
    op.exploration_hud_times = 2

    result = op.init_auto_op()

    assert result.is_success
    assert start_auto_battle.call_count == 1
    assert op.battle_start_time == 123.0
    assert op.battle_hud_seen is False
    assert op.not_in_battle_times == 0
    assert op.exploration_hud_times == 0


# --------------------------------------------------------------------------- #
# LostVoidBattleOp._check_in_battle_secondary 同步分支
# --------------------------------------------------------------------------- #


def _make_battle_op(
    test_context: TestContext,
    monkeypatch: pytest.MonkeyPatch,
    *,
    region_type: LostVoidRegionType = LostVoidRegionType.ELITE,
    detector_with_icons: bool = False,
) -> tuple[LostVoidBattleOp, MagicMock]:
    """构造 LostVoidBattleOp 并返回 (op, 假 detector.run)。

    ``test_context`` 初始化后 detector 为 None，而 BattleOp 构造时要求非 None，
    这里用替身占位（monkeypatch 收尾自动还原）。
    """
    fake_detector = SimpleNamespace(
        run=MagicMock(return_value=object()),
        is_frame_with_all=MagicMock(return_value=(detector_with_icons, False, False)),
    )
    monkeypatch.setattr(test_context.lost_void, 'detector', fake_detector)
    op = LostVoidBattleOp(test_context, region_type)
    op.last_screenshot = _FRAME
    return op, fake_detector.run


def _check_secondary_at(op: LostVoidBattleOp, time_sec: float) -> str | None:
    """在指定截图时间下直接调一次 ``_check_in_battle_secondary(True)``。"""
    op.last_screenshot_time = time_sec
    return op._check_in_battle_secondary(True)


def test_battle_op_start_auto_battle_records_battle_start_and_resets_counters(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """start_auto_battle 节点记录宽限期起点，并复位战斗态 HUD 守卫与各计数。"""
    op, _ = _make_battle_op(test_context, monkeypatch)
    start_auto_battle = MagicMock()
    monkeypatch.setattr(test_context.auto_battle_context, 'start_auto_battle', start_auto_battle)
    op.last_screenshot_time = 123.0
    op._battle_start_time = 1.0
    op._battle_hud_seen = True
    op._no_in_battle_times = 5
    op._exploration_hud_times = 2
    op._agent_dead_times = 1
    op._last_det_time = 10.0
    op._last_check_finish_time = 20.0

    result = op.start_auto_battle()

    assert result.is_success
    assert start_auto_battle.call_count == 1
    assert op._battle_start_time == 123.0
    assert op._battle_hud_seen is False
    assert op._no_in_battle_times == 0
    assert op._exploration_hud_times == 0
    assert op._agent_dead_times == 0
    assert op._last_det_time == 123.0
    assert op._last_check_finish_time == 123.0


def test_battle_op_hud_three_consecutive_hits_return_need_move(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """战斗 op 同步分支：连续 3 次 HUD 命中返回 STATUS_NEED_MOVE 并清零计数。"""
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op, detector_run = _make_battle_op(
        test_context, monkeypatch,
        region_type=LostVoidRegionType.ENCOUNTER,
        detector_with_icons=True,
    )
    op._battle_start_time = 100.0
    op._last_det_time = 0.0
    op._battle_hud_seen = True  # 守卫已由之前的战斗态帧置位，聚焦连续确认逻辑

    assert _check_secondary_at(op, 103.0) is None
    assert op._exploration_hud_times == 1
    assert op._no_in_battle_times == 1

    assert _check_secondary_at(op, 103.25) is None
    assert op._exploration_hud_times == 2
    assert op._no_in_battle_times == 2

    result = _check_secondary_at(op, 103.5)
    assert result == BattleOpBase.STATUS_NEED_MOVE
    assert mocks.is_exploration_hud.call_count == 3
    assert op._exploration_hud_times == 0
    assert op._no_in_battle_times == 0
    assert detector_run.call_count == 2, 'HUD 命中当轮不应再跑 detector'


def test_battle_op_hud_ignored_during_grace_then_resumes(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """战斗 op 宽限期内 HUD 命中不计且清零计数；宽限结束后恢复计数。"""
    _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op, _ = _make_battle_op(test_context, monkeypatch)
    op._battle_start_time = 100.0
    op._last_det_time = 0.0
    op._exploration_hud_times = 2  # 若忽略宽限，本轮命中就会凑满 3 次
    op._battle_hud_seen = True

    assert _check_secondary_at(op, 101.0) is None
    assert op._exploration_hud_times == 0

    assert _check_secondary_at(op, 102.0) is None
    assert op._exploration_hud_times == 1
    assert _check_secondary_at(op, 102.25) is None
    assert op._exploration_hud_times == 2
    assert _check_secondary_at(op, 102.5) == BattleOpBase.STATUS_NEED_MOVE
    assert op._exploration_hud_times == 0


def test_battle_op_hud_interrupted_hits_reset_counter(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """战斗 op 命中被未命中打断后重新计数，不提前返回 STATUS_NEED_MOVE。"""
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op, _ = _make_battle_op(test_context, monkeypatch)
    op._battle_start_time = 100.0
    op._last_det_time = 0.0
    op._battle_hud_seen = True

    assert _check_secondary_at(op, 103.0) is None
    assert op._exploration_hud_times == 1

    mocks.is_exploration_hud.return_value = False
    assert _check_secondary_at(op, 103.25) is None
    assert op._exploration_hud_times == 0

    mocks.is_exploration_hud.return_value = True
    assert _check_secondary_at(op, 104.25) is None
    assert op._exploration_hud_times == 1
    assert _check_secondary_at(op, 104.5) is None
    assert op._exploration_hud_times == 2

    assert _check_secondary_at(op, 104.75) == BattleOpBase.STATUS_NEED_MOVE
    assert op._exploration_hud_times == 0


def test_battle_op_hud_guard_blocks_trigger_until_battle_hud_seen(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """战斗 op：未观察到战斗态 HUD 前，探索态 HUD 残留不触发 STATUS_NEED_MOVE。"""
    _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=True)
    op, _ = _make_battle_op(test_context, monkeypatch)
    op._battle_start_time = 100.0
    op._last_det_time = 0.0
    assert op._battle_hud_seen is False

    for time_sec in (103.0, 104.0, 105.0):
        assert _check_secondary_at(op, time_sec) is None
        assert op._exploration_hud_times == 0
        assert op._battle_hud_seen is False


def test_battle_op_hud_guard_arms_after_battle_hud_round_then_counts(
    test_context: TestContext, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """战斗 op：观察到一次战斗态 HUD 后守卫放行，后续 3 次连续命中才返回 STATUS_NEED_MOVE。"""
    mocks = _patch_battle_env(monkeypatch, test_context, in_battle=True, hud=False)
    op, _ = _make_battle_op(test_context, monkeypatch)
    op._battle_start_time = 100.0
    op._last_det_time = 0.0

    assert _check_secondary_at(op, 103.0) is None
    assert op._battle_hud_seen is True
    assert op._exploration_hud_times == 0

    mocks.is_exploration_hud.return_value = True
    assert _check_secondary_at(op, 104.0) is None
    assert op._exploration_hud_times == 1
    assert _check_secondary_at(op, 104.25) is None
    assert op._exploration_hud_times == 2
    assert _check_secondary_at(op, 104.5) == BattleOpBase.STATUS_NEED_MOVE
    assert op._exploration_hud_times == 0
