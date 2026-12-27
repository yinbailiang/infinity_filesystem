"""后端通用语义契约：同一组断言对 Memory / Host 及挂载、策略组合严格锁定行为。"""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import ClassVar

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
    StandardPath,
)
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    FileSystem,
    Unknown,
    Unsupported,
    acquire,
    read_all,
)
from infinity_filesystem.filesystem.backend import (
    Access,
    HostDirectory,
    MemoryFileSystem,
    MountTable,
    PolicyFileSystem,
    PolicyRule,
)
from infinity_filesystem.filesystem.capabilities import (
    ClockKind,
    FileInfo,
    FileKind,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
    WritableFileCapability,
    WritableMountCapability,
)
from infinity_filesystem.filesystem.protocol import CapabilityHandler

ROOT = StandardPath('/')
MOUNT_POINT = StandardPath('/data')


class ProbeCapability(Capability):
    """后端不认识的探针能力。"""

    kind: ClassVar[str] = 'semantics-probe'

    def __enter__(self) -> CapabilityHandler:
        raise NotImplementedError

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


@dataclass(frozen=True)
class SemanticTarget:
    """参数化语义目标：文件系统、测试根路径与平台能力标志。"""

    file_system: FileSystem
    root: StandardPath
    # POSIX fd→inode 旧句柄与目录覆盖 rename 语义（Windows 路径回退不成立）
    posix_semantics: bool
    # rmdir 后已持句柄的枚举 / stat 语义（仅 Linux 实测）
    detached_handle: bool


def _mounted(base: SemanticTarget) -> SemanticTarget:
    table = MountTable()
    (capability,) = acquire[WritableMountCapability](table, ROOT)
    with capability as mounter:
        mounter.mount('data', base.file_system, False)
    return SemanticTarget(table, MOUNT_POINT, base.posix_semantics, base.detached_handle)


def _policy(base: SemanticTarget) -> SemanticTarget:
    file_system = PolicyFileSystem(
        base.file_system,
        [PolicyRule('/', Access.READ_WRITE), PolicyRule('/**', Access.READ_WRITE)],
        default=Access.NONE,
    )
    return SemanticTarget(file_system, base.root, base.posix_semantics, base.detached_handle)


@pytest.fixture(params=['memory', 'host', 'mounted-memory', 'mounted-host', 'policy-memory', 'policy-host'])
def target(request: pytest.FixtureRequest, tmp_path: Path) -> SemanticTarget:
    variant: str = request.param
    if variant.endswith('memory'):
        base = SemanticTarget(MemoryFileSystem(), ROOT, posix_semantics=True, detached_handle=True)
    else:
        root = tmp_path / f'{variant}-root'
        root.mkdir()
        base = SemanticTarget(
            HostDirectory(root),
            ROOT,
            posix_semantics=os.name != 'nt',
            detached_handle=sys.platform.startswith('linux'),
        )
    if variant.startswith('mounted'):
        return _mounted(base)
    if variant.startswith('policy'):
        return _policy(base)
    return base


def _path(target: SemanticTarget, *segments: str) -> StandardPath:
    path = target.root
    for segment in segments:
        path = path / segment
    return path


@contextmanager
def _writable_directory(
    target: SemanticTarget, path: StandardPath | None = None
) -> Generator[WritableDirectoryHandler, None, None]:
    (capability,) = acquire[WritableDirectoryCapability](target.file_system, target.root if path is None else path)
    with capability as handler:
        yield handler


@contextmanager
def _readable_directory(
    target: SemanticTarget, path: StandardPath | None = None
) -> Generator[ReadableDirectoryHandler, None, None]:
    (capability,) = acquire[ReadableDirectoryCapability](target.file_system, target.root if path is None else path)
    with capability as handler:
        yield handler


@contextmanager
def _readable_file(target: SemanticTarget, path: StandardPath) -> Generator[ReadableFileHandler, None, None]:
    (capability,) = acquire[ReadableFileCapability](target.file_system, path)
    with capability as handler:
        yield handler


def _create_file(target: SemanticTarget, name: str = 'a.infd', data: bytes = b'hello') -> StandardPath:
    path = _path(target, name)
    with _writable_directory(target) as directory:
        directory.create(name, data)
    return path


def _read_file(target: SemanticTarget, path: StandardPath) -> bytes:
    with _readable_file(target, path) as readable:
        return read_all(readable)


def _stat_info(target: SemanticTarget, path: StandardPath) -> FileInfo:
    (capability,) = acquire[StatCapability](target.file_system, path)
    with capability as stat:
        return stat.stat()


def _names(target: SemanticTarget, path: StandardPath | None = None) -> list[str]:
    with _readable_directory(target, path) as readable:
        return [entry.name for entry in readable.entries()]


@contextmanager
def _raises_with_path(expected: type[InfFsError], path: StandardPath) -> Generator[None, None, None]:
    with pytest.raises(expected) as excinfo:
        yield
    assert excinfo.value.path == path


def test_resolve_semantics(target: SemanticTarget) -> None:
    file_system = target.file_system
    relative = file_system.resolve(StandardPath('relative'))
    assert isinstance(relative, Absent)
    assert isinstance(relative.error, InfFsInvalidPathError)
    escaped = file_system.resolve(StandardPath('/../escape'))
    assert isinstance(escaped, Absent)
    assert isinstance(escaped.error, InfFsInvalidPathError)
    missing = file_system.resolve(_path(target, 'missing'))
    assert isinstance(missing, Absent)
    assert isinstance(missing.error, InfFsNotFoundError)

    file = _create_file(target)
    resolved = file_system.resolve(file)
    assert not isinstance(resolved, Absent)
    assert resolved.canonical_path == file
    folded = resolved.name_semantics.fold('a.infd')
    assert folded and resolved.name_semantics.fold(folded) == folded
    child = file_system.resolve(file / 'child')
    assert isinstance(child, Absent)
    assert isinstance(child.error, InfFsNotADirectoryError)


def test_probe_semantics(target: SemanticTarget) -> None:
    file = _create_file(target)
    resolved_root = target.file_system.resolve(target.root)
    resolved_file = target.file_system.resolve(file)
    assert not isinstance(resolved_root, Absent)
    assert not isinstance(resolved_file, Absent)
    assert resolved_root.probe(ProbeCapability) is Unknown
    assert resolved_file.probe(ProbeCapability) is Unknown
    assert resolved_root.probe(ReadableFileCapability) is Unsupported
    assert resolved_root.probe(WritableFileCapability) is Unsupported
    assert resolved_file.probe(ReadableDirectoryCapability) is Unsupported
    assert resolved_file.probe(WritableDirectoryCapability) is Unsupported
    assert isinstance(resolved_root.probe(StatCapability), StatCapability)
    assert isinstance(resolved_root.probe(ReadableDirectoryCapability), ReadableDirectoryCapability)
    assert isinstance(resolved_root.probe(WritableDirectoryCapability), WritableDirectoryCapability)
    assert isinstance(resolved_file.probe(ReadableFileCapability), ReadableFileCapability)
    assert isinstance(resolved_file.probe(WritableFileCapability), WritableFileCapability)
    assert isinstance(resolved_file.probe(SeekableFileCapability), SeekableFileCapability)
    assert isinstance(resolved_file.probe(TruncateFileCapability), TruncateFileCapability)
    assert isinstance(resolved_file.probe(SyncCapability), SyncCapability)


def test_acquire_error_semantics(target: SemanticTarget) -> None:
    file_system = target.file_system
    with _raises_with_path(InfFsNotFoundError, _path(target, 'missing')):
        acquire[StatCapability](file_system, _path(target, 'missing'))
    with _raises_with_path(InfFsUnknownCapabilityError, target.root):
        acquire[ProbeCapability](file_system, target.root)
    with _raises_with_path(InfFsUnsupportedCapabilityError, target.root):
        acquire[ReadableFileCapability](file_system, target.root)
    file = _create_file(target)
    with _raises_with_path(InfFsUnsupportedCapabilityError, file):
        acquire[ReadableDirectoryCapability](file_system, file)
    with _raises_with_path(InfFsUnsupportedCapabilityError, target.root):
        acquire[WritableFileCapability](file_system, target.root)


def test_stat_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'hello')
    (stat_capability,) = acquire[StatCapability](target.file_system, file)
    assert stat_capability.mtime is not None
    assert stat_capability.mtime.clock is ClockKind.WALL
    assert stat_capability.mtime.resolution_ns is not None
    assert stat_capability.mtime.resolution_ns > 0
    info = _stat_info(target, file)
    assert info.name == 'a.infd'
    assert info.kind is FileKind.FILE
    assert info.size == 5
    assert isinstance(info.mtime_ns, int)

    root_info = _stat_info(target, target.root)
    assert root_info.name == ''
    assert root_info.kind is FileKind.DIRECTORY
    assert root_info.size is None
    assert isinstance(root_info.mtime_ns, int)

    with _writable_directory(target) as directory:
        directory.mkdir('sub')
    directory_info = _stat_info(target, _path(target, 'sub'))
    assert directory_info.name == 'sub'
    assert directory_info.kind is FileKind.DIRECTORY
    assert directory_info.size is None

    before = info.mtime_ns
    assert before is not None
    (writable_capability,) = acquire[WritableFileCapability](target.file_system, file)
    with writable_capability as writable:
        writable.append(b'!')
    after = _stat_info(target, file).mtime_ns
    assert after is not None and after >= before


def test_file_io_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'hello')
    (readable_capability,) = acquire[ReadableFileCapability](target.file_system, file)
    assert readable_capability.pos == 0
    with readable_capability as readable:
        buffer = bytearray(2)
        assert readable.readinto(buffer) == 2
        assert bytes(buffer) == b'he'
        assert readable_capability.pos == 2
        assert read_all(readable) == b'llo'
        assert readable.readinto(bytearray(1)) == 0
    assert readable_capability.pos == 5

    seekable_capability, writable_capability = acquire[SeekableFileCapability, WritableFileCapability](
        target.file_system, file
    )
    assert seekable_capability.pos == 0
    with seekable_capability as seekable:
        assert seekable.tell() == 0
        assert seekable.seek(2, io.SEEK_SET) == 2
        assert seekable.seek(1, io.SEEK_CUR) == 3
        assert seekable.seek(-1, io.SEEK_END) == 4
        with pytest.raises(ValueError):
            seekable.seek(0, 999)
        with pytest.raises(ValueError):
            seekable.seek(-1, io.SEEK_SET)
    assert seekable_capability.pos == 4
    with writable_capability as writable:
        assert writable.write(b'XX') == 2
    assert writable_capability.pos == 6
    assert _read_file(target, file) == b'hellXX'

    (append_capability,) = acquire[WritableFileCapability](target.file_system, file)
    with append_capability as writable:
        assert writable.append(b'!') == 1
    assert append_capability.pos == 7
    assert _read_file(target, file) == b'hellXX!'

    seekable_capability, writable_capability = acquire[SeekableFileCapability, WritableFileCapability](
        target.file_system, file
    )
    with seekable_capability as seekable:
        assert seekable.seek(10, io.SEEK_SET) == 10
    with writable_capability as writable:
        assert writable.write(b'Z') == 1
    assert _read_file(target, file) == b'hellXX!\x00\x00\x00Z'

    seekable_capability, readable_capability = acquire[SeekableFileCapability, ReadableFileCapability](
        target.file_system, file
    )
    with seekable_capability as seekable:
        assert seekable.seek(100, io.SEEK_SET) == 100
    with readable_capability as readable:
        assert readable.readinto(bytearray(4)) == 0


def test_truncate_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'hello')
    (truncate_capability,) = acquire[TruncateFileCapability](target.file_system, file)
    with truncate_capability as truncate:
        truncate.truncate(2)
        assert _read_file(target, file) == b'he'
        truncate.truncate(4)
        assert _read_file(target, file) == b'he\x00\x00'
        with pytest.raises(ValueError):
            truncate.truncate(-1)

    seekable_capability, truncate_capability = acquire[SeekableFileCapability, TruncateFileCapability](
        target.file_system, file
    )
    with seekable_capability as seekable:
        assert seekable.seek(3, io.SEEK_SET) == 3
    with truncate_capability as truncate:
        truncate.truncate(1)
    assert truncate_capability.pos == 3


def test_position_sharing_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'hello')
    first, second = acquire[ReadableFileCapability, ReadableFileCapability](target.file_system, file)
    assert first.pos == 0
    assert second.pos == 0
    with first as readable:
        assert read_all(readable) == b'hello'
    assert second.pos == 5
    with second as readable:
        assert readable.readinto(bytearray(2)) == 0
    (third,) = acquire[ReadableFileCapability](target.file_system, file)
    assert third.pos == 0


def test_handler_lifetime_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'hello')

    (readable_capability,) = acquire[ReadableFileCapability](target.file_system, file)
    with readable_capability as readable:
        assert read_all(readable) == b'hello'
    with pytest.raises(ValueError):
        readable.readinto(bytearray(1))

    (writable_capability,) = acquire[WritableFileCapability](target.file_system, file)
    with writable_capability as writable:
        assert writable.write(b'HE') == 2
    with pytest.raises(ValueError):
        writable.write(b'x')
    with pytest.raises(ValueError):
        writable.append(b'x')

    (truncate_capability,) = acquire[TruncateFileCapability](target.file_system, file)
    with truncate_capability as truncate:
        truncate.truncate(1)
    with pytest.raises(ValueError):
        truncate.truncate(1)

    (sync_capability,) = acquire[SyncCapability](target.file_system, file)
    with sync_capability as sync:
        sync.sync()
    with pytest.raises(ValueError):
        sync.sync()


def test_directory_entries_semantics(target: SemanticTarget) -> None:
    (readable_capability,) = acquire[ReadableDirectoryCapability](target.file_system, target.root)
    (writable_capability,) = acquire[WritableDirectoryCapability](target.file_system, target.root)
    assert readable_capability.names is writable_capability.names
    assert writable_capability.create_exclusive is True
    with writable_capability as directory:
        directory.create('z.txt', b'z')
        directory.create('a.infd', b'hello')
        directory.mkdir('sub')
    with readable_capability as readable:
        entries = tuple(readable.entries())
    assert [entry.name for entry in entries] == ['a.infd', 'sub', 'z.txt']
    assert [entry.kind for entry in entries] == [FileKind.FILE, FileKind.DIRECTORY, FileKind.FILE]

    resolved = target.file_system.resolve(_path(target, 'sub'))
    assert not isinstance(resolved, Absent)
    assert resolved.name_semantics is readable_capability.names


def test_create_and_mkdir_error_semantics(target: SemanticTarget) -> None:
    _create_file(target)
    with _writable_directory(target) as directory:
        with _raises_with_path(InfFsAlreadyExistsError, _path(target, 'a.infd')):
            directory.create('a.infd', b'')
        with _raises_with_path(InfFsAlreadyExistsError, _path(target, 'a.infd')):
            directory.mkdir('a.infd')
        directory.mkdir('sub')
        with _raises_with_path(InfFsAlreadyExistsError, _path(target, 'sub')):
            directory.create('sub', b'')
        with _raises_with_path(InfFsAlreadyExistsError, _path(target, 'sub')):
            directory.mkdir('sub')
        with _raises_with_path(InfFsInvalidPathError, _path(target, 'nested/name')):
            directory.create('nested/name', b'')
        with _raises_with_path(InfFsInvalidPathError, _path(target, '..')):
            directory.mkdir('..')
        with _raises_with_path(InfFsInvalidPathError, _path(target)):
            directory.create('', b'')


def test_remove_and_replace_error_semantics(target: SemanticTarget) -> None:
    file = _create_file(target, data=b'old')
    with _writable_directory(target) as directory:
        directory.mkdir('sub')
        with _raises_with_path(InfFsNotFoundError, _path(target, 'missing')):
            directory.unlink('missing')
        with _raises_with_path(InfFsIsADirectoryError, _path(target, 'sub')):
            directory.unlink('sub')
        with _raises_with_path(InfFsIsADirectoryError, _path(target, 'sub')):
            directory.replace('sub', b'x')
        with _raises_with_path(InfFsNotADirectoryError, _path(target, 'a.infd')):
            directory.rmdir('a.infd')
        with _raises_with_path(InfFsNotFoundError, _path(target, 'missing')):
            directory.rmdir('missing')
        with _writable_directory(target, _path(target, 'sub')) as sub:
            sub.create('x.txt', b'x')
        with _raises_with_path(InfFsDirectoryNotEmptyError, _path(target, 'sub')):
            directory.rmdir('sub')

    (old_capability,) = acquire[ReadableFileCapability](target.file_system, file)
    with _writable_directory(target) as directory:
        directory.replace('a.infd', b'new!')
        directory.replace('fresh.infd', b'fresh')
    assert _read_file(target, file) == b'new!'
    assert _read_file(target, _path(target, 'fresh.infd')) == b'fresh'
    if target.posix_semantics:
        with old_capability as old_handle:
            assert read_all(old_handle) == b'old'


def test_rename_semantics(target: SemanticTarget) -> None:
    _create_file(target, data=b'hello')
    with _writable_directory(target) as directory:
        directory.mkdir('sub')
        directory.create('other', b'o')
        directory.rename('a.infd', 'a.infd')
        assert _names(target) == ['a.infd', 'other', 'sub']
        with _raises_with_path(InfFsNotFoundError, _path(target, 'missing')):
            directory.rename('missing', 'other')
        with _raises_with_path(InfFsInvalidPathError, _path(target, 'nested/name')):
            directory.rename('a.infd', 'nested/name')
        directory.rename('a.infd', 'renamed')
        directory.create('target.infd', b'old')
        directory.rename('renamed', 'target.infd')
        assert _names(target) == ['other', 'sub', 'target.infd']
    assert _read_file(target, _path(target, 'target.infd')) == b'hello'

    if not target.posix_semantics:
        return  # Windows 路径回退的目录覆盖与 errno 映射语义不在本契约内
    with _writable_directory(target) as directory:
        directory.mkdir('empty')
        with pytest.raises(InfFsIsADirectoryError):
            directory.rename('target.infd', 'empty')
        with pytest.raises(InfFsNotADirectoryError):
            directory.rename('empty', 'other')
        directory.rename('sub', 'empty')
        directory.mkdir('full')
        directory.mkdir('busy')
    with _writable_directory(target, _path(target, 'full')) as full:
        full.create('x.txt', b'x')
    with _writable_directory(target, _path(target, 'busy')) as busy:
        busy.create('y.txt', b'y')
    assert 'sub' not in _names(target)
    assert _names(target).count('empty') == 1
    with _writable_directory(target) as directory:
        with pytest.raises(InfFsDirectoryNotEmptyError):
            directory.rename('full', 'busy')


def test_detached_directory_handle_semantics(target: SemanticTarget) -> None:
    if not target.detached_handle:
        pytest.skip('该平台未验证已删除目录 fd 的枚举与元数据语义')
    with _writable_directory(target) as directory:
        directory.mkdir('sub')
    sub = _path(target, 'sub')
    writable_capability, readable_capability, stat_capability = acquire[
        WritableDirectoryCapability, ReadableDirectoryCapability, StatCapability
    ](target.file_system, sub)
    with _writable_directory(target) as directory:
        directory.rmdir('sub')
    assert isinstance(target.file_system.resolve(sub), Absent)
    with readable_capability as readable:
        assert tuple(readable.entries()) == ()
    with stat_capability as stat:
        assert stat.stat().kind is FileKind.DIRECTORY
    with pytest.raises(InfFsNotFoundError):
        with writable_capability as writable:
            writable.create('x.txt', b'x')


def test_acquired_file_capabilities_survive_unlink(target: SemanticTarget) -> None:
    if not target.posix_semantics:
        pytest.skip('Windows 路径回退在进入时按路径重新打开，旧句柄语义不成立')
    file = _create_file(target, data=b'old')
    (
        readable_capability,
        writable_capability,
        seekable_capability,
        truncate_capability,
        stat_capability,
    ) = acquire[
        ReadableFileCapability,
        WritableFileCapability,
        SeekableFileCapability,
        TruncateFileCapability,
        StatCapability,
    ](target.file_system, file)
    with _writable_directory(target) as directory:
        directory.unlink('a.infd')
    assert isinstance(target.file_system.resolve(file), Absent)
    with readable_capability as readable:
        assert read_all(readable) == b'old'
    with stat_capability as stat:
        assert stat.stat().size == 3
    with truncate_capability as truncate:
        truncate.truncate(1)
    with stat_capability as stat:
        assert stat.stat().size == 1
    with seekable_capability as seekable:
        assert seekable.seek(0, io.SEEK_SET) == 0
    with readable_capability as readable:
        assert read_all(readable) == b'o'
    with writable_capability as writable:
        assert writable.write(b'X') == 1
    with stat_capability as stat:
        assert stat.stat().size == 2


def test_sync_semantics(target: SemanticTarget) -> None:
    file = _create_file(target)
    (sync_capability,) = acquire[SyncCapability](target.file_system, file)
    with sync_capability as sync:
        sync.sync()
