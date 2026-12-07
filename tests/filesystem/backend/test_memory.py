"""MemoryFileSystem 的能力行为：操作与错误。"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
    StandardPath,
)
from infinity_filesystem.filesystem import Absent, Capability, Known, Unknown, Unsupported, acquire, read_all
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    POSIX_NAMES,
    ClockKind,
    Cursor,
    FileKind,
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


@dataclass(frozen=True)
class CustomCapability(Capability):
    pass


def make_fs() -> MemoryFileSystem:
    return MemoryFileSystem()


def _read_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> bytes:
    return read_all(fs.acquire_capability(path, ReadableFileCapability), Cursor())


def _names(fs: MemoryFileSystem, path: StandardPath = ROOT) -> list[str]:
    readable = fs.acquire_capability(path, ReadableDirectoryCapability)
    return [entry.name for entry in readable.entries()]


def test_writable_directory_creates_and_stats_files() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    stat = fs.acquire_capability(FILE, StatCapability)
    info = stat.stat()
    assert info.name == 'a.infd'
    assert info.kind is FileKind.FILE
    assert info.size == 5
    assert info.mtime_ns is not None
    assert stat.mtime is not None
    assert stat.mtime.clock is ClockKind.LOGICAL


def test_file_content_roundtrip() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    readable = fs.acquire_capability(FILE, ReadableFileCapability)
    cursor = Cursor(owner=readable.owner)
    buffer = bytearray(2)
    assert readable.readinto(cursor, buffer) == 2
    assert bytes(buffer) == b'he'
    assert cursor.position == 2
    assert read_all(readable, cursor) == b'llo'
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    assert writable.write(Cursor(owner=writable.owner, position=2), b'XX') == 2
    assert _read_file(fs) == b'heXXo'
    assert fs.acquire_capability(FILE, StatCapability).stat().size == 5


def test_seekable_capability_positions_cursor() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    seekable = fs.acquire_capability(FILE, SeekableFileCapability)
    cursor = Cursor(owner=seekable.owner)
    assert seekable.tell(cursor) == 0
    assert seekable.seek(cursor, 1, io.SEEK_SET) == 1
    assert seekable.seek(cursor, -2, io.SEEK_END) == 3
    assert cursor.position == 3


def test_file_content_capabilities_unsupported_for_directories() -> None:
    fs = make_fs()
    with pytest.raises(InfFsUnsupportedOperationError):
        fs.acquire_capability(ROOT, ReadableFileCapability)
    assert isinstance(fs.probe_capability(ROOT, WritableFileCapability), Unsupported)


def test_writable_file_appends_at_end() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    assert writable.append(Cursor(owner=writable.owner), b'!') == 1
    assert _read_file(fs) == b'hello!'


def test_truncate_capability_shrinks_and_extends() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    truncate = fs.acquire_capability(FILE, TruncateFileCapability)
    truncate.truncate(2)
    assert _read_file(fs) == b'he'
    truncate.truncate(4)
    assert _read_file(fs) == b'he\x00\x00'
    with pytest.raises(ValueError):
        truncate.truncate(-1)


def test_readable_directory_lists_created_files_sorted() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('b', b'')
    root.create('a', b'')
    entries = tuple(fs.acquire_capability(ROOT, ReadableDirectoryCapability).entries())
    assert [entry.name for entry in entries] == ['a', 'b']
    assert all(entry.kind is FileKind.FILE for entry in entries)


def test_directory_capabilities_carry_name_semantics() -> None:
    fs = make_fs()
    readable = fs.acquire_capability(ROOT, ReadableDirectoryCapability)
    writable = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    assert readable.names is POSIX_NAMES
    assert writable.names is POSIX_NAMES
    assert readable.names.fold('A') != readable.names.fold('a')
    assert writable.create_exclusive is True


def test_writable_directory_removes_files() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'')
    root.unlink('a.infd')
    with pytest.raises(InfFsNotFoundError):
        fs.acquire_capability(FILE, StatCapability)


def test_create_existing_file_fails() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'')
    with pytest.raises(InfFsAlreadyExistsError):
        root.create('a.infd', b'')


def test_remove_missing_file_fails() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    with pytest.raises(InfFsNotFoundError):
        root.unlink('missing')


def test_invalid_entry_name_rejected() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    with pytest.raises(InfFsInvalidPathError):
        root.create('nested/name', b'')


def test_directory_capabilities_unsupported_for_files() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'')
    with pytest.raises(InfFsUnsupportedOperationError):
        fs.acquire_capability(FILE, ReadableDirectoryCapability)
    assert isinstance(fs.probe_capability(FILE, WritableDirectoryCapability), Unsupported)


def test_relative_path_rejected() -> None:
    with pytest.raises(InfFsInvalidPathError):
        make_fs().acquire_capability(StandardPath('a'), StatCapability)


def test_dotdot_component_rejected_by_backend() -> None:
    with pytest.raises(InfFsInvalidPathError):
        make_fs().acquire_capability(StandardPath('/../x'), StatCapability)


def test_probe_directory_capabilities_known() -> None:
    fs = make_fs()
    readable = fs.probe_capability(ROOT, ReadableDirectoryCapability)
    assert isinstance(readable, Known)
    assert readable.capability.names is POSIX_NAMES
    writable = fs.probe_capability(ROOT, WritableDirectoryCapability)
    assert isinstance(writable, Known)
    assert writable.capability.create_exclusive is True


def test_probe_returns_unknown_for_capability_without_handler() -> None:
    assert isinstance(make_fs().probe_capability(ROOT, CustomCapability), Unknown)


def test_probe_missing_path_is_absent() -> None:
    assert isinstance(make_fs().probe_capability(FILE, StatCapability), Absent)


def test_cursor_owner_mismatch_rejected() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    root.create('b.infd', b'world')
    readable_a = fs.acquire_capability(FILE, ReadableFileCapability)
    readable_b = fs.acquire_capability(StandardPath('/b.infd'), ReadableFileCapability)
    with pytest.raises(ValueError):
        readable_a.readinto(Cursor(owner=readable_b.owner), bytearray(1))


def test_sparse_write_extends_with_zeros() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    writable = fs.acquire_capability(FILE, WritableFileCapability)
    writable.write(Cursor(owner=writable.owner, position=10), b'X')
    content = _read_file(fs)
    assert content == b'hello\x00\x00\x00\x00\x00X'
    assert fs.acquire_capability(FILE, StatCapability).stat().size == 11


def test_mkdir_rmdir_and_detached_directory() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.mkdir('sub')
    sub = fs.acquire_capability(ROOT / 'sub', WritableDirectoryCapability)
    sub_readable = fs.acquire_capability(ROOT / 'sub', ReadableDirectoryCapability)
    sub.create('x.infd', b'1')
    with pytest.raises(InfFsDirectoryNotEmptyError):
        root.rmdir('sub')
    sub.unlink('x.infd')
    root.rmdir('sub')
    # 已打开的目录能力在 rmdir 后失效（POSIX：openat → ENOENT）
    with pytest.raises(InfFsNotFoundError):
        tuple(sub_readable.entries())
    with pytest.raises(InfFsNotFoundError):
        sub.create('y.infd', b'2')
    assert 'sub' not in _names(fs)


def test_rename_moves_entry() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'hello')
    root.rename('a.infd', 'b.infd')
    assert _names(fs) == ['b.infd']
    moved = fs.acquire_capability(StandardPath('/b.infd'), ReadableFileCapability)
    assert read_all(moved, Cursor()) == b'hello'
    with pytest.raises(InfFsNotFoundError):
        root.rename('missing', 'c.infd')


def test_replace_swaps_content_and_keeps_old_handles() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'old')
    old_handle = fs.acquire_capability(FILE, ReadableFileCapability)
    root.replace('a.infd', b'new!')
    assert _read_file(fs) == b'new!'
    assert read_all(old_handle, Cursor()) == b'old'


def test_sync_capability_is_available() -> None:
    make_fs().acquire_capability(ROOT, SyncCapability).sync()


def test_acquire_dsl_over_memory_backend() -> None:
    fs = make_fs()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'x')
    stat, readable = acquire[StatCapability, ReadableDirectoryCapability](fs)(ROOT)
    assert stat.stat().kind is FileKind.DIRECTORY
    assert [entry.name for entry in readable.entries()] == ['a.infd']
