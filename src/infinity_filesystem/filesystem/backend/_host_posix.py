"""POSIX（Linux/macOS）宿主平台实现：根 dirfd、逐分量解析与 fd 操作。"""

from __future__ import annotations

import errno
import os
import secrets
import stat as stat_module
from collections import deque
from collections.abc import Buffer
from contextlib import suppress
from pathlib import Path

from ...errors import InfFsIOError, InfFsIsADirectoryError, InfFsNotADirectoryError, InfFsPathEscapeError
from ...path import StandardPath
from ..capabilities import DirectoryEntry, FileKind, NameSemantics
from ._host_common import HostNode, kind_from_mode, map_os_error, map_os_errors

ROOT = StandardPath('/')

_O_CLOEXEC = getattr(os, 'O_CLOEXEC', 0)
_O_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_O_PATH = getattr(os, 'O_PATH', 0)


class _PosixReadDriver:
    __slots__ = ('_node',)

    def __init__(self, node: _PosixHostNode) -> None:
        self._node = node

    def read_into(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        with map_os_errors(self._node.path):
            chunk = os.pread(self._node.fd, len(view), self._node.f_pos)
        count = len(chunk)
        view[:count] = chunk
        self._node.f_pos += count
        return count

    def close(self) -> None:
        return None


class _PosixWriteDriver:
    __slots__ = ('_node',)

    def __init__(self, node: _PosixHostNode) -> None:
        self._node = node

    def _pwrite_all(self, payload: bytes, position: int) -> int:
        fd = self._node.fd
        total = 0
        with map_os_errors(self._node.path):
            while total < len(payload):
                written = os.pwrite(fd, payload[total:], position + total)
                if written <= 0:
                    raise InfFsIOError('写入未进展', path=self._node.path)
                total += written
        return total

    def write(self, data: bytes, append: bool) -> int:
        if append:
            with map_os_errors(self._node.path):
                size = os.fstat(self._node.fd).st_size
            total = self._pwrite_all(data, size)
            self._node.f_pos = size + total
            return total
        total = self._pwrite_all(data, self._node.f_pos)
        self._node.f_pos += total
        return total

    def close(self) -> None:
        return None


class _PosixTruncateDriver:
    __slots__ = ('_node',)

    def __init__(self, node: _PosixHostNode) -> None:
        self._node = node

    def truncate(self, size: int) -> None:
        with map_os_errors(self._node.path):
            os.ftruncate(self._node.fd, size)

    def close(self) -> None:
        return None


class _PosixSyncDriver:
    __slots__ = ('_node',)

    def __init__(self, node: _PosixHostNode) -> None:
        self._node = node

    def sync(self) -> None:
        with map_os_errors(self._node.path):
            os.fsync(self._node.fd)

    def close(self) -> None:
        return None


class _PosixHostNode(HostNode):
    __slots__ = ('_fd', '_native')

    def __init__(
        self,
        path: StandardPath,
        canonical_path: StandardPath,
        names: NameSemantics,
        *,
        native: Path,
        fd: int | None,
        is_dir: bool,
        can_read: bool,
        can_write: bool,
        mtime_resolution_ns: int | None,
    ) -> None:
        super().__init__(
            path,
            canonical_path,
            names,
            is_dir=is_dir,
            can_read=can_read,
            can_write=can_write,
            mtime_resolution_ns=mtime_resolution_ns,
            supports_posix_mode=fd is not None,
            supports_sync=fd is not None,
        )
        self._fd = fd
        self._native = native

    def __del__(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    @property
    def fd(self) -> int:
        fd = self._fd
        assert fd is not None
        return fd

    def open_read(self) -> _PosixReadDriver:
        return _PosixReadDriver(self)

    def open_write(self) -> _PosixWriteDriver:
        return _PosixWriteDriver(self)

    def open_truncate(self) -> _PosixTruncateDriver:
        return _PosixTruncateDriver(self)

    def open_sync(self) -> _PosixSyncDriver:
        return _PosixSyncDriver(self)

    def stat_result(self) -> os.stat_result:
        fd = self._fd
        with map_os_errors(self.path):
            return os.fstat(fd) if fd is not None else os.stat(self._native)

    def read_mode(self) -> int:
        with map_os_errors(self.path):
            return os.fstat(self.fd).st_mode & 0o7777

    def chmod(self, mode: int) -> None:
        with map_os_errors(self.path):
            os.fchmod(self.fd, mode)

    def entries(self) -> tuple[DirectoryEntry, ...]:
        fd = self.fd
        with map_os_errors(self.path):
            entries: list[DirectoryEntry] = []
            for name in os.listdir(fd):
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=True)
                    kind = kind_from_mode(info.st_mode)
                except OSError:
                    kind = FileKind.OTHER
                entries.append(DirectoryEntry(name=name, kind=kind))
            return tuple(entries)

    def dir_create(self, name: str, target: StandardPath, data: bytes) -> None:
        fd = self.fd
        with map_os_errors(target):
            descriptor = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC,
                0o666,
                dir_fd=fd,
            )
            try:
                payload = bytes(data)
                offset = 0
                while offset < len(payload):
                    offset += os.write(descriptor, payload[offset:])
            finally:
                os.close(descriptor)

    def dir_replace(self, name: str, target: StandardPath, data: bytes) -> None:
        fd = self.fd
        with map_os_errors(target):
            try:
                info = os.stat(name, dir_fd=fd)
            except FileNotFoundError:
                pass
            else:
                if stat_module.S_ISDIR(info.st_mode):
                    raise InfFsIsADirectoryError('目标路径是目录', path=target)
            temp_name: str | None = None
            descriptor: int | None = None
            for _ in range(100):
                candidate = f'.infinity-fs-replace-{secrets.token_hex(8)}'
                try:
                    descriptor = os.open(
                        candidate,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC,
                        0o600,
                        dir_fd=fd,
                    )
                except FileExistsError:
                    continue
                temp_name = candidate
                break
            if temp_name is None or descriptor is None:
                raise InfFsIOError('无法创建临时文件', path=target)
            try:
                payload = bytes(data)
                offset = 0
                while offset < len(payload):
                    offset += os.write(descriptor, payload[offset:])
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            try:
                os.replace(temp_name, name, src_dir_fd=fd, dst_dir_fd=fd)
                temp_name = None
            finally:
                if temp_name is not None:
                    with suppress(OSError):
                        os.unlink(temp_name, dir_fd=fd)

    def dir_unlink(self, name: str, target: StandardPath) -> None:
        fd = self.fd
        with map_os_errors(target):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat_module.S_ISDIR(info.st_mode):
                raise InfFsIsADirectoryError('目标路径是目录', path=target)
            os.unlink(name, dir_fd=fd)

    def dir_mkdir(self, name: str, target: StandardPath) -> None:
        fd = self.fd
        with map_os_errors(target):
            os.mkdir(name, dir_fd=fd)

    def dir_rmdir(self, name: str, target: StandardPath) -> None:
        fd = self.fd
        with map_os_errors(target):
            os.rmdir(name, dir_fd=fd)

    def dir_rename(self, old: str, new: str, source_path: StandardPath, target_path: StandardPath) -> None:
        del target_path
        fd = self.fd
        with map_os_errors(source_path):
            os.replace(old, new, src_dir_fd=fd, dst_dir_fd=fd)


class PosixPlatform:
    __slots__ = ('_mtime_resolution_ns', '_names', '_root_fd', '_root_native', '_root_path')

    def __init__(self, root_native: Path, names: NameSemantics, mtime_resolution_ns: int | None) -> None:
        self._root_native = root_native
        self._root_path = StandardPath.from_native(root_native)
        self._names = names
        self._mtime_resolution_ns = mtime_resolution_ns
        try:
            self._root_fd = os.open(root_native, os.O_RDONLY | os.O_DIRECTORY | _O_CLOEXEC)
        except OSError as first_exc:
            if _O_PATH:
                try:
                    self._root_fd = os.open(root_native, _O_PATH | os.O_DIRECTORY | _O_CLOEXEC)
                except OSError:
                    raise map_os_error(first_exc, ROOT) from first_exc
            else:
                raise map_os_error(first_exc, ROOT) from first_exc

    def __del__(self) -> None:
        fd = self._root_fd
        self._root_fd = None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def native(self, path: StandardPath) -> Path:
        return self._root_native.joinpath(*path.parts[1:])

    def _node(
        self,
        path: StandardPath,
        canonical: StandardPath,
        fd: int | None,
        is_dir: bool,
        can_read: bool,
        can_write: bool,
    ) -> _PosixHostNode:
        return _PosixHostNode(
            path,
            canonical,
            self._names,
            native=self.native(canonical),
            fd=fd,
            is_dir=is_dir,
            can_read=can_read,
            can_write=can_write,
            mtime_resolution_ns=self._mtime_resolution_ns,
        )

    def resolve(self, path: StandardPath) -> HostNode:
        root_fd = self._root_fd
        assert root_fd is not None
        components = path.parts[1:]
        if not components:
            fd = os.dup(root_fd)
            return self._node(
                path,
                ROOT,
                fd,
                True,
                os.access('.', os.R_OK, dir_fd=fd),
                os.access('.', os.W_OK, dir_fd=fd),
            )
        dir_fds: list[int] = [os.dup(root_fd)]
        names: list[str] = []
        remaining = deque(components)
        symlinks = 0
        try:
            while True:
                if not remaining:
                    final_fd = dir_fds.pop()
                    canonical = StandardPath('/', *names)
                    return self._node(
                        path,
                        canonical,
                        final_fd,
                        True,
                        os.access('.', os.R_OK, dir_fd=final_fd),
                        os.access('.', os.W_OK, dir_fd=final_fd),
                    )
                component = remaining.popleft()
                if component == '..':
                    if len(dir_fds) == 1:
                        raise InfFsPathEscapeError('路径解析越出后端根', path=path)
                    os.close(dir_fds.pop())
                    names.pop()
                    continue
                parent_fd = dir_fds[-1]
                try:
                    info = os.stat(component, dir_fd=parent_fd, follow_symlinks=False)
                except OSError as exc:
                    raise map_os_error(exc, path) from exc
                if stat_module.S_ISLNK(info.st_mode):
                    symlinks += 1
                    if symlinks > 40:
                        raise InfFsPathEscapeError('符号链接层级过多', path=path)
                    try:
                        target = os.readlink(component, dir_fd=parent_fd)
                    except OSError as exc:
                        raise map_os_error(exc, path) from exc
                    if target.startswith('/'):
                        normalized = os.path.normpath(target)
                        try:
                            resolved_target = Path(normalized).resolve(strict=False)
                        except OSError as exc:
                            raise map_os_error(exc, path) from exc
                        target_path = StandardPath.from_native(resolved_target)
                        if not target_path.is_relative_to(self._root_path):
                            raise InfFsPathEscapeError('路径解析越出后端根', path=path)
                        relative = target_path.relative_to(self._root_path)
                        while len(dir_fds) > 1:
                            os.close(dir_fds.pop())
                        names.clear()
                        target_parts = list(relative.parts)
                    else:
                        target_parts = [part for part in target.split('/') if part not in {'', '.'}]
                    remaining.extendleft(reversed(target_parts))
                    continue
                if remaining:
                    if not stat_module.S_ISDIR(info.st_mode):
                        raise InfFsNotADirectoryError('路径分量不是目录', path=path)
                    child_fd = self._open_directory_at(component, parent_fd, path)
                    dir_fds.append(child_fd)
                    names.append(component)
                    continue
                canonical = StandardPath('/', *names, component)
                if stat_module.S_ISDIR(info.st_mode):
                    return self._final_directory(path, canonical, component, parent_fd)
                if stat_module.S_ISREG(info.st_mode):
                    return self._final_regular(path, canonical, component, parent_fd)
                return self._node(path, canonical, None, False, False, False)
        finally:
            for fd in reversed(dir_fds):
                with suppress(OSError):
                    os.close(fd)

    def _open_directory_at(self, name: str, parent_fd: int, path: StandardPath) -> int:
        flags = os.O_RDONLY | os.O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC
        with map_os_errors(path):
            try:
                return os.open(name, flags, dir_fd=parent_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise InfFsPathEscapeError('路径分量在解析期间发生变化', path=path) from exc
                if exc.errno != errno.EACCES or not _O_PATH:
                    raise
                return os.open(name, _O_PATH | os.O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC, dir_fd=parent_fd)

    def _final_directory(
        self, path: StandardPath, canonical: StandardPath, name: str, parent_fd: int
    ) -> _PosixHostNode:
        flags = os.O_RDONLY | os.O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise InfFsPathEscapeError('路径分量在解析期间发生变化', path=path) from exc
            if exc.errno == errno.EACCES:
                if _O_PATH:
                    try:
                        path_fd = os.open(name, _O_PATH | os.O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC, dir_fd=parent_fd)
                    except OSError as path_exc:
                        raise map_os_error(path_exc, path) from path_exc
                    return self._node(path, canonical, path_fd, True, False, False)
                return self._node(path, canonical, None, True, False, False)
            raise map_os_error(exc, path) from exc
        return self._node(
            path,
            canonical,
            fd,
            True,
            os.access('.', os.R_OK, dir_fd=fd),
            os.access('.', os.W_OK, dir_fd=fd),
        )

    def _final_regular(self, path: StandardPath, canonical: StandardPath, name: str, parent_fd: int) -> _PosixHostNode:
        nofollow = _O_NOFOLLOW | _O_CLOEXEC
        attempts = (
            (os.O_RDWR | nofollow, True, True),
            (os.O_RDONLY | nofollow, True, False),
            (os.O_WRONLY | nofollow, False, True),
        )
        for flags, can_read, can_write in attempts:
            try:
                fd = os.open(name, flags, dir_fd=parent_fd)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
                    continue
                if exc.errno == errno.ELOOP:
                    raise InfFsPathEscapeError('路径分量在解析期间发生变化', path=path) from exc
                raise map_os_error(exc, path) from exc
            return self._node(path, canonical, fd, False, can_read, can_write)
        if _O_PATH:
            try:
                path_fd = os.open(name, _O_PATH | nofollow, dir_fd=parent_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise InfFsPathEscapeError('路径分量在解析期间发生变化', path=path) from exc
                raise map_os_error(exc, path) from exc
            return self._node(path, canonical, path_fd, False, False, False)
        return self._node(path, canonical, None, False, False, False)
