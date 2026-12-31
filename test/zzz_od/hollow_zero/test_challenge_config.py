from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

import pytest

from one_dragon.utils import os_utils
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidChallengeConfig,
)
from zzz_od.hollow_zero.hollow_zero_challenge_config import HollowZeroChallengeConfig

Config = HollowZeroChallengeConfig | LostVoidChallengeConfig


@pytest.fixture(params=[HollowZeroChallengeConfig, LostVoidChallengeConfig])
def config_type(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> type[Config]:
    monkeypatch.setattr(os_utils, 'get_work_dir', lambda: str(tmp_path))
    return request.param


@pytest.mark.parametrize('suffix', ['.yml', '.sample.yml'])
def test_rename_immediately_after_copy_preserves_source(
    config_type: type[Config], suffix: str
) -> None:
    source = Path(config_type('原件').file_path).with_suffix(suffix)
    content = 'auto_battle: 原配置\n# 保留原件注释\n'
    source.write_text(content, encoding='utf-8')
    original = config_type('原件')

    copied = original.copy_new()
    copied.update_module_name('新名字')
    copied.auto_battle = '独立配置'

    assert source.read_text(encoding='utf-8') == content
    assert original.module_name == '原件'
    assert original.auto_battle == '原配置'
    assert config_type('新名字').auto_battle == '独立配置'
    assert not (source.parent / '原件_copy.yml').exists()
    assert list(source.parent.glob('原件.*')) == [source]


def test_repeated_copies_do_not_replace_existing_configs(
    config_type: type[Config],
) -> None:
    original = config_type('原件')
    original.auto_battle = '原配置'
    first = original.copy_new()
    first.auto_battle = '已修改'
    second = original.copy_new()

    assert first.module_name == '原件_copy'
    assert second.module_name != first.module_name
    assert config_type(first.module_name).auto_battle == '已修改'
    assert config_type(second.module_name).auto_battle == '原配置'


def test_sample_changes_are_in_memory_only(config_type: type[Config]) -> None:
    path = Path(config_type('默认').file_path)
    sample = path.with_suffix('.sample.yml')
    sample.write_text('auto_battle: 默认配置\n', encoding='utf-8')
    original = config_type('默认')

    original.auto_battle = '临时修改'
    with pytest.raises(ValueError):
        original.update_module_name('其他名字')
    with pytest.raises(ValueError):
        original.delete()

    assert original.auto_battle == '临时修改'
    assert config_type('默认').auto_battle == '默认配置'
    assert not path.exists()


def test_create_and_copy_skip_sample_names(config_type: type[Config]) -> None:
    folder = Path(config_type('原件').file_path).parent
    for name in ('自定义-03', '自定义-04_copy'):
        (folder / f'{name}.sample.yml').write_text('{}', encoding='utf-8')
    original = config_type.create_new()
    assert original.module_name == '自定义-04'
    assert original.is_file_exists
    original.update('nested', [['原始值']])

    copied = original.copy_new()
    copied.data['nested'][0].append('修改')

    assert copied.module_name == '自定义-04_copy_2'
    assert original.data['nested'] == [['原始值']]
    assert not (folder / '自定义-04_copy.yml').exists()


def test_rename_same_name_and_case_only(config_type: type[Config]) -> None:
    original = config_type('Alpha')
    path = Path(original.file_path)
    content = '# 注释和格式保持不变\nauto_battle: 旧值\n'
    path.write_text(content, encoding='utf-8')
    original.update_module_name('Alpha')
    original.update_module_name('alpha')

    assert [p.name for p in path.parent.iterdir()] == ['alpha.yml']
    assert Path(original.file_path).read_text(encoding='utf-8') == content
    original.auto_battle = '新值'
    assert config_type('alpha').auto_battle == '新值'


def test_copy_write_failure_leaves_no_partial_file(
    config_type: type[Config], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = config_type('原件')
    original.auto_battle = '原配置'
    path = Path(original.file_path)

    real_open = Path.open

    @contextmanager
    def fail_on_flush(self: Path, mode: str, encoding: str) -> Iterator[TextIO]:
        with real_open(self, mode, encoding=encoding) as file:
            yield file
            raise OSError('磁盘空间不足')

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', fail_on_flush)
        with pytest.raises(OSError, match='磁盘空间不足'):
            original.copy_new()

    assert list(path.parent.iterdir()) == [path]
    assert original.module_name == '原件'
    assert config_type('原件').auto_battle == '原配置'


@pytest.mark.parametrize('suffix', ['.yml', '.sample.yml'])
def test_rename_conflict_keeps_both_configs(
    config_type: type[Config], suffix: str
) -> None:
    original = config_type('原件')
    original.auto_battle = '原配置'
    target = Path(original.file_path).with_name(f'已存在{suffix}')
    target.write_text('auto_battle: 另一份配置\n', encoding='utf-8')

    with pytest.raises(FileExistsError):
        original.update_module_name('已存在')

    assert original.module_name == '原件'
    assert config_type('原件').auto_battle == '原配置'
    original.auto_battle = '继续编辑'
    assert config_type('原件').auto_battle == '继续编辑'
    assert config_type('已存在').auto_battle == '另一份配置'


@pytest.mark.parametrize('name', ['  ', '../越界', '新名字.sample', 'CON'])
def test_invalid_name_keeps_original(config_type: type[Config], name: str) -> None:
    original = config_type('原件')
    original.auto_battle = '原配置'

    with pytest.raises(ValueError):
        original.update_module_name(name)

    assert config_type('原件').auto_battle == '原配置'
    assert original.module_name == '原件'


def test_rename_failure_keeps_editing_original(
    config_type: type[Config], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = config_type('原件')
    original.auto_battle = '原配置'

    def deny_rename(self: Path, target: Path) -> None:
        raise PermissionError('文件被占用')

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'rename', deny_rename)
        with pytest.raises(PermissionError):
            original.update_module_name('新名字')

    assert original.module_name == '原件'
    assert config_type('原件').auto_battle == '原配置'
    original.auto_battle = '继续编辑'
    assert config_type('原件').auto_battle == '继续编辑'
    assert not config_type('新名字').is_file_exists
