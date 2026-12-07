"""具体能力（命名空间：包内扁平导出）。"""

from __future__ import annotations

from .classification import WRITE_CAPABILITIES, is_write_capability
from .directory import DirectoryEntry, ReadableDirectoryCapability, WritableDirectoryCapability
from .file import ReadableFileCapability, SeekableFileCapability, TruncateFileCapability, WritableFileCapability
from .mount import MountEntry, ReadableMountCapability, WritableMountCapability
from .names import CASEFOLD_NAMES, NFD_CASEFOLD_NAMES, POSIX_NAMES, WINDOWS_NAMES, NameSemantics
from .permissions import (
    AclReadCapability,
    AclWriteCapability,
    PosixModeReadCapability,
    PosixModeWriteCapability,
)
from .records import ClockKind, Cursor, FileInfo, FileKind, MtimeInfo
from .stat import StatCapability
from .sync import SyncCapability

__all__ = [
    'CASEFOLD_NAMES',
    'NFD_CASEFOLD_NAMES',
    'POSIX_NAMES',
    'WINDOWS_NAMES',
    'WRITE_CAPABILITIES',
    'AclReadCapability',
    'AclWriteCapability',
    'ClockKind',
    'Cursor',
    'DirectoryEntry',
    'FileInfo',
    'FileKind',
    'MtimeInfo',
    'MountEntry',
    'NameSemantics',
    'PosixModeReadCapability',
    'PosixModeWriteCapability',
    'ReadableDirectoryCapability',
    'ReadableFileCapability',
    'ReadableMountCapability',
    'SeekableFileCapability',
    'StatCapability',
    'SyncCapability',
    'TruncateFileCapability',
    'WritableDirectoryCapability',
    'WritableFileCapability',
    'WritableMountCapability',
    'is_write_capability',
]
