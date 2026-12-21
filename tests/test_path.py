"""StandardPath 值语义与原生路径转换边界。"""

from __future__ import annotations

import os
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from infinity_filesystem import StandardPath, is_valid_posix_path, native_to_posix, posix_to_native


def test_bytes_conversion_removed() -> None:
    path = StandardPath('/a')
    assert not hasattr(path, '__bytes__')
    with pytest.raises(TypeError):
        bytes(path)  # type: ignore[call-overload]


def test_drive_is_empty_and_segments_are_parts() -> None:
    path = StandardPath('/c/foo')
    assert path.drive == ''
    assert path.parts == ('/', 'c', 'foo')


def test_str_arguments_are_language_paths() -> None:
    assert str(StandardPath('a/b')) == 'a/b'


def test_from_native_converts_native_path() -> None:
    if os.name == 'nt':
        assert str(StandardPath.from_native(PureWindowsPath('a\\b'))) == 'a/b'
    else:
        assert str(StandardPath.from_native(PurePosixPath('a/b'))) == 'a/b'


class _NativePathLike:
    def __fspath__(self) -> str:
        return 'a/b'


def test_custom_pathlike_is_treated_as_native() -> None:
    # os.PathLike 协议契约：__fspath__ 返回宿主原生路径
    assert str(StandardPath(_NativePathLike())) == 'a/b'


def test_platform_mismatched_pure_paths_rejected() -> None:
    with pytest.raises(ValueError):
        native_to_posix(PureWindowsPath('C:/foo'), platform='linux')
    with pytest.raises(ValueError):
        native_to_posix(PurePosixPath('/c/foo'), platform='win32')


def test_windows_native_conversion() -> None:
    assert native_to_posix('C:/foo/bar', platform='win32') == '/c/foo/bar'
    assert posix_to_native('/c/foo', platform='win32').as_posix() == 'C:/foo'


def test_empty_string_differs_between_boundary_check_and_constructor() -> None:
    assert not is_valid_posix_path('')
    assert str(StandardPath('')) == '.'


def test_dotdot_is_not_folded_at_path_layer() -> None:
    assert str(StandardPath('/foo/../bar')) == '/foo/../bar'
