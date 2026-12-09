"""预备编队头像模板匹配的回归测试。"""

import numpy as np
import pytest
from test.conftest import TestContext

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.utils import cv2_utils, os_utils
from zzz_od.operation.agent_template_matcher import match_team_agent_template


def _avatar_raw(template_id: str) -> np.ndarray:
    """读取仓库内的预备编队头像模板原图，作为拼接编队条的素材。"""
    path = os_utils.get_path_under_work_dir(
        'assets', 'template', 'predefined_team', f'avatar_{template_id}', 'raw.png'
    )
    image = cv2_utils.read_image(path)
    assert image is not None, f'缺少头像模板 {path}'
    return image


def _team_strip(*template_ids: str) -> np.ndarray:
    """按预备编队界面上相邻头像的样子拼接：头像 | 黑色分割条 | 头像。

    分割条宽度取自误裁模板里的黑色分割条（x=144..154）；头像 183 + 分割条 11 = 194，
    与游戏里相邻头像的间距一致。上下各留 20 像素，模拟识别时裁剪区域比头像本身大一圈。
    """
    gap = 11
    cards = [_avatar_raw(template_id) for template_id in template_ids]
    width = sum(card.shape[1] for card in cards) + gap * (len(cards) - 1)
    height = max(card.shape[0] for card in cards)
    strip = np.zeros((height + 40, width, 3), dtype=np.uint8)
    x = 0
    for card in cards:
        strip[20 : 20 + card.shape[0], x : x + card.shape[1]] = card
        x += card.shape[1] + gap
    return strip


def _match_strip(
    test_context: TestContext, strip: np.ndarray, agent_ids: list[str]
) -> list[str]:
    rect = Rect(0, 0, strip.shape[1], strip.shape[0])
    result = match_team_agent_template(test_context, strip, rect, agent_ids)
    return [mr.data.agent_name for mr in result]


def test_severian_template_does_not_match_dialyn_on_its_right(
    test_context: TestContext,
) -> None:
    """赛维里安模板右侧误裁入了相邻头像，不能因此在使用琉音的编队里于琉音左侧认出赛维里安。"""
    strip = _team_strip('yixuan', 'dialyn')

    agents = _match_strip(test_context, strip, ['dialyn', 'severian'])

    assert '琉音' in agents
    assert '赛维里安' not in agents


@pytest.mark.parametrize('template_id', ['severianskin', 'severian'])
def test_severian_template_still_matches_own_card(
    test_context: TestContext, template_id: str
) -> None:
    """屏蔽误裁入的区域后，赛维里安自己的卡片仍然能被认出。"""
    strip = _team_strip('yixuan', template_id)

    rect = Rect(0, 0, strip.shape[1], strip.shape[0])
    result = match_team_agent_template(test_context, strip, rect, ['severian'])

    assert any(
        mr.data.agent_name == '赛维里安' and mr.template_id == template_id
        for mr in result
    )
