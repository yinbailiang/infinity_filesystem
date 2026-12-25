"""能力类别：写类与已知能力族的公共判定（策略层与挂载层共享）。"""

from ..protocol import Capability
from .directory import ReadableDirectoryCapability, WritableDirectoryCapability
from .file import (
    ReadableFileCapability,
    SeekableFileCapability,
    TruncateFileCapability,
    WritableFileCapability,
)
from .mount import ReadableMountCapability, WritableMountCapability
from .permissions import (
    AclReadCapability,
    AclWriteCapability,
    PosixModeReadCapability,
    PosixModeWriteCapability,
)
from .stat import StatCapability
from .sync import SyncCapability

__all__ = ['KNOWN_CAPABILITIES', 'WRITE_CAPABILITIES', 'is_known_capability', 'is_write_capability']

WRITE_CAPABILITIES: frozenset[type[Capability]] = frozenset(
    {
        WritableFileCapability,
        TruncateFileCapability,
        WritableDirectoryCapability,
        WritableMountCapability,
        SyncCapability,
        PosixModeWriteCapability,
        AclWriteCapability,
    }
)

KNOWN_CAPABILITIES: frozenset[type[Capability]] = frozenset(
    {
        ReadableFileCapability,
        WritableFileCapability,
        SeekableFileCapability,
        TruncateFileCapability,
        ReadableDirectoryCapability,
        WritableDirectoryCapability,
        StatCapability,
        SyncCapability,
        ReadableMountCapability,
        WritableMountCapability,
        PosixModeReadCapability,
        PosixModeWriteCapability,
        AclReadCapability,
        AclWriteCapability,
    }
)


def is_write_capability(capability: type[Capability]) -> bool:
    """该能力是否涉及写入或持久化（策略授权的写侧；``Sync`` 计入写）。"""
    return any(issubclass(capability, write_capability) for write_capability in WRITE_CAPABILITIES)


def is_known_capability(capability: type[Capability]) -> bool:
    """该能力是否属于本库定义的能力族（含自定义子类）。"""
    return any(issubclass(capability, known) for known in KNOWN_CAPABILITIES)
