"""StandardPath 值语义测试：只覆盖纯路径操作。"""

from __future__ import annotations

import os
from pathlib import PurePosixPath
from typing import cast

import pytest

from infinity_filesystem.path import StandardPath, native_to_posix, posix_to_native

REMOVED_FS_METHODS = [
    'open',
    'read_text',
    'write_text',
    'read_bytes',
    'write_bytes',
    'stat',
    'lstat',
    'exists',
    'is_file',
    'is_dir',
    'is_symlink',
    'is_socket',
    'is_fifo',
    'is_block_device',
    'is_char_device',
    'is_mount',
    'samefile',
    'iterdir',
    'glob',
    'rglob',
    'resolve',
    'absolute',
    'expanduser',
    'readlink',
    'owner',
    'group',
    'mkdir',
    'rmdir',
    'unlink',
    'rename',
    'replace',
    'symlink_to',
    'hardlink_to',
    'touch',
    'chmod',
    'lchmod',
    'cwd',
    'home',
]


def test_value_semantics() -> None:
    p = StandardPath('/c/project') / 'models' / 'user.infd'
    assert str(p) == '/c/project/models/user.infd'
    assert repr(p) == "StandardPath('/c/project/models/user.infd')"
    assert bytes(p) == b'/c/project/models/user.infd'
    assert p.parts == ('/', 'c', 'project', 'models', 'user.infd')
    assert p.parent == StandardPath('/c/project/models')
    assert p.name == 'user.infd'
    assert p.suffix == '.infd'
    assert p.stem == 'user'
    assert p == StandardPath('/c/project/models/user.infd')
    assert hash(p) == hash(StandardPath('/c/project/models/user.infd'))


def test_entries_accept_anypath() -> None:
    p = StandardPath('/c/project')
    assert StandardPath(p) == p
    assert StandardPath(PurePosixPath('/c/project')) == p
    assert p / 'models' == StandardPath('/c/project/models')
    assert p.joinpath('models') == StandardPath('/c/project/models')
    assert 'models' / p == p


def test_pure_path_operations() -> None:
    p = StandardPath('/c/project/model.infd')
    assert p.drive == ''
    assert p.root == '/'
    assert p.anchor == '/'
    assert p.suffixes == ['.infd']
    assert p.with_name('other.infd') == StandardPath('/c/project/other.infd')
    assert p.with_stem('other') == StandardPath('/c/project/other.infd')
    assert p.with_suffix('.txt') == StandardPath('/c/project/model.txt')
    assert p.parents == (StandardPath('/c/project'), StandardPath('/c'), StandardPath('/'))
    assert p.match('*.infd')
    assert p.is_absolute()
    assert p.as_posix() == '/c/project/model.infd'


def test_ordering() -> None:
    first = StandardPath('/a')
    second = StandardPath('/b')
    assert first < second
    assert first <= second
    assert second > first
    assert second >= first


def test_equality_is_type_bound() -> None:
    assert StandardPath('/a') != '/a'


def test_not_pathlike() -> None:
    with pytest.raises(TypeError):  # 刻意不实现 os.PathLike
        os.fspath(cast(os.PathLike[str], StandardPath('/c/x')))
    assert not isinstance(StandardPath('/c/x'), os.PathLike)


def test_removed_filesystem_methods() -> None:
    for name in REMOVED_FS_METHODS:
        assert not hasattr(StandardPath, name), name


def test_windows_mapping() -> None:
    assert str(posix_to_native('/c/foo/bar', platform='win32')) == 'C:/foo/bar'
    assert native_to_posix('C:/foo/bar', platform='win32') == '/c/foo/bar'
    assert native_to_posix('C:/', platform='win32') == '/c'
    assert native_to_posix('a\\b', platform='win32') == 'a/b'
    # 盘符根：注入平台时原生 Path 形态依赖宿主，改用往返校验
    assert native_to_posix(posix_to_native('/c', platform='win32'), platform='win32') == '/c'


def test_native_roundtrip() -> None:
    p = StandardPath('/c/foo/bar.infd')
    assert StandardPath.from_native(p.to_native()) == p


def test_relative_to() -> None:
    p = StandardPath('/c/project/app.infd')
    assert p.relative_to('/c/project') == StandardPath('app.infd')
    assert p.is_relative_to('/c')
    assert not p.is_relative_to('/d')
