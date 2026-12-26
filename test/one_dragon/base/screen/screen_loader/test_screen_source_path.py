"""合并缓存只记录画面 ID，重启后仍须找回原始分档。"""

from pathlib import Path

import pytest

from one_dragon.base.screen.screen_loader import ScreenContext


@pytest.mark.parametrize('action', ['edit', 'rename', 'delete', 'duplicate'])
def test_cached_screen_uses_original_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str,
) -> None:
    tmp_path = tmp_path / 'screen_info'
    tmp_path.mkdir()
    monkeypatch.setattr(ScreenContext, 'yml_file_dir', property(lambda _: tmp_path))
    original = tmp_path / 'global.yml'
    original.write_text('screen_id: id_global\nscreen_name: Global\n', encoding='utf-8')
    loader = ScreenContext()
    assert loader.reload(from_separated_files=True)
    assert loader.save()

    loader = ScreenContext()
    assert loader.reload()
    if action == 'duplicate':
        (tmp_path / 'copy.yml').write_bytes(original.read_bytes())
        before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
        assert not loader.delete_screen('id_global')
        assert not loader.save_screen(loader.get_screen('Global', copy=True))
        assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
        return

    if action == 'delete':
        assert loader.delete_screen('id_global')
    else:
        edited = loader.get_screen('Global', copy=True)
        edited.screen_name = 'Updated'
        if action == 'rename':
            edited.screen_id = 'new_id'
        assert loader.save_screen(edited)

    assert not (tmp_path / 'id_global.yml').exists()
    assert original.exists() == (action == 'edit')
    assert loader.reload(from_separated_files=True)
    assert list(loader.screen_info_map) == ([] if action == 'delete' else ['Updated'])


def test_edit_cannot_share_nested_color_range(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from one_dragon.base.screen.screen_info import ScreenInfo

    monkeypatch.setattr(ScreenContext, 'yml_file_dir', property(lambda _: tmp_path))
    loader = ScreenContext()
    assert loader.reload(from_separated_files=True)
    draft = ScreenInfo({
        'screen_id': 'a', 'screen_name': 'A',
        'area_list': [{'area_name': 'label', 'pc_rect': [1, 2, 3, 4], 'text': 'A',
                       'color_range': [[1, 2, 3], [4, 5, 6]]}],
    })
    assert loader.save_screen(draft)
    draft.area_list[0].color_range[0][0] = 10
    loader.get_screen('A', copy=True).area_list[0].color_range[0][1] = 20
    assert loader.get_area('A', 'label').color_range == [[1, 2, 3], [4, 5, 6]]
