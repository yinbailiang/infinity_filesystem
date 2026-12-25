"""``openfs``：能力句柄到标准 IO 的适配与 OpenMode 语义。"""

from __future__ import annotations

import io
from collections.abc import Buffer, Generator
from contextlib import contextmanager
from types import TracebackType
from typing import TypeForm, cast

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
    StandardPath,
)
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    File,
    FileSystem,
    OpenMode,
    Resolved,
    Unknown,
    Unsupported,
    acquire,
    openfs,
    read_all,
    validate_open_mode,
)
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    POSIX_NAMES,
    NameSemantics,
    ReadableFileCapability,
    ReadableFileHandler,
    StatCapability,
    StatHandler,
    WritableDirectoryCapability,
    WritableFileCapability,
)

ROOT = StandardPath('/')
PATH = StandardPath('/a.infd')
NEW = StandardPath('/new.infd')


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    (capability_object,) = acquire[WritableDirectoryCapability](fs, ROOT)
    with capability_object as root:
        root.create('a.infd', b'hello')
    return fs


@contextmanager
def stat_of(fs: MemoryFileSystem, path: StandardPath) -> Generator[StatHandler, None, None]:
    (capability_object,) = acquire[StatCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_file(fs: MemoryFileSystem, path: StandardPath) -> Generator[ReadableFileHandler, None, None]:
    (capability_object,) = acquire[ReadableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


def test_openfs_reads_via_raw_io() -> None:
    handle = openfs(make_fs(), PATH)
    assert isinstance(handle, io.RawIOBase)
    assert handle.readable()
    assert not handle.writable()
    assert handle.seekable()
    assert handle.read(2) == b'he'
    assert handle.tell() == 2
    handle.seek(0)
    assert handle.read() == b'hello'


def test_openfs_seek_end_uses_stat_capability() -> None:
    handle = openfs(make_fs(), PATH)
    assert handle.seek(-2, io.SEEK_END) == 3
    assert handle.read() == b'lo'


def test_openfs_wraps_with_buffered_and_text_io() -> None:
    fs = make_fs()
    with openfs(fs, PATH) as raw:
        with io.TextIOWrapper(io.BufferedReader(raw), encoding='utf-8') as text:
            assert text.read() == 'hello'


def test_openfs_read_write_roundtrip() -> None:
    fs = make_fs()
    with openfs(fs, PATH, OpenMode.READ_WRITE) as handle:
        assert handle.writable()
        assert handle.seekable()
        assert handle.write(b'HE') == 2
        handle.seek(0)
        assert handle.read() == b'HEllo'


def test_openfs_write_truncate_creates_and_truncates() -> None:
    fs = MemoryFileSystem()
    with openfs(fs, NEW, OpenMode.WRITE_TRUNCATE) as handle:
        assert handle.write(b'abc') == 3
    with stat_of(fs, NEW) as stat:
        assert stat.stat().size == 3
    with openfs(fs, NEW, OpenMode.WRITE_TRUNCATE):
        pass
    with stat_of(fs, NEW) as stat:
        assert stat.stat().size == 0


def test_openfs_exclusive_create_rejects_existing() -> None:
    mode = OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE
    with pytest.raises(InfFsAlreadyExistsError):
        openfs(make_fs(), PATH, mode)


def test_openfs_append_writes_at_end() -> None:
    fs = make_fs()
    with openfs(fs, PATH, OpenMode.WRITE | OpenMode.APPEND) as handle:
        assert handle.write(b' world') == 6
    with readable_file(fs, PATH) as readable:
        assert read_all(readable) == b'hello world'


def test_openfs_rejects_directories() -> None:
    with pytest.raises(InfFsUnsupportedCapabilityError):
        openfs(MemoryFileSystem(), ROOT)


def test_openfs_flush_is_safe() -> None:
    with openfs(make_fs(), PATH) as handle:
        handle.flush()


class InMemoryReadHandler:
    def __init__(self, root: _MinimalInode, data: bytes) -> None:
        self._root = root
        self._data = data

    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        start = self._root.f_pos
        count = min(len(view), len(self._data) - start)
        if count <= 0:
            return 0
        view[:count] = self._data[start : start + count]
        self._root.f_pos = start + count
        return count

    def close(self) -> None:
        return None


class InMemoryReadCapability(ReadableFileCapability):
    def __init__(self, root: _MinimalInode, data: bytes) -> None:
        self._root = root
        self._data = data

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> ReadableFileHandler:
        return InMemoryReadHandler(self._root, self._data)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


class _MinimalInode:
    f_pos: int = 0

    @property
    def canonical_path(self) -> StandardPath:
        return PATH

    @property
    def name_semantics(self) -> NameSemantics:
        return POSIX_NAMES

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        if cast(type[Capability], capability) is ReadableFileCapability:
            return cast(CapabilityType, InMemoryReadCapability(self, b'hello'))
        return Unknown


class MinimalFileSystem:
    """只提供读能力的后端。"""

    def resolve(self, path: StandardPath) -> Resolved:
        return _MinimalInode()


def test_openfs_reads_without_seek_capability() -> None:
    handle = openfs(MinimalFileSystem(), PATH)
    assert handle.readable()
    assert not handle.writable()
    assert not handle.seekable()
    assert handle.read(2) == b'he'
    assert handle.read() == b'llo'
    with pytest.raises(io.UnsupportedOperation):
        handle.seek(0)


def test_openfs_requires_writable_capability_when_requested() -> None:
    with pytest.raises(InfFsUnknownCapabilityError):
        openfs(MinimalFileSystem(), PATH, OpenMode.READ_WRITE)


class _NoWriteFile:
    def __init__(self, inner: File) -> None:
        self._inner = inner

    @property
    def canonical_path(self) -> StandardPath:
        return self._inner.canonical_path

    @property
    def name_semantics(self) -> NameSemantics:
        return self._inner.name_semantics

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        if cast(type[Capability], capability) is WritableFileCapability:
            return Unsupported
        return self._inner.probe(capability)


class _NoWriteFileSystem:
    def __init__(self, inner: FileSystem) -> None:
        self._inner = inner

    def resolve(self, path: StandardPath) -> Resolved:
        resolved = self._inner.resolve(path)
        if isinstance(resolved, Absent):
            return resolved
        return _NoWriteFile(resolved)


def test_openfs_truncate_does_not_run_when_required_capability_missing() -> None:
    fs = make_fs()
    with pytest.raises(InfFsUnsupportedCapabilityError):
        openfs(_NoWriteFileSystem(fs), PATH, OpenMode.WRITE_TRUNCATE)
    with readable_file(fs, PATH) as readable:
        assert read_all(readable) == b'hello'


def test_validate_open_mode_rejects_invalid_combinations() -> None:
    validate_open_mode(OpenMode.READ)
    validate_open_mode(OpenMode.READ_WRITE)
    validate_open_mode(OpenMode.WRITE_TRUNCATE)
    validate_open_mode(OpenMode.APPEND_CREATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.READ | OpenMode.TRUNCATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.WRITE | OpenMode.APPEND | OpenMode.TRUNCATE)
    with pytest.raises(ValueError):
        validate_open_mode(OpenMode.WRITE | OpenMode.EXCLUSIVE)
    with pytest.raises(TypeError):
        validate_open_mode('r')
