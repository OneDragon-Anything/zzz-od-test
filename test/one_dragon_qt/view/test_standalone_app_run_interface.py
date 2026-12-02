import os
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from one_dragon_qt.view.standalone_app_run_interface import StandaloneRunInterface


def test_get_all_apps_uses_standalone_apps() -> None:
    run_context = MagicMock()
    run_context.standalone_apps = ['default_app', 'standalone_app']
    run_context.get_application_name.side_effect = {
        'default_app': '默认应用',
        'standalone_app': '独立应用',
    }.get
    interface = SimpleNamespace(ctx=SimpleNamespace(run_context=run_context))

    result = StandaloneRunInterface._get_all_apps(interface)

    assert result == {
        'default_app': '默认应用',
        'standalone_app': '独立应用',
    }


def test_save_visible_app_list_preserves_filtered_ids_in_place() -> None:
    config = SimpleNamespace(
        app_list=[
            'default_app',
            'internal_app',
            'standalone_app',
            'missing_app',
        ],
    )
    interface = SimpleNamespace(
        ctx=SimpleNamespace(standalone_app_config=config),
        _get_all_apps=lambda: {
            'default_app': '默认应用',
            'standalone_app': '独立应用',
            'new_app': '新应用',
        },
    )

    StandaloneRunInterface._save_visible_app_list(
        interface,
        ['standalone_app', 'new_app'],
    )

    assert config.app_list == [
        'standalone_app',
        'internal_app',
        'new_app',
        'missing_app',
    ]
