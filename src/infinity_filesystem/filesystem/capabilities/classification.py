"""能力类别：写类能力的公共判定（策略层与挂载层共享）。"""

from ..protocol import Capability
from .directory import WritableDirectoryCapability
from .file import TruncateFileCapability, WritableFileCapability
from .mount import WritableMountCapability
from .permissions import AclWriteCapability, PosixModeWriteCapability
from .sync import SyncCapability

__all__ = ['WRITE_CAPABILITIES', 'is_write_capability']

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


def is_write_capability(capability: type[Capability]) -> bool:
    """该能力是否涉及写入或持久化（策略授权的写侧；``Sync`` 计入写）。"""
    return capability in WRITE_CAPABILITIES
