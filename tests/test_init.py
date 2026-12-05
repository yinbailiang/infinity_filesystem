"""包级导出测试：包级导入可用，``__all__`` 覆盖各子模块公开 API。"""

from __future__ import annotations

import infinity_filesystem
from infinity_filesystem import AnyPath, StandardPath
from infinity_filesystem import errors as errors_module
from infinity_filesystem import filesystem as filesystem_module
from infinity_filesystem import path as path_module


def test_package_level_import() -> None:
    p = StandardPath('/c/project') / 'user.infd'
    assert str(p) == '/c/project/user.infd'
    assert infinity_filesystem.StandardPath is StandardPath


def test_all_names_are_accessible() -> None:
    for name in infinity_filesystem.__all__:
        assert hasattr(infinity_filesystem, name), name


def test_all_matches_public_api() -> None:
    expected = {
        *path_module.__all__,
        'AnyPath',
        *errors_module.__all__,
        *filesystem_module.__all__,
    }
    assert set(infinity_filesystem.__all__) == expected


def test_path_exports_are_reexported() -> None:
    for name in path_module.__all__:
        assert getattr(infinity_filesystem, name) is getattr(path_module, name)


def test_anypath_is_exported() -> None:
    assert AnyPath is path_module.AnyPath
