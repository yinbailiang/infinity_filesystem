"""导入导出结构：一个包即一个命名空间，包内直接模块的名字扁平导出。"""

from __future__ import annotations

import infinity_filesystem as root
import infinity_filesystem.filesystem as fs
from infinity_filesystem import errors, path
from infinity_filesystem.filesystem import FileSystem
from infinity_filesystem.filesystem.backend import HostDirectory
from infinity_filesystem.filesystem.capabilities import FileInfo
from infinity_filesystem.filesystem.protocol import FileSystem as ProtocolFileSystem


def test_root_flattens_direct_modules() -> None:
    assert root.StandardPath is path.StandardPath
    assert root.InfFsError is errors.InfFsError
    assert root.filesystem is fs
    assert {'filesystem', 'StandardPath', 'InfFsError', 'host_mtime_resolution_ns', 'host_names'} <= set(root.__all__)


def test_filesystem_flattens_own_modules() -> None:
    assert FileSystem is ProtocolFileSystem
    assert fs.FileSystem is ProtocolFileSystem
    assert {'FileSystem', 'openfs', 'walk', 'read_all', 'backend', 'capabilities'} <= set(fs.__all__)


def test_nested_packages_are_namespaces_flat_inside() -> None:
    assert fs.backend.HostDirectory is HostDirectory
    assert fs.capabilities.FileInfo is FileInfo
    assert {'HostDirectory', 'MemoryFileSystem', 'MountTable', 'PolicyFileSystem'} <= set(fs.backend.__all__)
    assert {'FileInfo', 'ReadableFileCapability', 'PosixModeWriteCapability'} <= set(fs.capabilities.__all__)
    assert {'KNOWN_CAPABILITIES', 'is_known_capability'} <= set(fs.capabilities.__all__)


def test_namespace_all_resolves() -> None:
    for module in (root, fs, fs.backend, fs.capabilities):
        for name in module.__all__:
            assert hasattr(module, name), f'{module.__name__}.{name}'
