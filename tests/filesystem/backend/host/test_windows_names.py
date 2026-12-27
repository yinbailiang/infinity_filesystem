"""Windows 宿主 NTFS 名称语义实测（仅 Windows 运行；验证 WINDOWS_NAMES 的建模）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from infinity_filesystem import is_windows

pytestmark = pytest.mark.skipif(not is_windows(), reason='仅在 Windows NTFS 上实测')


def _create_exclusive(root: Path, name: str) -> None:
    with open(root / name, 'xb') as handle:
        handle.write(b'x')


def test_ntfs_does_not_normalize_names(tmp_path: Path) -> None:
    _create_exclusive(tmp_path, 'caf\u00e9')
    _create_exclusive(tmp_path, 'cafe\u0301')
    assert len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize(
    ('first', 'second'),
    [
        ('i', 'I'),
        ('\u00e9', '\u00c9'),
        ('\u03bc', '\u039c'),
        ('\u1f80', '\u1f88'),
        ('\u01c6', '\u01c4'),
    ],
)
def test_ntfs_simple_case_pairs_collide(tmp_path: Path, first: str, second: str) -> None:
    _create_exclusive(tmp_path, first)
    with pytest.raises(FileExistsError):
        _create_exclusive(tmp_path, second)


@pytest.mark.parametrize(
    ('first', 'second'),
    [
        ('Stra\u00dfe', 'STRASSE'),
        ('\u00df', '\u1e9e'),
        ('\u00b5', '\u03bc'),
        ('\u03c2', '\u03c3'),
        ('\u0131', 'i'),
        ('\u0130', 'i'),
        ('\u017f', 's'),
        ('\u212a', 'K'),
        ('\u212b', '\u00c5'),
        ('\ufb01le', 'file'),
        ('\u01c5', '\u01c4'),
        ('\u10d0', '\u1c90'),
        ('\u019b', '\ua7dc'),
        ('\U00010428', '\U00010400'),
    ],
)
def test_ntfs_non_pairwise_names_stay_distinct(tmp_path: Path, first: str, second: str) -> None:
    _create_exclusive(tmp_path, first)
    _create_exclusive(tmp_path, second)
    assert len(list(tmp_path.iterdir())) == 2
