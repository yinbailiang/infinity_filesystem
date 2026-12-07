"""VFS 后端协议、打开模式与文件句柄。"""

from __future__ import annotations

import enum
import io
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from ..errors import InfFsInvalidPathError
from ..path import StandardPath

__all__ = [
    'FileHandle',
    'FileInfo',
    'FileKind',
    'OpenMode',
    'ReadableFileSystem',
    'WritableFileSystem',
    'validate_open_mode',
]


def split_backend_path(path: StandardPath) -> tuple[str, ...]:
    """校验后端本地绝对路径并返回分量（不含根）。"""
    if not path.is_absolute():
        raise InfFsInvalidPathError('后端路径必须是绝对路径', path=path)
    if '\x00' in str(path):
        raise InfFsInvalidPathError('路径不得包含 NUL', path=path)
    parts = path.parts[1:]
    if '..' in parts:
        raise InfFsInvalidPathError('后端路径不得包含 ..', path=path)
    return parts


def is_case_sensitive(fs: object) -> bool:
    """后端是否区分大小写；未声明 ``case_sensitive`` 时视为区分（保守）。"""
    return bool(getattr(fs, 'case_sensitive', True))


class FileKind(StrEnum):
    """文件系统条目类型；链接由后端解析，不作为独立类型暴露。"""

    FILE = 'file'
    DIRECTORY = 'directory'
    OTHER = 'other'


@dataclass(frozen=True, slots=True)
class FileInfo:
    """条目元数据；``name`` 不含路径。"""

    name: str
    kind: FileKind
    size: int | None
    mtime_ns: int | None = None


class OpenMode(enum.Flag):
    """打开模式位标志；组合语义与 POSIX open 标志一致。"""

    READ = enum.auto()
    WRITE = enum.auto()
    CREATE = enum.auto()
    TRUNCATE = enum.auto()
    APPEND = enum.auto()
    EXCLUSIVE = enum.auto()

    READ_WRITE = READ | WRITE
    WRITE_TRUNCATE = WRITE | CREATE | TRUNCATE
    APPEND_CREATE = WRITE | CREATE | APPEND


def validate_open_mode(mode: Any) -> None:
    """校验模式组合；非法组合抛 :class:`ValueError`。"""
    if not isinstance(mode, OpenMode):
        raise TypeError('mode 必须是 OpenMode')
    if not mode & (OpenMode.READ | OpenMode.WRITE):
        raise ValueError('open mode 必须包含 READ 或 WRITE')
    if mode & (OpenMode.CREATE | OpenMode.TRUNCATE | OpenMode.EXCLUSIVE) and not mode & OpenMode.WRITE:
        raise ValueError('CREATE / TRUNCATE / EXCLUSIVE 需要 WRITE')
    if mode & OpenMode.APPEND and not mode & OpenMode.WRITE:
        raise ValueError('APPEND 需要 WRITE')
    if mode & OpenMode.TRUNCATE and mode & OpenMode.APPEND:
        raise ValueError('TRUNCATE 与 APPEND 不能同时使用')
    if mode & OpenMode.EXCLUSIVE and not mode & OpenMode.CREATE:
        raise ValueError('EXCLUSIVE 需要 CREATE')


class FileHandle(io.RawIOBase):
    """二进制文件句柄基类，兼容 :class:`io.RawIOBase`。

    可直接交给 :class:`io.BufferedReader` / :class:`io.TextIOWrapper`；
    ``stat`` 是扩展能力，返回打开对象的实时元数据。
    """

    __slots__ = ()

    def stat(self) -> FileInfo:
        """返回打开对象当前的元数据快照。"""
        raise NotImplementedError


@runtime_checkable
class ReadableFileSystem(Protocol):
    """只读后端能力；``path`` 一律为后端根内的绝对语言路径。"""

    def stat(self, path: StandardPath) -> FileInfo: ...

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]: ...

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle: ...


@runtime_checkable
class WritableFileSystem(ReadableFileSystem, Protocol):
    """读写后端能力"""

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None: ...

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None: ...

    def rmdir(self, path: StandardPath) -> None: ...
