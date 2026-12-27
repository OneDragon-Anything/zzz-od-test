"""分档被占用时，解除占用后仍能删除。"""

from pathlib import Path

import pytest
import yaml

from one_dragon.base.screen.screen_loader import ScreenContext


def test_delete_screen_retry_after_unlink_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', property(lambda _: tmp_path))
    loader = ScreenContext()
    path = tmp_path / 'demo.yml'
    path.write_text('screen_id: demo\nscreen_name: 示例', encoding='utf-8')
    assert loader.reload(from_separated_files=True)

    unlink = Path.unlink

    def busy(target: Path, missing_ok: bool = False) -> None:
        if target == path:
            raise PermissionError
        unlink(target, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', busy)
        assert not loader.delete_screen('demo')
    assert loader.get_screen('示例').screen_id == 'demo'
    assert path.exists()

    assert loader.delete_screen('demo')
    assert not path.exists()
    assert not loader.screen_info_list
    assert yaml.safe_load(loader.merge_yml_file_path.read_bytes()) == []
