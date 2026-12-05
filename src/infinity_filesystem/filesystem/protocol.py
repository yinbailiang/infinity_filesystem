"""VFS 后端协议与条目元数据。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from ..path import StandardPath

__all__ = [
    'FileInfo',
    'FileKind',
    'ReadableFileSystem',
    'WritableFileSystem',
]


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


@runtime_checkable
class ReadableFileSystem(Protocol):
    """只读后端能力；``path`` 一律为后端根内的绝对语言路径。"""

    def stat(self, path: StandardPath) -> FileInfo: ...

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]: ...

    def read_bytes(self, path: StandardPath) -> bytes: ...


@runtime_checkable
class WritableFileSystem(ReadableFileSystem, Protocol):
    """读写后端能力。"""

    def write_bytes(self, path: StandardPath, data: bytes) -> None: ...

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None: ...

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None: ...

    def rmdir(self, path: StandardPath) -> None: ...
