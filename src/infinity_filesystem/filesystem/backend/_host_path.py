"""路径回退宿主平台实现（非 dirfd 平台，例如 Windows）。"""

from __future__ import annotations

import io
import os
import stat as stat_module
import tempfile
from collections.abc import Buffer
from contextlib import suppress
from pathlib import Path

from ...errors import (
    InfFsAlreadyExistsError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsPathEscapeError,
)
from ...path import StandardPath
from ..capabilities import DirectoryEntry, NameSemantics
from ._host_common import HostNode, map_os_error, map_os_errors, scandir_kind


class _PathReadDriver:
    __slots__ = ('_handle', '_node')

    def __init__(self, node: _PathHostNode) -> None:
        self._node = node
        with map_os_errors(node.path):
            self._handle = open(node.native, 'rb')

    def read_into(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        with map_os_errors(self._node.path):
            self._handle.seek(self._node.f_pos)
            count = self._handle.readinto(view)
        self._node.f_pos += count
        return count

    def close(self) -> None:
        self._handle.close()


class _PathWriteDriver:
    __slots__ = ('_handle', '_node')

    def __init__(self, node: _PathHostNode) -> None:
        self._node = node
        with map_os_errors(node.path):
            descriptor = os.open(node.native, os.O_WRONLY)
            self._handle = io.FileIO(descriptor, mode='wb', closefd=True)

    def write(self, data: bytes, append: bool) -> int:
        with map_os_errors(self._node.path):
            if append:
                self._handle.seek(0, os.SEEK_END)
                total = 0
                while total < len(data):
                    total += self._handle.write(data[total:])
                self._node.f_pos = self._handle.tell()
                return total
            self._handle.seek(self._node.f_pos)
            total = 0
            while total < len(data):
                total += self._handle.write(data[total:])
        self._node.f_pos += total
        return total

    def close(self) -> None:
        self._handle.close()


class _PathTruncateDriver:
    __slots__ = ('_descriptor', '_node')

    def __init__(self, node: _PathHostNode) -> None:
        self._node = node
        with map_os_errors(node.path):
            self._descriptor = os.open(node.native, os.O_WRONLY)

    def truncate(self, size: int) -> None:
        with map_os_errors(self._node.path):
            os.ftruncate(self._descriptor, size)

    def close(self) -> None:
        os.close(self._descriptor)


class _PathSyncDriver:
    __slots__ = ('_descriptor', '_node')

    def __init__(self, node: _PathHostNode) -> None:
        self._node = node
        with map_os_errors(node.path):
            try:
                descriptor = os.open(node.native, os.O_RDWR)
            except PermissionError:
                descriptor = os.open(node.native, os.O_WRONLY)
        self._descriptor = descriptor

    def sync(self) -> None:
        with map_os_errors(self._node.path):
            os.fsync(self._descriptor)

    def close(self) -> None:
        os.close(self._descriptor)


class _PathHostNode(HostNode):
    __slots__ = ('_platform',)

    def __init__(
        self,
        path: StandardPath,
        canonical_path: StandardPath,
        names: NameSemantics,
        *,
        platform: PathPlatform,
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
            supports_posix_mode=False,
            supports_sync=not is_dir,
        )
        self._platform = platform

    @property
    def native(self) -> Path:
        return self._platform.native(self.canonical_path)

    def native_for(self, path: StandardPath) -> Path:
        try:
            relative = path.relative_to(self.path)
        except ValueError:
            return self._platform.native(path)
        return self._platform.native(self.canonical_path / relative)

    def open_read(self) -> _PathReadDriver:
        return _PathReadDriver(self)

    def open_write(self) -> _PathWriteDriver:
        return _PathWriteDriver(self)

    def open_truncate(self) -> _PathTruncateDriver:
        return _PathTruncateDriver(self)

    def open_sync(self) -> _PathSyncDriver:
        return _PathSyncDriver(self)

    def stat_result(self) -> os.stat_result:
        with map_os_errors(self.path):
            return os.stat(self.native)

    def read_mode(self) -> int:
        with map_os_errors(self.path):
            return os.stat(self.native).st_mode & 0o7777

    def chmod(self, mode: int) -> None:
        with map_os_errors(self.path):
            os.chmod(self.native, mode)

    def entries(self) -> tuple[DirectoryEntry, ...]:
        with map_os_errors(self.path):
            with os.scandir(self.native) as iterator:
                return tuple(DirectoryEntry(name=item.name, kind=scandir_kind(item)) for item in iterator)

    def dir_create(self, name: str, target: StandardPath, data: bytes) -> None:
        del name
        native = self.native_for(target)
        if native.exists():
            raise InfFsAlreadyExistsError('条目已存在', path=target)
        with map_os_errors(target):
            descriptor = os.open(native, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            try:
                payload = bytes(data)
                offset = 0
                while offset < len(payload):
                    offset += os.write(descriptor, payload[offset:])
            finally:
                os.close(descriptor)

    def dir_replace(self, name: str, target: StandardPath, data: bytes) -> None:
        del name
        native = self.native_for(target)
        if native.is_dir():
            raise InfFsIsADirectoryError('目标路径是目录', path=target)
        temp_name: str | None = None
        try:
            with map_os_errors(target):
                descriptor, temp_name = tempfile.mkstemp(dir=self.native, prefix='.infinity-fs-replace-')
                try:
                    payload = bytes(data)
                    offset = 0
                    while offset < len(payload):
                        offset += os.write(descriptor, payload[offset:])
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                os.replace(temp_name, native)
                temp_name = None
        finally:
            if temp_name is not None:
                with suppress(OSError):
                    os.unlink(temp_name)

    def dir_unlink(self, name: str, target: StandardPath) -> None:
        del name
        native = self.native_for(target)
        if native.is_dir() and not native.is_symlink():
            raise InfFsIsADirectoryError('目标路径是目录', path=target)
        with map_os_errors(target):
            os.unlink(native)

    def dir_mkdir(self, name: str, target: StandardPath) -> None:
        del name
        with map_os_errors(target):
            os.mkdir(self.native_for(target))

    def dir_rmdir(self, name: str, target: StandardPath) -> None:
        del name
        native = self.native_for(target)
        if native.exists() and not native.is_dir():
            raise InfFsNotADirectoryError('目标路径不是目录', path=target)
        with map_os_errors(target):
            os.rmdir(native)

    def dir_rename(self, old: str, new: str, source_path: StandardPath, target_path: StandardPath) -> None:
        del old, new
        with map_os_errors(source_path):
            os.replace(self.native_for(source_path), self.native_for(target_path))


class PathPlatform:
    __slots__ = ('_mtime_resolution_ns', '_names', '_root_native', '_root_path')

    def __init__(self, root_native: Path, names: NameSemantics, mtime_resolution_ns: int | None) -> None:
        self._root_native = root_native
        self._root_path = StandardPath.from_native(root_native)
        self._names = names
        self._mtime_resolution_ns = mtime_resolution_ns

    def native(self, path: StandardPath) -> Path:
        return self._root_native.joinpath(*path.parts[1:])

    def _canonical_path(self, path: StandardPath) -> StandardPath:
        candidate = self.native(path)
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as exc:
            raise map_os_error(exc, path) from exc
        resolved_path = StandardPath.from_native(resolved)
        if not resolved_path.is_relative_to(self._root_path):
            raise InfFsPathEscapeError('路径解析越出后端根', path=path)
        return StandardPath('/', resolved_path.relative_to(self._root_path))

    def _has_file_prefix(self, path: StandardPath) -> bool:
        current = StandardPath('/')
        for part in path.parts[1:-1]:
            current = current / part
            native = self.native(current)
            if native.exists() and not native.is_dir():
                return True
        return False

    def resolve(self, path: StandardPath) -> HostNode:
        canonical = self._canonical_path(path)
        native = self.native(canonical)
        try:
            info = os.stat(native)
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and self._has_file_prefix(path):
                raise InfFsNotADirectoryError('路径分量不是目录', path=path) from exc
            raise map_os_error(exc, path) from exc
        is_dir = stat_module.S_ISDIR(info.st_mode)
        can_read = True if is_dir else os.access(native, os.R_OK)
        can_write = os.access(native, os.W_OK)
        return _PathHostNode(
            path,
            canonical,
            self._names,
            platform=self,
            is_dir=is_dir,
            can_read=can_read,
            can_write=can_write,
            mtime_resolution_ns=self._mtime_resolution_ns,
        )
