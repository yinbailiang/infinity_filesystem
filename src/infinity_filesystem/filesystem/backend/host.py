"""宿主目录后端：把真实目录暴露为完整能力集。

路径全程限制在 ``root`` 内：语言内绝对路径映射为 ``root`` 下的相对路径，
拒绝 ``..`` 分量；符号链接解析后仍必须落在根内（越界抛 ``InfFsPathEscapeError``）。
能力获取等价于宿主 ``open``：文件能力持有打开的句柄，unlink 后旧句柄仍可读写
（fd→inode 语义）；目录能力按路径操作，目录被删除后自然得到 ``InfFsNotFoundError``。

持久化契约：写入路径在每次调用后把 Python 缓冲 flush 到内核；``SyncCapability``
在获取时绑定 fd，``sync()`` 对文件做 ``fsync``（数据+元数据），对目录做 ``fsync``
（目录项变更）；``replace`` 采用“临时文件 fsync → rename → 目录 fsync”，保证
原子且持久。
"""

from __future__ import annotations

import errno
import io
import os
import stat as stat_module
import tempfile
from collections.abc import Buffer, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from ...environment import host_names
from ...errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsUnsupportedOperationError,
)
from ...path import StandardPath
from ..capabilities import (
    AclReadCapability,
    AclWriteCapability,
    ClockKind,
    Cursor,
    DirectoryEntry,
    FileInfo,
    FileKind,
    MtimeInfo,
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
from ..protocol import FileSystemMixin, capability

__all__ = ['HostDirectory']

_IS_WINDOWS = os.name == 'nt'


def _kind_of_mode(mode: int) -> FileKind:
    if stat_module.S_ISDIR(mode):
        return FileKind.DIRECTORY
    if stat_module.S_ISREG(mode):
        return FileKind.FILE
    return FileKind.OTHER


def _map_os_error(exc: OSError, path: StandardPath) -> InfFsError:
    if isinstance(exc, FileNotFoundError):
        return InfFsNotFoundError('目标路径不存在', path=path)
    if isinstance(exc, FileExistsError):
        return InfFsAlreadyExistsError('目标路径已存在', path=path)
    if isinstance(exc, IsADirectoryError):
        return InfFsIsADirectoryError('目标路径是目录', path=path)
    if isinstance(exc, NotADirectoryError):
        return InfFsNotADirectoryError('路径分量不是目录', path=path)
    if isinstance(exc, PermissionError):
        return InfFsPermissionError('权限拒绝', path=path)
    if exc.errno == errno.ENOTEMPTY:
        return InfFsDirectoryNotEmptyError('目录非空', path=path)
    return InfFsIOError(str(exc), path=path)


@contextmanager
def _guard(path: StandardPath) -> Generator[None, None, None]:
    try:
        yield
    except OSError as exc:
        raise _map_os_error(exc, path) from exc


def _check_owner(owner: Path, cursor: Cursor) -> None:
    if cursor.owner is not None and cursor.owner != owner:
        raise ValueError('Cursor 不属于该能力对象')


def _fsync_directory(directory: Path) -> None:
    """把目录项变更（创建/删除/重命名）刷到持久层；Windows 不支持目录 fsync。"""
    if _IS_WINDOWS:
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class _SyncHandle:
    """同步用 fd 的持有者：生命周期跟随 ``sync`` 闭包，不由能力对象决定。"""

    __slots__ = ('_descriptor',)

    def __init__(self, descriptor: int) -> None:
        self._descriptor: int | None = descriptor

    def fsync(self) -> None:
        if self._descriptor is None:
            raise ValueError('同步句柄已关闭')
        os.fsync(self._descriptor)

    def close(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is not None:
            os.close(descriptor)

    def __del__(self) -> None:
        try:
            self.close()
        except OSError:
            pass


def _require_access(native: Path, path: StandardPath, mode: int) -> None:
    # 仅 POSIX 语义；Windows 下 os.access 只看只读位，不代表 DACL 真实权限。
    if not os.access(native, mode):
        raise InfFsPermissionError('宿主权限拒绝', path=path)


class HostDirectory(FileSystemMixin):
    """挂载在宿主目录上的文件系统后端；``root`` 必须已存在。"""

    __slots__ = ('_names', '_root')

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root).resolve()
        self._names = host_names(self._root)

    def _native(self, path: StandardPath) -> Path:
        if not path.is_absolute():
            raise InfFsInvalidPathError('宿主后端只接受绝对路径', path=path)
        parts = PurePosixPath(str(path)).parts[1:]
        if '..' in parts:
            raise InfFsInvalidPathError('后端不接受 .. 分量', path=path)
        resolved = self._root.joinpath(*parts).resolve()
        if not resolved.is_relative_to(self._root):
            raise InfFsPathEscapeError('路径越出宿主根', path=path)
        return resolved

    @staticmethod
    def _validate_name(name: str, path: StandardPath) -> None:
        if not name or '/' in name or name in {'.', '..'}:
            raise InfFsInvalidPathError('条目名必须是单个路径分量', path=path)

    def _open_read(self, native: Path, path: StandardPath) -> io.BufferedReader:
        with _guard(path):
            return open(native, 'rb')

    def _open_update(self, native: Path, path: StandardPath) -> io.BufferedRandom:
        with _guard(path):
            return open(native, 'r+b')

    # ---- 文件内容 ----

    @capability
    def _readable_file(self, path: StandardPath) -> ReadableFileCapability:
        native = self._native(path)
        handle = self._open_read(native, path)

        def readinto(cursor: Cursor, buffer: Buffer) -> int:
            _check_owner(native, cursor)
            view = memoryview(buffer).cast('B')
            with _guard(path):
                handle.seek(cursor.position)
                count = handle.readinto(view) or 0
            cursor.position += count
            return count

        return ReadableFileCapability(owner=native, readinto=readinto, _closer=handle.close)

    @capability
    def _writable_file(self, path: StandardPath) -> WritableFileCapability:
        native = self._native(path)
        handle = self._open_update(native, path)

        def write(cursor: Cursor, data: Buffer) -> int:
            _check_owner(native, cursor)
            view = memoryview(data).cast('B')
            with _guard(path):
                handle.seek(cursor.position)
                count = handle.write(view)
                handle.flush()
            cursor.position += count
            return count

        def append(cursor: Cursor, data: Buffer) -> int:
            _check_owner(native, cursor)
            view = memoryview(data).cast('B')
            with _guard(path):
                handle.seek(0, io.SEEK_END)
                count = handle.write(view)
                handle.flush()
                cursor.position = handle.tell()
            return count

        return WritableFileCapability(owner=native, write=write, append=append, _closer=handle.close)

    @capability
    def _seekable_file(self, path: StandardPath) -> SeekableFileCapability:
        native = self._native(path)
        handle = self._open_read(native, path)

        def seek(cursor: Cursor, offset: int, whence: int) -> int:
            _check_owner(native, cursor)
            if whence == io.SEEK_SET:
                position = offset
            elif whence == io.SEEK_CUR:
                position = cursor.position + offset
            elif whence == io.SEEK_END:
                position = os.fstat(handle.fileno()).st_size + offset
            else:
                raise ValueError(f'非法的 whence：{whence}')
            if position < 0:
                raise ValueError('负的定位偏移')
            cursor.position = position
            return position

        def tell(cursor: Cursor) -> int:
            _check_owner(native, cursor)
            return cursor.position

        return SeekableFileCapability(owner=native, seek=seek, tell=tell, _closer=handle.close)

    @capability
    def _truncate_file(self, path: StandardPath) -> TruncateFileCapability:
        native = self._native(path)
        handle = self._open_update(native, path)

        def truncate(size: int) -> None:
            if size < 0:
                raise ValueError('截断大小不能为负')
            with _guard(path):
                handle.truncate(size)
                handle.flush()

        return TruncateFileCapability(truncate=truncate, _closer=handle.close)

    # ---- 元数据与刷写 ----

    @capability
    def _stat(self, path: StandardPath) -> StatCapability:
        native = self._native(path)
        name = path.name

        def stat() -> FileInfo:
            with _guard(path):
                info = native.stat()
            size = info.st_size if stat_module.S_ISREG(info.st_mode) else None
            return FileInfo(
                name=name,
                kind=_kind_of_mode(info.st_mode),
                size=size,
                mtime_ns=info.st_mtime_ns,
            )

        return StatCapability(mtime=MtimeInfo(clock=ClockKind.WALL), stat=stat)

    @capability
    def _posix_mode_read(self, path: StandardPath) -> PosixModeReadCapability:
        if _IS_WINDOWS:
            raise InfFsUnsupportedOperationError('Windows 的权限语义由 ACL 能力承载', path=path)
        native = self._native(path)

        def read_mode() -> int:
            with _guard(path):
                return stat_module.S_IMODE(native.stat().st_mode)

        return PosixModeReadCapability(read_mode=read_mode)

    @capability
    def _posix_mode_write(self, path: StandardPath) -> PosixModeWriteCapability:
        if _IS_WINDOWS:
            raise InfFsUnsupportedOperationError('Windows 的权限语义由 ACL 能力承载', path=path)
        native = self._native(path)

        def chmod(mode: int) -> None:
            with _guard(path):
                os.chmod(native, mode)

        return PosixModeWriteCapability(chmod=chmod)

    @capability
    def _acl_read(self, path: StandardPath) -> AclReadCapability:
        raise InfFsUnsupportedOperationError('ACL 读取尚未实现（需要 pywin32）', path=path)

    @capability
    def _acl_write(self, path: StandardPath) -> AclWriteCapability:
        raise InfFsUnsupportedOperationError('ACL 写入尚未实现（需要 pywin32）', path=path)

    @capability
    def _sync(self, path: StandardPath) -> SyncCapability:
        native = self._native(path)
        if _IS_WINDOWS and native.is_dir():
            raise InfFsUnsupportedOperationError('Windows 不支持目录 fsync', path=path)
        with _guard(path):
            try:
                # 同步只需要一个引用该 inode 的 fd；能读就只读，否则退回只写。
                descriptor = os.open(native, os.O_RDONLY)
            except PermissionError:
                if native.is_dir():
                    raise
                descriptor = os.open(native, os.O_WRONLY)

        handle = _SyncHandle(descriptor)

        def sync() -> None:
            with _guard(path):
                handle.fsync()

        return SyncCapability(sync=sync, _closer=handle.close)

    # ---- 目录 ----

    @capability
    def _readable_directory(self, path: StandardPath) -> ReadableDirectoryCapability:
        native = self._native(path)
        _require_access(native, path, os.R_OK | os.X_OK)

        def entries() -> Iterator[DirectoryEntry]:
            items: list[DirectoryEntry] = []
            with _guard(path):
                with os.scandir(native) as iterator:
                    for entry in iterator:
                        try:
                            mode = entry.stat(follow_symlinks=True).st_mode
                        except OSError:
                            kind = FileKind.OTHER
                        else:
                            kind = _kind_of_mode(mode)
                        items.append(DirectoryEntry(name=entry.name, kind=kind))
            items.sort(key=lambda item: item.name)
            return iter(items)

        return ReadableDirectoryCapability(names=self._names, entries=entries)

    @capability
    def _writable_directory(self, path: StandardPath) -> WritableDirectoryCapability:
        native = self._native(path)
        _require_access(native, path, os.W_OK | os.X_OK)

        def create(name: str, data: bytes) -> None:
            self._validate_name(name, path)
            target = self._native(path / name)
            with _guard(path):
                with open(target, 'xb') as handle:
                    handle.write(data)

        def replace(name: str, data: bytes) -> None:
            self._validate_name(name, path)
            target = self._native(path / name)
            descriptor, temp = tempfile.mkstemp(dir=target.parent, prefix='.host-replace-')
            try:
                with os.fdopen(descriptor, 'wb') as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, target)
                _fsync_directory(target.parent)
            except OSError as exc:
                os.unlink(temp)
                raise _map_os_error(exc, path) from exc

        def unlink(name: str) -> None:
            self._validate_name(name, path)
            target = self._native(path / name)
            with _guard(path):
                os.unlink(target)

        def mkdir(name: str) -> None:
            self._validate_name(name, path)
            target = self._native(path / name)
            with _guard(path):
                os.mkdir(target)

        def rmdir(name: str) -> None:
            self._validate_name(name, path)
            target = self._native(path / name)
            with _guard(path):
                os.rmdir(target)

        def rename(old: str, new: str) -> None:
            self._validate_name(old, path)
            self._validate_name(new, path)
            source = self._native(path / old)
            target = self._native(path / new)
            with _guard(path):
                os.replace(source, target)

        return WritableDirectoryCapability(
            names=self._names,
            create_exclusive=True,
            create=create,
            replace=replace,
            unlink=unlink,
            mkdir=mkdir,
            rmdir=rmdir,
            rename=rename,
        )
