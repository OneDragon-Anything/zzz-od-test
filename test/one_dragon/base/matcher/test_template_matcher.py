"""TemplateMatcher.match_template_blackout：固定落位 + 两侧涂黑的无掩码匹配。

锁的设计约定：核心框由模板掩码推出来（不靠人标定），涂黑后结果与带掩码滑窗等价，
纯色占位模板必须被排除，落位给偏就不再命中。
"""
from test.conftest import TestContext

import numpy as np

from one_dragon.utils import cv2_utils

# 掩码是左右斜切的盾形，落在轮廓之外的列对差异贡献恒为 0
CORE_RECT_CASES = [
    ('avatar_1_yeshunguang', (13, 0, 111, 51)),
    ('avatar_2_sunna', (7, 0, 71, 31)),
    ('avatar_quick_yeshunguang', (6, 6, 65, 65)),
    ('avatar_chain_yeshunguang', (7, 7, 85, 85)),
]


class TestBlackoutCoreRect:
    """核心框从掩码推出来，不需要为每个模板标定常量。"""

    def test_core_rect_from_mask(self, test_context: TestContext):
        for template_id, expect in CORE_RECT_CASES:
            blackout = test_context.tm._get_blackout('battle', template_id, 'raw')
            assert blackout is not None, f'{template_id} 应能算出核心块'
            assert blackout[0] == expect, f'{template_id} 核心框 {blackout[0]} 期望 {expect}'

    def test_flat_template_rejected(self, test_context: TestContext):
        """未上线皮肤的纯色占位模板：无掩码时会算出 1.0 满分，必须直接排除。"""
        for template_id in ('avatar_2_sunbringer_dracaene', 'avatar_quick_sunbringer_dracaene'):
            assert test_context.tm._get_blackout('battle', template_id, 'raw') is None

    def test_low_fill_template_rejected(self, test_context: TestContext):
        """描边占主体的模板涂黑后黑区太大，会把分数系统性抬高，必须排除。"""
        assert test_context.tm._get_blackout('agent_state', 'yuzuha_3_3', 'raw') is None

    def test_tiny_core_rejected(self, test_context: TestContext):
        """核心框只有几个像素时，剩下的噪声足以让分数跨过阈值。"""
        assert test_context.tm._get_blackout('agent_state', 'jane_attack_2_2', 'raw') is None


class TestBlackoutFallback:
    """不适合涂黑的模板退回带掩码滑窗，结果与改动前一致。"""

    def test_unfittable_template_matches_like_before(self, test_context: TestContext):
        screen = test_context.load_screen('战斗画面', '默认')
        area = np.array(cv2_utils.crop_image_only(
            screen, test_context.screen_loader.get_area('战斗画面', '按键-普通攻击').rect))
        unfittable = test_context.tm.match_template_blackout(
            area, 'battle', 'btn_ban_normal_attack', (10, 9), threshold=0.9)
        before = test_context.tm.match_template(area, 'battle', 'btn_ban_normal_attack', threshold=0.9)
        assert (unfittable.max is None) == (before.max is None)


class TestBlackoutMatch:
    """固定落位匹配在真实战斗截图上与带掩码滑窗结果等价。"""

    def test_hits_at_fixed_position(self, test_context: TestContext):
        screen = test_context.load_screen('战斗画面', '默认')
        area = cv2_utils.crop_image_only(screen, test_context.screen_loader.get_area('战斗画面', '头像-3-1').rect)

        blackout = test_context.tm.match_template_blackout(
            area, 'battle', 'avatar_1_yeshunguang', (24, 10), threshold=0.8)
        assert blackout.max is not None, '固定落位应命中前台头像'

        sliding = test_context.tm.match_template(area, 'battle', 'avatar_1_yeshunguang', threshold=0.8)
        assert sliding.max is not None
        # 涂黑后只剩轮廓内的像素参与差异计算，分数只会更高或持平
        assert blackout.max.confidence >= sliding.max.confidence - 0.01

    def test_misses_when_position_offsets(self, test_context: TestContext):
        """落位偏出头像本身就不再命中——这是固定落位的语义边界，不是缺陷。"""
        screen = test_context.load_screen('战斗画面', '默认')
        area = cv2_utils.crop_image_only(screen, test_context.screen_loader.get_area('战斗画面', '头像-3-1').rect)

        result = test_context.tm.match_template_blackout(
            area, 'battle', 'avatar_1_yeshunguang', (54, 10), threshold=0.8)
        assert result.max is None

    def test_position_out_of_bounds_returns_empty(self, test_context: TestContext):
        """落位越界时返回不命中，而不是裁一块尺寸不足的图让 matchTemplate 断言失败。"""
        screen = test_context.load_screen('战斗画面', '默认')
        area = np.array(cv2_utils.crop_image_only(screen, test_context.screen_loader.get_area('战斗画面', '头像-3-1').rect))

        result = test_context.tm.match_template_blackout(
            area, 'battle', 'avatar_1_yeshunguang', (150, 60), threshold=0.8)
        assert result.max is None

    def test_x_tolerance_recovers_one_pixel_jitter(self, test_context: TestContext):
        """同一槽位横向会差 1px：x_tolerance=1 应找回与正位同分的结果。"""
        screen = test_context.load_screen('战斗画面', '默认')
        area = cv2_utils.crop_image_only(screen, test_context.screen_loader.get_area('战斗画面', '头像-3-1').rect)

        aligned = test_context.tm.match_template_blackout(
            area, 'battle', 'avatar_1_yeshunguang', (24, 10), threshold=0.8)
        recovered = test_context.tm.match_template_blackout(
            area, 'battle', 'avatar_1_yeshunguang', (25, 10), threshold=0.8, x_tolerance=1)
        assert aligned.max is not None
        assert recovered.max is not None
        assert recovered.max.x == aligned.max.x
        assert abs(recovered.max.confidence - aligned.max.confidence) < 1e-9


class TestAvatarSlotPosition:
    """后台槽位落位按槽位给，同尺寸模板在不同槽位会差 1px，共用一个常量就会偏。"""

    def test_back_slot_positions_are_per_slot(self):
        from zzz_od.auto_battle.auto_battle_agent_context import _AVATAR_POSITION_BACK

        # 1076 张 1080p 截图滑窗最优点众数：头像-3-2 落 10、头像-3-3 落 10（510/520 帧）、头像-2-2 落 9
        assert _AVATAR_POSITION_BACK == {1: (10, 10), 2: (10, 10), 3: (9, 10)}

    def test_each_back_slot_hits_with_its_own_position(self, test_context: TestContext):
        screen = test_context.load_screen('战斗画面', '默认')
        area_3_2 = cv2_utils.crop_image_only(
            screen, test_context.screen_loader.get_area('战斗画面', '头像-3-2').rect)
        area_3_3 = cv2_utils.crop_image_only(
            screen, test_context.screen_loader.get_area('战斗画面', '头像-3-3').rect)

        hit_3_2 = test_context.tm.match_template_blackout(
            area_3_2, 'battle', 'avatar_2_sunna', (10, 10), threshold=0.8)
        assert hit_3_2.max is not None, '头像-3-2 按 (10,10) 应命中'

        hit_3_3 = test_context.tm.match_template_blackout(
            area_3_3, 'battle', 'avatar_2_zhao', (10, 10), threshold=0.8)
        assert hit_3_3.max is not None, '头像-3-3 按 (10,10) 应命中'
