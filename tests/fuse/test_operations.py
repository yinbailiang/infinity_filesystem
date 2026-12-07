"""只读 FUSE Operations 单元测试（无 libfuse 时跳过）。"""

from __future__ import annotations

import errno
import importlib
import os
import stat
from typing import Any

import pytest

from infinity_filesystem import MemoryFileSystem, StandardPath


def _operations_module() -> Any:
    try:
        return importlib.import_module('infinity_filesystem.fuse._operations')
    except (ImportError, OSError):
        pytest.skip('mfusepy/libfuse 不可用')


@pytest.fixture
def ops_module() -> Any:
    return _operations_module()


@pytest.fixture
def ops(ops_module: Any) -> Any:
    fs = MemoryFileSystem(
        {
            StandardPath('/a.bin'): b'test',
            StandardPath('/dir/x.bin'): b'x',
        }
    )
    return ops_module.ReadOnlyOperations(fs)


def test_getattr_file_and_directory(ops: Any) -> None:
    file_attrs = ops.getattr('/a.bin')
    assert stat.S_ISREG(file_attrs['st_mode'])
    assert file_attrs['st_size'] == 4
    assert file_attrs['st_ino'] != 0

    root_attrs = ops.getattr('/')
    assert stat.S_ISDIR(root_attrs['st_mode'])
    assert root_attrs['st_ino'] == 1


def test_getattr_missing_returns_enoent(ops: Any, ops_module: Any) -> None:
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.getattr('/missing')
    assert excinfo.value.errno == errno.ENOENT


def test_readdir_includes_dot_entries(ops: Any) -> None:
    assert ops.readdir('/', 0) == ['.', '..', 'a.bin', 'dir']
    assert ops.readdir('/dir', 0) == ['.', '..', 'x.bin']


def test_open_read_and_release(ops: Any, ops_module: Any) -> None:
    fh = ops.open('/a.bin', os.O_RDONLY)
    assert ops.read('/a.bin', 2, 1, fh) == b'es'
    assert ops.release('/a.bin', fh) == 0
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.read('/a.bin', 1, 0, fh)
    assert excinfo.value.errno == errno.EBADF


def test_open_rejects_write_flags(ops: Any, ops_module: Any) -> None:
    for flags in (os.O_WRONLY, os.O_RDWR, os.O_RDONLY | os.O_TRUNC, os.O_RDONLY | os.O_CREAT):
        with pytest.raises(ops_module.FuseOSError) as excinfo:
            ops.open('/a.bin', flags)
        assert excinfo.value.errno == errno.EROFS


def test_open_directory_returns_eisdir(ops: Any, ops_module: Any) -> None:
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.open('/dir', os.O_RDONLY)
    assert excinfo.value.errno == errno.EISDIR


def test_write_and_utimens_are_read_only(ops: Any, ops_module: Any) -> None:
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.write('/a.bin', b'x', 0, 0)
    assert excinfo.value.errno == errno.EROFS
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.utimens('/a.bin', None)
    assert excinfo.value.errno == errno.EROFS


def test_access_rules(ops: Any, ops_module: Any) -> None:
    assert ops.access('/a.bin', os.F_OK) == 0
    assert ops.access('/dir', os.X_OK) == 0
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.access('/a.bin', os.X_OK)
    assert excinfo.value.errno == errno.EACCES
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.access('/a.bin', os.W_OK)
    assert excinfo.value.errno == errno.EROFS


def test_statfs_returns_sane_fields(ops: Any) -> None:
    result = ops.statfs('/')
    assert result['f_bsize'] == 4096
    assert result['f_frsize'] == 4096
    assert result['f_namemax'] == 255


def test_invalid_path_is_rejected(ops: Any, ops_module: Any) -> None:
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.getattr('relative')
    assert excinfo.value.errno == errno.EINVAL


def test_destroy_closes_open_handles(ops: Any, ops_module: Any) -> None:
    fh = ops.open('/a.bin', os.O_RDONLY)
    ops.destroy('/')
    with pytest.raises(ops_module.FuseOSError) as excinfo:
        ops.read('/a.bin', 1, 0, fh)
    assert excinfo.value.errno == errno.EBADF
