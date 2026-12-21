import pytest


@pytest.fixture
def viewport():
    from one_dragon.base.geometry.rectangle import Rect
    from zzz_od.macos.window import Viewport

    return Viewport(11, Rect(100, 40, 260, 146), Rect(100, 56, 260, 146), 160, 90)
