"""MemoryFileSystem 的能力行为：操作与错误。"""

from __future__ import annotations

import io
from collections.abc import Generator
from contextlib import contextmanager
from typing import ClassVar

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedCapabilityError,
    StandardPath,
)
from infinity_filesystem.filesystem import Absent, Capability, Unknown, Unsupported, acquire, read_all
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    POSIX_NAMES,
    ClockKind,
    FileKind,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    SeekableFileHandler,
    StatCapability,
    StatHandler,
    SyncCapability,
    SyncHandler,
    TruncateFileCapability,
    TruncateFileHandler,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
    WritableFileCapability,
    WritableFileHandler,
)

ROOT = StandardPath('/')
FILE = StandardPath('/a.infd')


class CustomCapability(Capability):
    kind: ClassVar[str] = 'custom'

    def __enter__(self) -> ReadableFileHandler:
        raise NotImplementedError

    def __exit__(self, *exc: object) -> None:
        pass


def make_fs() -> MemoryFileSystem:
    return MemoryFileSystem()


@contextmanager
def writable_directory(
    fs: MemoryFileSystem, path: StandardPath = ROOT
) -> Generator[WritableDirectoryHandler, None, None]:
    (capability_object,) = acquire[WritableDirectoryCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_directory(
    fs: MemoryFileSystem, path: StandardPath = ROOT
) -> Generator[ReadableDirectoryHandler, None, None]:
    (capability_object,) = acquire[ReadableDirectoryCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[ReadableFileHandler, None, None]:
    (capability_object,) = acquire[ReadableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def writable_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[WritableFileHandler, None, None]:
    (capability_object,) = acquire[WritableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def seekable_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[SeekableFileHandler, None, None]:
    (capability_object,) = acquire[SeekableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def truncate_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[TruncateFileHandler, None, None]:
    (capability_object,) = acquire[TruncateFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def stat_of(fs: MemoryFileSystem, path: StandardPath = FILE) -> Generator[StatHandler, None, None]:
    (capability_object,) = acquire[StatCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def sync_of(fs: MemoryFileSystem, path: StandardPath = ROOT) -> Generator[SyncHandler, None, None]:
    (capability_object,) = acquire[SyncCapability](fs, path)
    with capability_object as handler:
        yield handler


def _create(fs: MemoryFileSystem, name: str = 'a.infd', data: bytes = b'hello') -> None:
    with writable_directory(fs) as root:
        root.create(name, data)


def _read_file(fs: MemoryFileSystem, path: StandardPath = FILE) -> bytes:
    with readable_file(fs, path) as readable:
        return read_all(readable)


def _names(fs: MemoryFileSystem, path: StandardPath = ROOT) -> list[str]:
    with readable_directory(fs, path) as readable:
        return [entry.name for entry in readable.entries()]


def test_writable_directory_creates_and_stats_files() -> None:
    fs = make_fs()
    _create(fs)
    (stat_capability,) = acquire[StatCapability](fs, FILE)
    with stat_capability as stat:
        info = stat.stat()
    assert info.name == 'a.infd'
    assert info.kind is FileKind.FILE
    assert info.size == 5
    assert info.mtime_ns is not None
    assert stat_capability.mtime is not None
    assert stat_capability.mtime.clock is ClockKind.LOGICAL


def test_file_content_roundtrip() -> None:
    fs = make_fs()
    _create(fs)
    (readable_capability,) = acquire[ReadableFileCapability](fs, FILE)
    with readable_capability as readable:
        buffer = bytearray(2)
        assert readable.readinto(buffer) == 2
        assert bytes(buffer) == b'he'
        assert readable_capability.pos == 2
        assert read_all(readable) == b'llo'
    (writable_capability,) = acquire[WritableFileCapability](fs, FILE)
    writable_capability.root.f_pos = 2
    with writable_capability as writable:
        assert writable.write(b'XX') == 2
    assert _read_file(fs) == b'heXXo'
    with stat_of(fs, FILE) as stat:
        assert stat.stat().size == 5


def test_seekable_capability_positions_file() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[SeekableFileCapability](fs, FILE)
    with capability_object as seekable:
        assert seekable.tell() == 0
        assert seekable.seek(1, io.SEEK_SET) == 1
        assert seekable.seek(-2, io.SEEK_END) == 3
    assert capability_object.pos == 3


def test_file_content_capabilities_unsupported_for_directories() -> None:
    fs = make_fs()
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[ReadableFileCapability](fs, ROOT)
    resolved = fs.resolve(ROOT)
    assert not isinstance(resolved, Absent)
    assert resolved.probe(WritableFileCapability) is Unsupported


def test_writable_file_appends_at_end() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[WritableFileCapability](fs, FILE)
    with capability_object as writable:
        assert writable.append(b'!') == 1
    assert capability_object.pos == 6
    assert _read_file(fs) == b'hello!'


def test_truncate_capability_shrinks_and_extends() -> None:
    fs = make_fs()
    _create(fs)
    with truncate_file(fs) as truncate:
        truncate.truncate(2)
        assert _read_file(fs) == b'he'
        truncate.truncate(4)
        assert _read_file(fs) == b'he\x00\x00'
        with pytest.raises(ValueError):
            truncate.truncate(-1)


def test_readable_directory_lists_created_files_sorted() -> None:
    fs = make_fs()
    with writable_directory(fs) as root:
        root.create('b', b'')
        root.create('a', b'')
    with readable_directory(fs) as readable:
        entries = tuple(readable.entries())
    assert [entry.name for entry in entries] == ['a', 'b']
    assert all(entry.kind is FileKind.FILE for entry in entries)


def test_directory_capabilities_carry_name_semantics() -> None:
    fs = make_fs()
    (readable_capability,) = acquire[ReadableDirectoryCapability](fs, ROOT)
    (writable_capability,) = acquire[WritableDirectoryCapability](fs, ROOT)
    assert readable_capability.names is POSIX_NAMES
    assert writable_capability.names is POSIX_NAMES
    assert readable_capability.names.fold('A') != readable_capability.names.fold('a')
    assert writable_capability.create_exclusive is True


def test_writable_directory_removes_files() -> None:
    fs = make_fs()
    _create(fs, 'a.infd', b'')
    with writable_directory(fs) as root:
        root.unlink('a.infd')
    with pytest.raises(InfFsNotFoundError):
        acquire[StatCapability](fs, FILE)


def test_create_existing_file_fails() -> None:
    fs = make_fs()
    with writable_directory(fs) as root:
        root.create('a.infd', b'')
        with pytest.raises(InfFsAlreadyExistsError):
            root.create('a.infd', b'')


def test_remove_missing_file_fails() -> None:
    fs = make_fs()
    with writable_directory(fs) as root:
        with pytest.raises(InfFsNotFoundError):
            root.unlink('missing')


def test_invalid_entry_name_rejected() -> None:
    fs = make_fs()
    with writable_directory(fs) as root:
        with pytest.raises(InfFsInvalidPathError):
            root.create('nested/name', b'')


def test_directory_capabilities_unsupported_for_files() -> None:
    fs = make_fs()
    _create(fs, 'a.infd', b'')
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[ReadableDirectoryCapability](fs, FILE)
    resolved = fs.resolve(FILE)
    assert not isinstance(resolved, Absent)
    assert resolved.probe(WritableDirectoryCapability) is Unsupported


def test_relative_path_rejected() -> None:
    with pytest.raises(InfFsInvalidPathError):
        acquire[StatCapability](make_fs(), StandardPath('a'))


def test_dotdot_component_rejected_by_backend() -> None:
    with pytest.raises(InfFsInvalidPathError):
        acquire[StatCapability](make_fs(), StandardPath('/../x'))


def test_probe_directory_capabilities_known() -> None:
    fs = make_fs()
    resolved = fs.resolve(ROOT)
    assert not isinstance(resolved, Absent)
    readable = resolved.probe(ReadableDirectoryCapability)
    assert isinstance(readable, ReadableDirectoryCapability)
    assert readable.names is POSIX_NAMES
    writable = resolved.probe(WritableDirectoryCapability)
    assert isinstance(writable, WritableDirectoryCapability)
    assert writable.create_exclusive is True


def test_probe_returns_unknown_for_capability_without_handler() -> None:
    resolved = make_fs().resolve(ROOT)
    assert not isinstance(resolved, Absent)
    assert resolved.probe(CustomCapability) is Unknown


def test_probe_missing_path_is_absent() -> None:
    absent = make_fs().resolve(FILE)
    assert isinstance(absent, Absent)
    assert isinstance(absent.error, InfFsNotFoundError)


def test_acquire_shares_file_root_and_resolve_is_independent() -> None:
    fs = make_fs()
    _create(fs)
    first_capability, second_capability = acquire[ReadableFileCapability, ReadableFileCapability](fs, FILE)
    assert first_capability.root is second_capability.root
    with first_capability as first:
        assert read_all(first) == b'hello'
    assert second_capability.pos == 5
    (third_capability,) = acquire[ReadableFileCapability](fs, FILE)
    assert third_capability.root is not first_capability.root
    assert third_capability.pos == 0


def test_sparse_write_extends_with_zeros() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[WritableFileCapability](fs, FILE)
    capability_object.root.f_pos = 10
    with capability_object as writable:
        writable.write(b'X')
    assert capability_object.pos == 11
    assert _read_file(fs) == b'hello\x00\x00\x00\x00\x00X'
    with stat_of(fs, FILE) as stat:
        assert stat.stat().size == 11


def test_mkdir_rmdir_and_detached_directory() -> None:
    fs = make_fs()
    with writable_directory(fs) as root:
        root.mkdir('sub')
    (sub_write_capability,) = acquire[WritableDirectoryCapability](fs, ROOT / 'sub')
    (sub_read_capability,) = acquire[ReadableDirectoryCapability](fs, ROOT / 'sub')
    with sub_write_capability as sub:
        sub.create('x.infd', b'1')
    with writable_directory(fs) as root:
        with pytest.raises(InfFsDirectoryNotEmptyError):
            root.rmdir('sub')
    with sub_write_capability as sub:
        sub.unlink('x.infd')
    with writable_directory(fs) as root:
        root.rmdir('sub')
    # 已打开的目录能力在 rmdir 后失效（POSIX：openat → ENOENT）
    with pytest.raises(InfFsNotFoundError):
        with sub_read_capability as sub_readable:
            tuple(sub_readable.entries())
    with pytest.raises(InfFsNotFoundError):
        with sub_write_capability as sub:
            sub.create('y.infd', b'2')
    assert 'sub' not in _names(fs)


def test_rename_moves_entry() -> None:
    fs = make_fs()
    _create(fs)
    with writable_directory(fs) as root:
        root.rename('a.infd', 'b.infd')
    assert _names(fs) == ['b.infd']
    assert _read_file(fs, StandardPath('/b.infd')) == b'hello'
    with writable_directory(fs) as root:
        with pytest.raises(InfFsNotFoundError):
            root.rename('missing', 'c.infd')


def test_replace_swaps_content_and_keeps_old_handles() -> None:
    fs = make_fs()
    _create(fs, 'a.infd', b'old')
    (old_capability,) = acquire[ReadableFileCapability](fs, FILE)
    with old_capability as old_handle:
        with writable_directory(fs) as root:
            root.replace('a.infd', b'new!')
        assert _read_file(fs) == b'new!'
        assert read_all(old_handle) == b'old'


def test_sync_capability_is_available() -> None:
    with sync_of(make_fs(), ROOT) as sync:
        sync.sync()


def test_acquire_dsl_over_memory_backend() -> None:
    fs = make_fs()
    _create(fs, 'a.infd', b'x')
    stat_capability, readable_capability = acquire[StatCapability, ReadableDirectoryCapability](fs, ROOT)
    with stat_capability as stat, readable_capability as readable:
        assert stat.stat().kind is FileKind.DIRECTORY
        assert [entry.name for entry in readable.entries()] == ['a.infd']


def test_readable_close_is_idempotent() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[ReadableFileCapability](fs, FILE)
    with capability_object as readable:
        assert read_all(readable) == b'hello'
    readable.close()
    readable.close()


def test_seek_supports_cur_and_rejects_invalid_positions() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[SeekableFileCapability](fs, FILE)
    assert capability_object.root.f_pos == 0
    assert capability_object.pos == 0
    with capability_object as seekable:
        assert seekable.seek(2, io.SEEK_SET) == 2
        assert seekable.seek(2, io.SEEK_CUR) == 4
        with pytest.raises(ValueError):
            seekable.seek(0, 999)
        with pytest.raises(ValueError):
            seekable.seek(-1, io.SEEK_SET)
    assert capability_object.pos == 4


def test_truncate_capability_exposes_root_and_pos() -> None:
    fs = make_fs()
    _create(fs)
    (capability_object,) = acquire[TruncateFileCapability](fs, FILE)
    assert capability_object.root.f_pos == 0
    assert capability_object.pos == 0
    with capability_object as truncate:
        truncate.truncate(3)


def test_wrong_kind_probe_returns_unsupported_and_rejects_child_of_file() -> None:
    fs = make_fs()
    _create(fs)
    resolved_root = fs.resolve(ROOT)
    resolved_file = fs.resolve(FILE)
    assert not isinstance(resolved_root, Absent)
    assert not isinstance(resolved_file, Absent)
    assert resolved_root.probe(SeekableFileCapability) is Unsupported
    assert resolved_root.probe(TruncateFileCapability) is Unsupported
    assert resolved_file.probe(ReadableDirectoryCapability) is Unsupported
    child = fs.resolve(StandardPath('/a.infd/child'))
    assert isinstance(child, Absent)
    assert isinstance(child.error, InfFsNotADirectoryError)


def test_writable_directory_error_paths() -> None:
    fs = make_fs()
    _create(fs)
    with writable_directory(fs) as root:
        root.mkdir('sub')
        with pytest.raises(InfFsAlreadyExistsError):
            root.mkdir('sub')
        with pytest.raises(InfFsIsADirectoryError):
            root.unlink('sub')
        with pytest.raises(InfFsIsADirectoryError):
            root.replace('sub', b'x')
        with pytest.raises(InfFsNotADirectoryError):
            root.rmdir('a.infd')
        with pytest.raises(InfFsNotFoundError):
            root.rmdir('missing')


def test_rename_edge_cases() -> None:
    fs = make_fs()
    _create(fs)
    with writable_directory(fs) as root:
        root.mkdir('dir')
        root.create('other', b'o')
        root.mkdir('full')
        root.mkdir('busy')
        with writable_directory(fs, ROOT / 'full') as full:
            full.create('x', b'')
        with writable_directory(fs, ROOT / 'busy') as busy:
            busy.create('y', b'')
        root.rename('a.infd', 'a.infd')
        assert 'a.infd' in _names(fs)
        with pytest.raises(InfFsIsADirectoryError):
            root.rename('a.infd', 'dir')
        with pytest.raises(InfFsNotADirectoryError):
            root.rename('dir', 'other')
        with pytest.raises(InfFsDirectoryNotEmptyError):
            root.rename('full', 'busy')
        root.rename('dir', 'renamed')
        assert 'renamed' in _names(fs)
