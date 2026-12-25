"""具体能力（命名空间：包内扁平导出）。"""

from __future__ import annotations

from .classification import KNOWN_CAPABILITIES, WRITE_CAPABILITIES, is_known_capability, is_write_capability
from .directory import (
    DirectoryEntry,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
)
from .file import (
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    SeekableFileHandler,
    TruncateFileCapability,
    TruncateFileHandler,
    WritableFileCapability,
    WritableFileHandler,
)
from .mount import (
    MountEntry,
    ReadableMountCapability,
    ReadableMountHandler,
    WritableMountCapability,
    WritableMountHandler,
)
from .names import CASEFOLD_NAMES, NFD_CASEFOLD_NAMES, POSIX_NAMES, WINDOWS_NAMES, NameSemantics
from .permissions import (
    AclReadCapability,
    AclReadHandler,
    AclWriteCapability,
    AclWriteHandler,
    PosixModeReadCapability,
    PosixModeReadHandler,
    PosixModeWriteCapability,
    PosixModeWriteHandler,
)
from .records import ClockKind, FileInfo, FileKind, MtimeInfo
from .stat import StatCapability, StatHandler
from .sync import SyncCapability, SyncHandler

__all__ = [
    'CASEFOLD_NAMES',
    'KNOWN_CAPABILITIES',
    'NFD_CASEFOLD_NAMES',
    'POSIX_NAMES',
    'WINDOWS_NAMES',
    'WRITE_CAPABILITIES',
    'AclReadCapability',
    'AclReadHandler',
    'AclWriteCapability',
    'AclWriteHandler',
    'ClockKind',
    'DirectoryEntry',
    'FileInfo',
    'FileKind',
    'MtimeInfo',
    'MountEntry',
    'NameSemantics',
    'PosixModeReadCapability',
    'PosixModeReadHandler',
    'PosixModeWriteCapability',
    'PosixModeWriteHandler',
    'ReadableDirectoryCapability',
    'ReadableDirectoryHandler',
    'ReadableFileCapability',
    'ReadableFileHandler',
    'ReadableMountCapability',
    'ReadableMountHandler',
    'SeekableFileCapability',
    'SeekableFileHandler',
    'StatCapability',
    'StatHandler',
    'SyncCapability',
    'SyncHandler',
    'TruncateFileCapability',
    'TruncateFileHandler',
    'WritableDirectoryCapability',
    'WritableDirectoryHandler',
    'WritableFileCapability',
    'WritableFileHandler',
    'WritableMountCapability',
    'WritableMountHandler',
    'is_known_capability',
    'is_write_capability',
]
