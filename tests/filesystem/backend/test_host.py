"""HostDirectory 后端：能力行为、错误映射与根内收容。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsUnsupportedOperationError,
    StandardPath,
)
from infinity_filesystem.filesystem import Unsupported, acquire, read_all, walk
from infinity_filesystem.filesystem.backend import HostDirectory
from infinity_filesystem.filesystem.capabilities import (
    AclReadCapability,
    AclWriteCapability,
    Cursor,
    FileKind,
    PosixModeReadCapability,
    PosixModeWriteCapability,
    ReadableDirectoryCapability,
    ReadableFileCapability,
    SeekableFileCapability,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
)

ROOT = StandardPath('/')
FILE = StandardPath('/a.infd')


def make_fs(tmp_path: Path) -> HostDirectory:
    return HostDirectory(tmp_path)


def create_file(fs: HostDirectory, path: StandardPath = FILE, data: bytes = b'hello') -> None:
    fs.acquire_capability(ROOT, WritableDirectoryCapability).create(path.name, data)


def read_file(fs: HostDirectory, path: StandardPath = FILE) -> bytes:
    return read_all(fs.acquire_capability(path, ReadableFileCapability), Cursor())


def test_create_write_read_roundtrip(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    assert read_file(fs) == b'hello'
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    assert writable.write(Cursor(owner=writable.owner, position=1), b'EY') == 2
    assert read_file(fs) == b'hEYlo'
    info = fs.acquire_capability(FILE, StatCapability).stat()
    assert info.kind is FileKind.FILE
    assert info.size == 5
    assert info.mtime_ns is not None


def test_append_and_truncate(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    assert writable.append(Cursor(owner=writable.owner), b'!') == 1
    assert read_file(fs) == b'hello!'
    truncate = fs.acquire_capability(FILE, TruncateFileCapability)
    truncate.truncate(2)
    assert read_file(fs) == b'he'


def test_seek_capability_positions_cursor(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    seekable = fs.acquire_capability(FILE, SeekableFileCapability)
    cursor = Cursor(owner=seekable.owner)
    assert seekable.seek(cursor, -2, os.SEEK_END) == 3
    assert cursor.position == 3


def test_iterdir_and_walk(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    fs.acquire_capability(ROOT, WritableDirectoryCapability).mkdir('sub')
    entries = list(fs.acquire_capability(ROOT, ReadableDirectoryCapability).entries())
    assert [entry.name for entry in entries] == ['a.infd', 'sub']
    assert [entry.kind for entry in entries] == [FileKind.FILE, FileKind.DIRECTORY]
    seen = {(str(path), entry.name) for path, entry in walk(fs, ROOT)}
    assert seen == {('/', 'a.infd'), ('/', 'sub')}


@pytest.mark.skipif(os.name == 'nt', reason='Windows 不允许替换仍被打开的旧文件')
def test_rename_and_replace_keep_old_handles(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    old_handle = fs.acquire_capability(FILE, ReadableFileCapability)
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.rename('a.infd', 'b.infd')
    assert read_file(fs, StandardPath('/b.infd')) == b'hello'
    root.replace('b.infd', b'new!')
    assert read_file(fs, StandardPath('/b.infd')) == b'new!'
    assert read_all(old_handle, Cursor()) == b'hello'


@pytest.mark.skipif(os.name == 'nt', reason='POSIX mode 语义')
def test_posix_mode_read_write_roundtrip(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    reader = fs.acquire_capability(FILE, PosixModeReadCapability)
    assert reader.read_mode() == (tmp_path / 'a.infd').stat().st_mode & 0o7777
    fs.acquire_capability(FILE, PosixModeWriteCapability).chmod(0o640)
    assert (tmp_path / 'a.infd').stat().st_mode & 0o777 == 0o640
    assert reader.read_mode() == 0o640


def test_acl_capabilities_are_unsupported(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    assert isinstance(fs.probe_capability(FILE, AclReadCapability), Unsupported)
    assert isinstance(fs.probe_capability(FILE, AclWriteCapability), Unsupported)
    with pytest.raises(InfFsUnsupportedOperationError):
        fs.acquire_capability(FILE, AclReadCapability)


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义（root 不受限制）')
def test_write_capabilities_rejected_without_permission(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    os.chmod(tmp_path / 'a.infd', 0o400)
    with pytest.raises(InfFsPermissionError):
        fs.acquire_capability(FILE, WritableFileCapability)
    os.chmod(tmp_path, 0o500)
    with pytest.raises(InfFsPermissionError):
        fs.acquire_capability(ROOT, WritableDirectoryCapability)


def test_acquire_is_context_manager(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with acquire[ReadableFileCapability, StatCapability](fs)(FILE) as (readable, stat):
        assert read_all(readable, Cursor()) == b'hello'
        assert stat.stat().size == 5
    with pytest.raises(ValueError):
        read_all(readable, Cursor())


def test_capability_is_context_manager(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with fs.acquire_capability(FILE, ReadableFileCapability) as readable:
        assert read_all(readable, Cursor()) == b'hello'
    readable.close()  # 幂等
    with pytest.raises(ValueError):
        read_all(readable, Cursor())


def test_sync_is_fd_bound(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    sync = fs.acquire_capability(FILE, SyncCapability)
    fs.acquire_capability(ROOT, WritableDirectoryCapability).rename('a.infd', 'b.infd')
    sync.sync()  # 仍指向旧 inode，不因路径改名而失效
    fs.acquire_capability(StandardPath('/b.infd'), SyncCapability).sync()


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义（root 不受限制）')
def test_sync_supports_write_only_file(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    os.chmod(tmp_path / 'a.infd', 0o200)
    fs.acquire_capability(FILE, SyncCapability).sync()


@pytest.mark.skipif(os.name == 'nt', reason='Windows 不支持目录 fsync')
def test_sync_directory_persists_entries(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    fs.acquire_capability(ROOT, SyncCapability).sync()


def test_error_mapping(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    with pytest.raises(InfFsNotFoundError):
        fs.acquire_capability(FILE, ReadableFileCapability)
    create_file(fs)
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    with pytest.raises(InfFsAlreadyExistsError):
        root.create('a.infd', b'')
    root.mkdir('sub')
    with pytest.raises(InfFsAlreadyExistsError):
        root.mkdir('sub')
    with pytest.raises(InfFsIsADirectoryError):
        fs.acquire_capability(StandardPath('/sub'), ReadableFileCapability)
    sub = fs.acquire_capability(StandardPath('/sub'), WritableDirectoryCapability)
    sub.create('x.infd', b'')
    with pytest.raises(InfFsDirectoryNotEmptyError):
        root.rmdir('sub')
    with pytest.raises(InfFsIsADirectoryError):
        root.unlink('sub')


def test_path_containment(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    with pytest.raises(InfFsInvalidPathError):
        fs.acquire_capability(StandardPath('/../etc/passwd'), StatCapability)
    with pytest.raises(InfFsInvalidPathError):
        fs.acquire_capability(StandardPath('a'), StatCapability)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX 符号链接语义')
def test_symlink_escape_rejected(tmp_path: Path) -> None:
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'secret.infd').write_bytes(b'x')
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'link').symlink_to(outside, target_is_directory=True)
    fs = HostDirectory(root)
    with pytest.raises(InfFsPathEscapeError):
        fs.acquire_capability(StandardPath('/link/secret.infd'), ReadableFileCapability)


def test_cursor_owner_mismatch_rejected(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    create_file(fs, StandardPath('/b.infd'), b'world')
    first = fs.acquire_capability(FILE, ReadableFileCapability)
    second = fs.acquire_capability(StandardPath('/b.infd'), ReadableFileCapability)
    with pytest.raises(ValueError):
        first.readinto(Cursor(owner=second.owner), bytearray(1))
