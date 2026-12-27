"""HostDirectory 后端：能力行为、错误映射与根内收容。"""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest

from infinity_filesystem import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsUnsupportedCapabilityError,
    StandardPath,
    host_mtime_resolution_ns,
)
from infinity_filesystem.filesystem import Absent, Unsupported, acquire, read_all, walk
from infinity_filesystem.filesystem.backend import HostDirectory
from infinity_filesystem.filesystem.capabilities import (
    AclReadCapability,
    AclWriteCapability,
    ClockKind,
    FileKind,
    PosixModeReadCapability,
    PosixModeReadHandler,
    PosixModeWriteCapability,
    PosixModeWriteHandler,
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


def make_fs(tmp_path: Path) -> HostDirectory:
    return HostDirectory(tmp_path)


@contextmanager
def readable_file(fs: HostDirectory, path: StandardPath = FILE) -> Generator[ReadableFileHandler, None, None]:
    (capability_object,) = acquire[ReadableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def writable_file(fs: HostDirectory, path: StandardPath = FILE) -> Generator[WritableFileHandler, None, None]:
    (capability_object,) = acquire[WritableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def seekable_file(fs: HostDirectory, path: StandardPath = FILE) -> Generator[SeekableFileHandler, None, None]:
    (capability_object,) = acquire[SeekableFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def truncate_file(fs: HostDirectory, path: StandardPath = FILE) -> Generator[TruncateFileHandler, None, None]:
    (capability_object,) = acquire[TruncateFileCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def readable_directory(fs: HostDirectory, path: StandardPath = ROOT) -> Generator[ReadableDirectoryHandler, None, None]:
    (capability_object,) = acquire[ReadableDirectoryCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def writable_directory(fs: HostDirectory, path: StandardPath = ROOT) -> Generator[WritableDirectoryHandler, None, None]:
    (capability_object,) = acquire[WritableDirectoryCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def stat_of(fs: HostDirectory, path: StandardPath = FILE) -> Generator[StatHandler, None, None]:
    (capability_object,) = acquire[StatCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def sync_of(fs: HostDirectory, path: StandardPath = FILE) -> Generator[SyncHandler, None, None]:
    (capability_object,) = acquire[SyncCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def posix_mode_read(fs: HostDirectory, path: StandardPath = FILE) -> Generator[PosixModeReadHandler, None, None]:
    (capability_object,) = acquire[PosixModeReadCapability](fs, path)
    with capability_object as handler:
        yield handler


@contextmanager
def posix_mode_write(fs: HostDirectory, path: StandardPath = FILE) -> Generator[PosixModeWriteHandler, None, None]:
    (capability_object,) = acquire[PosixModeWriteCapability](fs, path)
    with capability_object as handler:
        yield handler


def create_file(fs: HostDirectory, path: StandardPath = FILE, data: bytes = b'hello') -> None:
    with writable_directory(fs, path.parent) as directory:
        directory.create(path.name, data)


def read_file(fs: HostDirectory, path: StandardPath = FILE) -> bytes:
    with readable_file(fs, path) as handle:
        return read_all(handle)


def test_create_write_read_roundtrip(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    assert read_file(fs) == b'hello'
    seekable_capability, writable_capability = acquire[SeekableFileCapability, WritableFileCapability](fs, FILE)
    with seekable_capability as seekable:
        assert seekable.seek(1, os.SEEK_SET) == 1
    with writable_capability as writable:
        assert writable.write(b'EY') == 2
    assert writable_capability.pos == 3
    assert read_file(fs) == b'hEYlo'
    (stat_capability,) = acquire[StatCapability](fs, FILE)
    assert stat_capability.mtime is not None
    assert stat_capability.mtime.clock is ClockKind.WALL
    with stat_capability as stat:
        info = stat.stat()
    assert info.kind is FileKind.FILE
    assert info.size == 5
    assert info.mtime_ns is not None


def test_append_and_truncate(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (capability_object,) = acquire[WritableFileCapability](fs, FILE)
    with capability_object as writable:
        assert writable.append(b'!') == 1
    assert capability_object.pos == 6
    assert read_file(fs) == b'hello!'
    with truncate_file(fs) as truncate:
        truncate.truncate(2)
    assert read_file(fs) == b'he'


def test_seek_capability_positions_file(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (capability_object,) = acquire[SeekableFileCapability](fs, FILE)
    with capability_object as seekable:
        assert seekable.seek(-2, os.SEEK_END) == 3
    assert capability_object.pos == 3


def test_iterdir_and_walk(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with writable_directory(fs) as root:
        root.mkdir('sub')
    with readable_directory(fs) as readable:
        entries = list(readable.entries())
    assert [entry.name for entry in entries] == ['a.infd', 'sub']
    assert [entry.kind for entry in entries] == [FileKind.FILE, FileKind.DIRECTORY]
    seen = {(str(path), entry.name) for path, entry in walk(fs, ROOT)}
    assert seen == {('/', 'a.infd'), ('/', 'sub')}


@pytest.mark.skipif(os.name == 'nt', reason='Windows 不允许替换仍被打开的旧文件')
def test_rename_and_replace_keep_old_handles(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (old_capability,) = acquire[ReadableFileCapability](fs, FILE)
    with old_capability as old_handle:
        with writable_directory(fs) as root:
            root.rename('a.infd', 'b.infd')
        assert read_file(fs, StandardPath('/b.infd')) == b'hello'
        with writable_directory(fs) as root:
            root.replace('b.infd', b'new!')
        assert read_file(fs, StandardPath('/b.infd')) == b'new!'
        assert read_all(old_handle) == b'hello'


@pytest.mark.skipif(os.name == 'nt', reason='POSIX mode 语义')
def test_posix_mode_read_write_roundtrip(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with posix_mode_read(fs) as reader:
        assert reader.read_mode() == (tmp_path / 'a.infd').stat().st_mode & 0o7777
        with posix_mode_write(fs) as writer:
            writer.chmod(0o640)
        assert (tmp_path / 'a.infd').stat().st_mode & 0o777 == 0o640
        assert reader.read_mode() == 0o640


def test_acl_capabilities_are_unsupported(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    resolved = fs.resolve(FILE)
    assert not isinstance(resolved, Absent)
    assert resolved.probe(AclReadCapability) is Unsupported
    assert resolved.probe(AclWriteCapability) is Unsupported
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[AclReadCapability](fs, FILE)


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义（root 不受限制）')
def test_write_capabilities_rejected_without_permission(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    os.chmod(tmp_path / 'a.infd', 0o400)
    resolved_file = fs.resolve(FILE)
    assert not isinstance(resolved_file, Absent)
    assert resolved_file.probe(WritableFileCapability) is Unsupported
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[WritableFileCapability](fs, FILE)
    os.chmod(tmp_path, 0o500)
    resolved_root = fs.resolve(ROOT)
    assert not isinstance(resolved_root, Absent)
    assert resolved_root.probe(WritableDirectoryCapability) is Unsupported
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[WritableDirectoryCapability](fs, ROOT)


def test_acquire_returns_unactivated_capabilities(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    readable_capability, stat_capability = acquire[ReadableFileCapability, StatCapability](fs, FILE)
    assert readable_capability.pos == 0
    assert stat_capability.mtime is not None
    with readable_capability as readable, stat_capability as stat:
        assert read_all(readable) == b'hello'
        assert stat.stat().size == 5
    with pytest.raises(ValueError):
        read_all(readable)
    (directory_capability,) = acquire[WritableDirectoryCapability](fs, ROOT)
    names = directory_capability.names
    assert directory_capability.create_exclusive is True
    (read_directory_capability,) = acquire[ReadableDirectoryCapability](fs, ROOT)
    assert read_directory_capability.names is names


def test_exit_stack_manages_capability_lifecycle(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (capability_object,) = acquire[ReadableFileCapability](fs, FILE)
    with ExitStack() as stack:
        readable = stack.enter_context(capability_object)
        assert not hasattr(readable, 'close')
        assert read_all(readable) == b'hello'
    with pytest.raises(ValueError):
        read_all(readable)


@pytest.mark.skipif(os.name == 'nt', reason='Windows 不允许重命名仍被打开的文件')
def test_sync_is_fd_bound(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (capability_object,) = acquire[SyncCapability](fs, FILE)
    with capability_object as sync:
        with writable_directory(fs) as root:
            root.rename('a.infd', 'b.infd')
        sync.sync()  # 仍指向旧 inode，不因路径改名而失效
    with sync_of(fs, StandardPath('/b.infd')) as sync:
        sync.sync()


def test_sync_file_capability_is_available_on_every_platform(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with sync_of(fs, FILE) as sync:
        sync.sync()


@pytest.mark.skipif(os.name != 'nt', reason='Windows 不支持 POSIX 权限与目录 fsync')
def test_windows_unsupported_capabilities(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    resolved_file = fs.resolve(FILE)
    resolved_root = fs.resolve(ROOT)
    assert not isinstance(resolved_file, Absent)
    assert not isinstance(resolved_root, Absent)
    assert resolved_file.probe(PosixModeReadCapability) is Unsupported
    assert resolved_file.probe(PosixModeWriteCapability) is Unsupported
    assert resolved_root.probe(SyncCapability) is Unsupported


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义（root 不受限制）')
def test_sync_supports_write_only_file(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    os.chmod(tmp_path / 'a.infd', 0o200)
    with sync_of(fs) as sync:
        sync.sync()


@pytest.mark.skipif(os.name == 'nt', reason='Windows 不支持目录 fsync')
def test_sync_directory_persists_entries(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with sync_of(fs, ROOT) as sync:
        sync.sync()


def test_error_mapping(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    with pytest.raises(InfFsNotFoundError):
        acquire[ReadableFileCapability](fs, FILE)
    create_file(fs)
    with writable_directory(fs) as root:
        with pytest.raises(InfFsAlreadyExistsError):
            root.create('a.infd', b'')
        root.mkdir('sub')
        with pytest.raises(InfFsAlreadyExistsError):
            root.mkdir('sub')
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[ReadableFileCapability](fs, StandardPath('/sub'))
    with writable_directory(fs, StandardPath('/sub')) as sub:
        sub.create('x.infd', b'')
    with writable_directory(fs) as root:
        with pytest.raises(InfFsDirectoryNotEmptyError):
            root.rmdir('sub')
        with pytest.raises(InfFsIsADirectoryError):
            root.unlink('sub')
        with pytest.raises(InfFsNotADirectoryError):
            root.rmdir('a.infd')


def test_replace_and_rename_without_open_handles(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with writable_directory(fs) as root:
        root.replace('a.infd', b'new!')
        root.replace('fresh.infd', b'fresh')
        root.rename('a.infd', 'b.infd')
    assert read_file(fs, StandardPath('/b.infd')) == b'new!'
    assert read_file(fs, StandardPath('/fresh.infd')) == b'fresh'
    with pytest.raises(InfFsNotFoundError):
        read_file(fs, FILE)
    with writable_directory(fs) as root:
        root.mkdir('sub')
        with pytest.raises(InfFsIsADirectoryError):
            root.replace('sub', b'x')


def test_capability_probes_return_unsupported_for_wrong_node_kind(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with writable_directory(fs) as root:
        root.mkdir('sub')
    resolved_file = fs.resolve(FILE)
    resolved_dir = fs.resolve(StandardPath('/sub'))
    assert not isinstance(resolved_file, Absent)
    assert not isinstance(resolved_dir, Absent)
    assert resolved_dir.probe(WritableFileCapability) is Unsupported
    assert resolved_dir.probe(SeekableFileCapability) is Unsupported
    assert resolved_dir.probe(TruncateFileCapability) is Unsupported
    assert resolved_file.probe(ReadableDirectoryCapability) is Unsupported
    assert resolved_file.probe(WritableDirectoryCapability) is Unsupported


def test_directory_name_validation_and_missing_entries(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    with writable_directory(fs) as root:
        with pytest.raises(InfFsInvalidPathError):
            root.create('nested/name', b'')
        with pytest.raises(InfFsInvalidPathError):
            root.rename('a.infd', 'nested/name')
        with pytest.raises(InfFsNotFoundError):
            root.unlink('missing')
        with pytest.raises(InfFsNotFoundError):
            root.rename('missing', 'other')
        with pytest.raises(InfFsNotFoundError):
            root.rmdir('missing')


def test_resolve_rejects_child_of_file_and_missing(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    child = fs.resolve(StandardPath('/a.infd/child'))
    assert isinstance(child, Absent)
    assert isinstance(child.error, InfFsNotADirectoryError)
    missing = fs.resolve(StandardPath('/missing'))
    assert isinstance(missing, Absent)
    assert isinstance(missing.error, InfFsNotFoundError)


def test_host_directory_requires_directory_root(tmp_path: Path) -> None:
    with pytest.raises(InfFsNotFoundError):
        HostDirectory(tmp_path / 'missing')


@pytest.mark.skipif(os.name == 'nt', reason='POSIX fd 语义：获取时已打开 fd')
def test_resolved_file_holds_fd_before_probe(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    resolved = fs.resolve(FILE)
    assert not isinstance(resolved, Absent)
    (tmp_path / 'a.infd').unlink()
    capability = resolved.probe(ReadableFileCapability)
    assert isinstance(capability, ReadableFileCapability)
    with capability as readable:
        assert read_all(readable) == b'hello'


@pytest.mark.skipif(os.name == 'nt', reason='POSIX fd 语义：获取时已打开 fd')
def test_acquired_fd_survives_unlink(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (readable_capability,) = acquire[ReadableFileCapability](fs, FILE)
    (writable_capability,) = acquire[WritableFileCapability](fs, FILE)
    (truncate_capability,) = acquire[TruncateFileCapability](fs, FILE)
    (stat_capability,) = acquire[StatCapability](fs, FILE)
    (tmp_path / 'a.infd').unlink()
    with readable_capability as readable:
        assert read_all(readable) == b'hello'
    with writable_capability as writable:
        assert writable.write(b'X') == 1
    with stat_capability as stat:
        assert stat.stat().size == 5
    with truncate_capability as truncate:
        truncate.truncate(0)


@pytest.mark.skipif(os.name != 'nt', reason='Windows 路径回退在进入时打开文件')
def test_capability_enter_maps_missing_file_errors(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (readable_capability,) = acquire[ReadableFileCapability](fs, FILE)
    (writable_capability,) = acquire[WritableFileCapability](fs, FILE)
    (truncate_capability,) = acquire[TruncateFileCapability](fs, FILE)
    (stat_capability,) = acquire[StatCapability](fs, FILE)
    (tmp_path / 'a.infd').unlink()
    with pytest.raises(InfFsNotFoundError):
        with readable_capability:
            pass
    with pytest.raises(InfFsNotFoundError):
        with writable_capability:
            pass
    with pytest.raises(InfFsNotFoundError):
        with truncate_capability:
            pass
    with pytest.raises(InfFsNotFoundError):
        with stat_capability as stat:
            stat.stat()


def test_seek_and_truncate_reject_invalid_arguments(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (seek_capability,) = acquire[SeekableFileCapability](fs, FILE)
    with seek_capability as seekable:
        assert seekable.seek(1, os.SEEK_SET) == 1
        assert seekable.seek(1, os.SEEK_CUR) == 2
        with pytest.raises(ValueError):
            seekable.seek(0, 999)
        with pytest.raises(ValueError):
            seekable.seek(-1, os.SEEK_SET)
    with truncate_file(fs) as truncate:
        with pytest.raises(ValueError):
            truncate.truncate(-1)


def test_path_containment(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    with pytest.raises(InfFsInvalidPathError):
        acquire[StatCapability](fs, StandardPath('/../etc/passwd'))
    with pytest.raises(InfFsInvalidPathError):
        acquire[StatCapability](fs, StandardPath('a'))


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
        acquire[ReadableFileCapability](fs, StandardPath('/link/secret.infd'))


@pytest.mark.skipif(os.name == 'nt', reason='POSIX 符号链接语义')
def test_symlink_canonical_path_and_capability_stays_on_target(tmp_path: Path) -> None:
    (tmp_path / 'first.infd').write_bytes(b'first')
    (tmp_path / 'second.infd').write_bytes(b'second')
    link = tmp_path / 'link'
    link.symlink_to(tmp_path / 'first.infd')
    fs = make_fs(tmp_path)
    resolved = fs.resolve(StandardPath('/link'))
    assert not isinstance(resolved, Absent)
    assert resolved.canonical_path == StandardPath('/first.infd')
    (readable_capability,) = acquire[ReadableFileCapability](fs, StandardPath('/link'))
    link.unlink()
    link.symlink_to(tmp_path / 'second.infd')
    with readable_capability as readable:
        assert read_all(readable) == b'first'


def test_walk_reports_unsupported_for_file_root(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    skipped: list[tuple[str, str]] = []
    assert list(walk(fs, FILE, on_skip=lambda path, reason: skipped.append((str(path), reason)))) == []
    assert skipped == [('/a.infd', 'unsupported')]


def test_handlers_reject_operations_after_exit(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (write_capability,) = acquire[WritableFileCapability](fs, FILE)
    with write_capability as writable:
        assert writable.write(b'HE') == 2
    with pytest.raises(ValueError):
        writable.write(b'x')
    with pytest.raises(ValueError):
        writable.append(b'x')
    (truncate_capability,) = acquire[TruncateFileCapability](fs, FILE)
    with truncate_capability as truncate:
        truncate.truncate(1)
    with pytest.raises(ValueError):
        truncate.truncate(1)
    (sync_capability,) = acquire[SyncCapability](fs, FILE)
    with sync_capability as sync:
        sync.sync()
    with pytest.raises(ValueError):
        sync.sync()


def test_acquire_shares_file_position_and_resolve_is_independent(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    first_capability, second_capability = acquire[ReadableFileCapability, ReadableFileCapability](fs, FILE)
    assert first_capability.pos == 0
    assert second_capability.pos == 0
    with first_capability as first:
        assert read_all(first) == b'hello'
    assert second_capability.pos == 5
    (third_capability,) = acquire[ReadableFileCapability](fs, FILE)
    assert third_capability.pos == 0


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义')
def test_directory_os_errors_are_mapped(tmp_path: Path) -> None:
    directory = tmp_path / 'root'
    directory.mkdir()
    fs = HostDirectory(directory)
    with writable_directory(fs) as root:
        root.create('a.infd', b'a')
        root.mkdir('empty')
    with writable_directory(fs) as root:
        os.chmod(directory, 0o500)
        try:
            with pytest.raises(InfFsPermissionError):
                root.create('new.infd', b'')
            with pytest.raises(InfFsPermissionError):
                root.replace('a.infd', b'x')
            with pytest.raises(InfFsPermissionError):
                root.unlink('a.infd')
            with pytest.raises(InfFsPermissionError):
                root.mkdir('sub')
            with pytest.raises(InfFsPermissionError):
                root.rmdir('empty')
            with pytest.raises(InfFsPermissionError):
                root.rename('a.infd', 'b.infd')
        finally:
            os.chmod(directory, 0o700)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX 符号链接语义')
def test_posix_relative_symlink_resolution_and_escape(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'secret.infd').write_bytes(b'secret')
    (root / 'public').mkdir()
    (root / 'public' / 'up').symlink_to('../secret.infd')
    (root / 'public' / 'self').symlink_to('.')
    (root / 'loop_a').symlink_to('loop_b')
    (root / 'loop_b').symlink_to('loop_a')
    (root / 'public' / 'escape').symlink_to('../../outside')
    fs = HostDirectory(root)
    resolved = fs.resolve(StandardPath('/public/up'))
    assert not isinstance(resolved, Absent)
    assert resolved.canonical_path == StandardPath('/secret.infd')
    assert read_file(fs, StandardPath('/public/up')) == b'secret'
    self_dir = fs.resolve(StandardPath('/public/self'))
    assert not isinstance(self_dir, Absent)
    assert self_dir.canonical_path == StandardPath('/public')
    assert isinstance(self_dir.probe(ReadableDirectoryCapability), ReadableDirectoryCapability)
    loop = fs.resolve(StandardPath('/loop_a'))
    assert isinstance(loop, Absent)
    assert isinstance(loop.error, InfFsPathEscapeError)
    escape = fs.resolve(StandardPath('/public/escape'))
    assert isinstance(escape, Absent)
    assert isinstance(escape.error, InfFsPathEscapeError)


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='POSIX FIFO')
def test_posix_special_file_resolves_without_fd(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    os.mkfifo(tmp_path / 'pipe')
    resolved = fs.resolve(StandardPath('/pipe'))
    assert not isinstance(resolved, Absent)
    assert resolved.canonical_path == StandardPath('/pipe')
    with stat_of(fs, StandardPath('/pipe')) as stat:
        assert stat.stat().kind is FileKind.OTHER


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason='POSIX 权限语义')
def test_posix_dirfd_handles_locked_nodes(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'locked.infd').write_bytes(b'hello')
    (root / 'locked_dir').mkdir()
    fs = HostDirectory(root)
    os.chmod(root / 'locked.infd', 0o000)
    os.chmod(root / 'locked_dir', 0o000)
    try:
        resolved = fs.resolve(StandardPath('/locked.infd'))
        assert not isinstance(resolved, Absent)
        assert resolved.probe(ReadableFileCapability) is Unsupported
        assert resolved.probe(WritableFileCapability) is Unsupported
        with stat_of(fs, StandardPath('/locked.infd')) as stat:
            assert stat.stat().size == 5
        resolved_dir = fs.resolve(StandardPath('/locked_dir'))
        assert not isinstance(resolved_dir, Absent)
        assert resolved_dir.probe(ReadableDirectoryCapability) is Unsupported
        assert resolved_dir.probe(WritableDirectoryCapability) is Unsupported
    finally:
        os.chmod(root / 'locked.infd', 0o600)
        os.chmod(root / 'locked_dir', 0o700)


@pytest.mark.skipif(
    os.name == 'nt' or os.geteuid() == 0 or not getattr(os, 'O_PATH', 0),
    reason='POSIX O_PATH 权限语义',
)
def test_posix_o_path_fallback_for_unreadable_root_and_intermediate_dir(tmp_path: Path) -> None:
    locked_root = tmp_path / 'locked_root'
    locked_root.mkdir()
    (locked_root / 'x.infd').write_bytes(b'x')
    os.chmod(locked_root, 0o000)
    try:
        root_fs = HostDirectory(locked_root)
        root_resolved = root_fs.resolve(ROOT)
        assert not isinstance(root_resolved, Absent)
        assert root_resolved.probe(ReadableDirectoryCapability) is Unsupported
        assert root_resolved.probe(WritableDirectoryCapability) is Unsupported
    finally:
        os.chmod(locked_root, 0o700)
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'exec_only').mkdir()
    (root / 'exec_only' / 'inner.infd').write_bytes(b'x')
    fs = HostDirectory(root)
    os.chmod(root / 'exec_only', 0o100)
    try:
        resolved = fs.resolve(StandardPath('/exec_only/inner.infd'))
        assert not isinstance(resolved, Absent)
        assert read_file(fs, StandardPath('/exec_only/inner.infd')) == b'x'
    finally:
        os.chmod(root / 'exec_only', 0o700)


def test_stat_capability_reports_measured_mtime_resolution(tmp_path: Path) -> None:
    fs = make_fs(tmp_path)
    create_file(fs)
    (stat_capability,) = acquire[StatCapability](fs, FILE)
    resolution = host_mtime_resolution_ns(tmp_path)
    assert resolution is not None
    assert resolution > 0
    assert stat_capability.mtime is not None
    assert stat_capability.mtime.resolution_ns == resolution
