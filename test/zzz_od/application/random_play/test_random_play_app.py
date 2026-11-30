"""RandomPlayApp 录像店营业测试。

覆盖:
- ``check_running``(识别营业状态):未营业态检测「开始营业」→ 放行走营业流程;正在营业态检测「正在营业」→ ``STATUS_ALREADY_RUNNING`` 关闭页面。
- ``wait_run``(等待经营画面加载):每日首次「昨日账本」弹窗 → 点关闭后重试,不误判为经营状况。
- ``handle_interaction_dialog``(PR #2574 POINT_3):POINT_1 直接放行;POINT_3 选项态 OCR 点「查看经营状况」;POINT_3 阿玖旁白态盲点「对话框标题」推进。

fixture(`screens/影像店营业/`):`经营状况-未营业.webp`、`经营状况.webp`(正在营业)、`昨日账本.webp`、`查看经营状况-选项.webp`、`POINT_3-阿玖旁白.webp`。
"""
from types import SimpleNamespace

import numpy as np
import pytest
from cv2.typing import MatLike
from test.conftest import TestContext

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult
from zzz_od.application.random_play.random_play_app import RandomPlayApp
from zzz_od.application.random_play.random_play_config import RandomPlayTransportPoint
from zzz_od.game_data.agent import AgentEnum


class TestRandomPlayApp:
    """录像店营业 app 测试。"""

    def _make_op(self, test_context: TestContext, state: str) -> RandomPlayApp:
        test_context.mock_screen('影像店营业', state)
        op = RandomPlayApp(test_context)
        op.screenshot()
        return op

    def test_check_running_not_running(self, test_context: TestContext) -> None:
        """未营业态(开始营业)→ check_running 放行,且不判为已营业。"""
        op = self._make_op(test_context, '经营状况-未营业')
        result = op.check_running()
        assert result.is_success, '未营业态应识别「开始营业」并放行'
        assert result.status != RandomPlayApp.STATUS_ALREADY_RUNNING, '未营业态不应判为已营业'

    def test_check_running_already_running(self, test_context: TestContext) -> None:
        """正在营业态 → check_running 返回 STATUS_ALREADY_RUNNING。"""
        op = self._make_op(test_context, '经营状况')
        result = op.check_running()
        assert result.is_success, '正在营业态应识别「正在营业」'
        assert result.status == RandomPlayApp.STATUS_ALREADY_RUNNING, '应判为已营业'

    def test_wait_run_yesterday_ledger(self, test_context: TestContext) -> None:
        """每日首次昨日账本弹窗 → wait_run 检测后点关闭并重试,不进经营状况。"""
        op = self._make_op(test_context, '昨日账本')
        result = op.wait_run()
        assert not result.is_success, '昨日账本态应点关闭后 round_retry,不应 round_success'

    def test_handle_interaction_dialog_point1(self, test_context: TestContext) -> None:
        """POINT_1(柜台)→ handle_interaction_dialog 直接放行(无选项对话)。"""
        op = self._make_op(test_context, '经营状况')  # 画面无关:POINT_1 不看对话框直接放行
        op.config.transport_point = RandomPlayTransportPoint.POINT_1.value.value
        result = op.handle_interaction_dialog()
        assert result.is_success, 'POINT_1 应直接 round_success(无选项对话)'

    def test_handle_interaction_dialog_point3_choose(self, test_context: TestContext) -> None:
        """POINT_3 选项态(查看经营状况可见)→ OCR 点「查看经营状况」→ success。"""
        op = self._make_op(test_context, '查看经营状况-选项')
        op.config.transport_point = RandomPlayTransportPoint.POINT_3.value.value
        result = op.handle_interaction_dialog()
        assert result.is_success, '选项态应 OCR 点「查看经营状况」并 success'

    def test_handle_interaction_dialog_point3_advance(self, test_context: TestContext) -> None:
        """POINT_3 阿玖旁白(无查看经营状况)→ 盲点对话框标题推进 → retry(继续对话)。"""
        op = self._make_op(test_context, 'POINT_3-阿玖旁白')
        op.config.transport_point = RandomPlayTransportPoint.POINT_3.value.value
        result = op.handle_interaction_dialog()
        assert not result.is_success, '阿玖旁白态应点对话框标题后 round_retry,不应 success'
        assert result.status == '继续对话', f'应返回「继续对话」,实际 {result.status}'

    def test_get_pos_by_avatar_tries_next_template_when_first_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """第一个头像模板不存在时继续尝试第二个，并返回同一角色的位置。"""
        agent = AgentEnum.ANBY.value
        monkeypatch.setattr(agent, 'template_id_list', ['missing', 'variant_b'])
        template_calls: list[str] = []

        def get_template(sub_dir: str, template_id: str) -> object | None:
            assert sub_dir == 'predefined_team'
            template_calls.append(template_id)
            return None if template_id == 'avatar_missing' else object()

        def match_one_by_feature(
            source: MatLike,
            template_sub_dir: str,
            template_id: str,
        ) -> MatchResult | None:
            if get_template(template_sub_dir, template_id) is None:
                return None
            return MatchResult(0.9, 1, 2, 3, 4)

        area = SimpleNamespace(rect=Rect(0, 0, 100, 100), left_top=Point(10, 20))

        def get_area(screen_name: str, area_name: str) -> SimpleNamespace:
            assert screen_name == '影像店营业'
            assert area_name == '宣传员列表'
            return area

        app = object.__new__(RandomPlayApp)
        app.ctx = SimpleNamespace(
            screen_loader=SimpleNamespace(get_area=get_area),
            tm=SimpleNamespace(match_one_by_feature=match_one_by_feature),
        )

        result = app.get_pos_by_avatar(
            np.zeros((100, 100, 3), dtype=np.uint8),
            agent.agent_name,
        )

        assert result is not None
        assert (result.center.x, result.center.y) == (12, 24)
        assert template_calls == ['avatar_missing', 'avatar_variant_b']

